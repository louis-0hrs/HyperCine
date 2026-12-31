# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Manual #383 bounded adaptive loop. Outputs metrics only. See ADAPTIVE_HD_20261230.md."""
import csv
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import threading
import time
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from reference_sample import parse_sample

PROFILES = ("low", "medium", "high", "filmscan1", "filmscan2", "filmscan3")
# Frozen before the timed runs. The separate CPU pilot checked each
# decoded frame against an independent reconstruction. These bind this
# exact experiment only. Raw diagnostic runs remain available on drift.
PILOT = (
    "55fd6f88c91c08f51f86c099fa8eb1422681d8facb8dc77ece725c7e9807f36e",
    "ba1faf8f6e5a5931a69ec70db3226c5f9d3f9a151125b6c55a6f5c43183a2f44",
    "0a6b6fa68e45255ee319a04843d3dedd36296fc8f21f426967de2c14c2a80539",
    "d80ab217d2e40fd613f0d375f44a3b07901d4cb1b67b4c154d78f9f9c5a99f50",
    "336885ec1bd013812ed8f32d8fdc159b300890682ecfcd0b778d149f3e69e005",
    "384bbecdd4d3851086b627efe6bc2d2843f6c239af8d3c3eca98435cfcb0bd65",
)
PLATES = (
    "c862bf6c10f38b4bb3a21025bd0819a957a8cff852d6731ae69d0f0689ee7da6",
    "c21ca502a9f267e061763390b3d9af92360de0a9f5ac5e4a4f1551551dc5b3cc",
    "11116858a987f2a77f302be1878e7326c2a715b68dde4d6144284cfc2bc03cb4",
    "f1d087ee8c983c5b2f0c6c161d4f3f4fe420a1451c9d5abea4a5e51de05acf8c",
)
BGRA = "2806a5150b3d9c9595257c078ef67dba03552e7c1f9dc79b5585f593e84d5dcd"
NATIVE = "41ab06028744c9c215a4c415f946235bdc8b2d376d329fe9805f011695ce5c1f"
INPUTS = (
    "13fb9b33446180f50416c09eabfe5e1f7c63bb8c961ab9a566f2a957a10dcc71",
    "6a67321cba9d7fa336b7a57f53822a923eee14f246d53c30811e9e9f277fe2cc",
    "c671ce7ef030f9606fc2dd6eb9798b40ea86ac05d7144326b12b1fb43297d67a",
    "86d910ebd5576b4bd3570db0ca4be159cf79164a19004f8f9a53339c96bed721",
)
FRAME = 1920 * 1080 * 4
LIMIT = FRAME * 2 + 16384
SAMPLES = (2073600, 1036800, 1036800)


def require(ok, label):
    if not ok:
        raise ValueError(label)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_file(path, limit, exact=False):
    if os.name == "nt":
        # Windows CRT has no O_NOFOLLOW. Use the existing handle-based reader.
        from p6_output_paths import Directory, read_bounded

        with Directory.open(path.parent) as parent, parent.file(path.name) as src:
            size = os.fstat(src.fileno()).st_size
            require(0 < size <= limit and (not exact or size == limit), "file extent")
            return read_bounded(src, limit, exact=size)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit and
                (not exact or info.st_size == limit), "file extent")
        with os.fdopen(fd, "rb", closefd=False) as src:
            data = src.read(info.st_size + 1)
        require(len(data) == info.st_size, "file length changed")
        return data
    finally:
        os.close(fd)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate key")
    return obj


def integers(values, count, lo, hi):
    require(type(values) is list and len(values) == count and
            all(type(v) is int and lo <= v <= hi for v in values), "integer array")


def history(orders):
    # Compare complete orders, including x[0]. A repeated input with the
    # same initial session state must reproduce the remainder of the cycle.
    for n, value in enumerate(orders):
        for k in range(n):
            if value == orders[k]:
                require(orders[n:] == orders[k:k + len(orders) - n], "unstable repeated order")
                return k, n - k
    return None, None


def repeated_positions(orders):
    # A match at one position does not fix the state inherited from
    # earlier positions at its next encode. Record pairs without
    # inferring a period for the whole order.
    return [[i, k, n] for n, order in enumerate(orders) for k in range(n)
            for i in range(4) if orders[k][i] == order[i]]


def feedback(quality, state):
    # Independent check of this one geometry, GOP 1 and 30/1 clock.
    # Retain the intermediate binary32 rounding in quality_state.cpp.
    def single(x):
        return struct.unpack("<f", struct.pack("<f", x))[0]

    i, limiter, size, over = state
    if quality in (5, 6):
        if not i:
            return (8 if quality == 5 else 4), 0
        compression = single(single((1920 * 1080 * 30 // 8) / single(size)) / 1.5)
        low = (4, 3.5, 3, 2.5, 2, 1.5, 1.5) if quality == 5 else (3, 2.5, 2, 1.5, 1.5)
        high = (5.5, 6.5, 7.5, 7.5) if quality == 5 else (4.5, 5.5, 6.5, 6.5)
        delta = sum(compression < v for v in low) - sum(compression > v for v in high)
        return max(0, min(20, limiter + delta)), 0
    if not i or quality == 4:
        return 0, 0
    ceiling = (110, 130, 150)[quality - 1] * 1000000
    rate = int(single(single(8 * size) * 30))
    require(rate < 2 ** 31, "rate overflow")
    if rate > ceiling:
        over = min(16, max(1, over) + int(5 * rate > 6 * ceiling))
    elif (over > 1 and rate < ceiling) or (over == 1 and 5 * rate < 4 * ceiling):
        over -= 1
    return 0, over


def check_step(row, quality, n, position, previous, state):
    ids = [row[k] for k in ("quality", "n", "position", "size")]
    integers(ids, 4, 0, LIMIT)
    require(ids[:3] == [quality, n, position] and 196 < row["size"] <= LIMIT and row["size"] % 4 == 0 and
            row["input"] == previous, "stale input or order")
    for key in ("before", "used", "after"):
        integers(row[key], 4, 0, LIMIT)
    index, limiter, size, over = row["used"]
    require(row["before"] == state and position == index == state[0] and size == state[2] and
            ((not position and state == [0, 4, 0, 0]) or (position and size > 196 and not size % 4)) and
            (limiter, over) == feedback(quality, state) and
            row["after"] == [index + 1, limiter, row["size"], over], "rate state")


def errors(values, count):
    # Difference = current minus reference. Count only newly hit endpoints.
    integers(values, 6, -count * 1023, count * 1023 ** 2)
    changed, total, sse, peak, low, high = values
    require(0 <= changed <= count and 0 <= peak <= 1023 and
            0 <= low and 0 <= high and low + high <= changed and
            peak * peak + max(0, changed - 1) <= sse <= changed * peak * peak and
            high - (changed - high) * peak <= total <= (changed - low) * peak - low and
            changed <= sse and total * total <= changed * sse and
            (sse - total) % 2 == 0, "impossible moments")
    mse = sse / count
    return dict(changed=changed, sum=total, sse=sse, maximum=peak,
                new_zero=low, new_1023=high, bias=total / count, mse=mse,
                psnr=10 * math.log10(1023 ** 2 / mse) if mse else "inf")


def transfer(word):
    # BT.709 on half values. Compare integer rounding thresholds to avoid
    # depending on pow() at the half steps of the 8-bit result.
    e, f = (word >> 10) & 31, word & 1023
    if e == 31:
        return None
    if word & 0x8000:
        return 0
    if word >= 0x3c00:
        return 255
    n, d = (1024 + f) << (e - 1) if e else f, 2 ** 24
    if n * 1000 < 18 * d:
        return (9 * 255 * n + d) // (2 * d)
    bound = (1099 * 510) ** 20 * n ** 9
    lo, hi = 0, 255
    while lo < hi:
        mid = (lo + hi) // 2
        if (99 * 510 + (2 * mid + 1) * 1000) ** 20 * d ** 9 <= bound:
            lo = mid + 1
        else:
            hi = mid
    return lo


def crop(folder):
    # Four pinned CC BY camera plates from Tears of Steel, Blender
    # Foundation / Blender Institute, 2012. Fixed layout, no EXR parser.
    table = tuple(map(transfer, range(65536)))
    out = bytearray(b"\0\0\0\xff" * FRAME)
    for i, digest in enumerate(PLATES):
        data = read_file(folder / f"02_3a_{640+i:05}.exr", 53119147, exact=True)
        require(sha(data) == digest, "EXR digest")
        view = memoryview(data)
        for y in range(540, 1620):
            pos = 17707 + y * 24584
            require(struct.unpack_from("<ii", data, pos) == (y, 24576), "scanline")
            dest = i * FRAME + (1619 - y) * 7680
            for c in range(3):
                start = pos + 8 + 8192 * c + 1088 * 2
                words = view[start:start + 3840].cast("H")
                out[dest + c:dest + 7680:4] = bytes(map(table.__getitem__, words))
    require(sha(out) == BGRA, "HD crop")
    return out


def packet_check(packet, row):
    i = row["position"]
    require(len(packet) == row["size"] and 196 < len(packet) <= LIMIT, "packet extent")
    require(struct.unpack_from(">4H", packet) == (1, 9, 2, 3) and
            struct.unpack_from(">hH", packet, len(packet)-4) == (24, 0), "group framing")
    words = (len(packet) - 100) // 4
    require(struct.unpack_from(">hH", packet, 96) ==
            (-(0x2200 + (words >> 16)), words & 65535), "sample extent")
    tags = list(struct.iter_unpack(">hH", packet[20:96]))
    require(tags == [(10, 0), (11, 1), (12, 3), (-71, 32), (84, 1), (-91, 2), (13, 3),
                     (14, 10), (15, 2), (16, 3), (20, 1920), (21, 1080), (-69, i + 1),
                     (70, 10), (-85, 1080), (-79, 0xa100), (-80, row["quality"]),
                     (-81, 0x1a0), (-83, 0x2000)], "packet header")
    metadata = (b"\xbf\xfe\x00\x17GUID\x10\0\0G" + bytes.fromhex("1337beef202640208afebabe43464844") +
                b"DATE\x0a\0\0c2026-01-01\0\0TIME\x08\0\0c00:00:00TIMC\x0b\0\0c00:00:00:0" +
                bytes([48+i]) + b"\0UFRM\x04\0\0L" + struct.pack("<I", i))
    require(packet[100:196] == metadata, "metadata")
    require(packet[196:712] == b"\xbf\xfe\0\x80FREE\xf8\x01\0\0" + bytes(504), "metadata fill")
    require(list(struct.iter_unpack(">hH", packet[712:732])) ==
            [(-63, 0), (-64, 0), (-65, 16), (-66, 9), (68, 1)], "picture flags")
    bands = parse_sample(packet)["bands"]
    starts = [bands[10*c]["frame_start"] for c in range(3)]
    ends = [bands[10*c+9]["chunk_end"] + 4 for c in range(3)]
    require(starts[0] == 732 and ends[-1] == len(packet)-4 and
            all(starts[c] == ends[c-1]+8 and struct.unpack_from(">4H", packet, ends[c-1]) ==
                (1, 3, 62, c) for c in (1, 2)) and
            struct.unpack_from(">3I", packet, 8) == tuple(b-a for a, b in zip(starts, ends)),
            "channel index")
    for band in bands:
        c, sb, offset = band["channel"], band["subband"], band["chunk_offset"]
        shift = 3 - (sb - 1) // 3 if sb else 3
        require((band["width"], band["height"]) ==
                ((960 if c else 1920) >> shift, 1080 >> shift), "band geometry")
        if not sb:
            require(struct.unpack_from(">HH", packet, offset - 8) == (34, 1), "lowpass")
            continue
        level, direction = divmod(sb - 1, 3)
        base = 12 * c + 4 * (2 - level)
        index = base + direction + 1
        require(struct.unpack_from(">18H", packet, offset - 36) ==
                (4, 0x0e0e, 48, direction + 1, 72, 1, 49, band["width"], 50, band["height"],
                 51, sb, 52, 3, 53, row["quant"][index], 54, row["scale"][index]), "band tables")
        if direction == 0:
            require(struct.unpack_from(">HH", packet, band["frame_start"] - 12) ==
                    (45, row["scale"][base]), "lowpass scale")


def check_row(row, mode, q, n, i, previous, state):
    fields = set("n position quality size capacity rss ns input output before used after "
                 "quant scale fnv64 source first previous".split())
    gpu = mode == "apple"
    require(set(row) == (fields | {"metal", "opencl"} if gpu else fields), "fields")
    check_step(row, q, n, i, previous, state)
    integers([row["capacity"], row["rss"]], 2, FRAME, 2 ** 40)
    integers(row["ns"], 4, 0, 300 * 10 ** 9)
    require(min(row["ns"][:2]) > 0 and
            (min(row["ns"][2:]) > 0 if gpu else row["ns"][2:] == [0, 0]), "timers")
    integers(row["quant"], 36, 1, 65535)
    integers(row["scale"], 36, 1, 65535)
    integers(row["fnv64"], 30, 0, 2 ** 64 - 1)
    require(row["quant"][::4] == [1] * 9 and
            row["scale"] == [4, 2, 2, 1, 16, 8, 8, 4, 64, 32, 32, 16] * 3, "tables")
    if gpu:
        step = 4 * (n - 1) + i + 1
        integers(row["metal"], 4, 1, 2 ** 40)
        integers(row["opencl"], 4, 1, 2 ** 40)
        require(row["metal"] == [step, 27 * step, FRAME * step, 23328000] and
                row["opencl"] == [27 * step, 54 * step, 81 * step, FRAME], "device counters")
    for key in ("source", "first", "previous"):
        require(len(row[key]) == 3, "plane count")
        for values, count in zip(row[key], SAMPLES):
            stats = errors(values, count)
            if q == 6 and key == "source":
                require(stats["psnr"] == "inf" or stats["psnr"] > 35, "FilmScan 3 source PSNR")


def measurements(rows, elapsed):
    # All timed calls are sequential within one child. Its peak RSS is
    # cumulative. The single fixed-resolution decoder retains its slot.
    require(sum(sum(row["ns"]) for row in rows) < elapsed, "inconsistent elapsed time")
    require(all(a["rss"] <= b["rss"] and a["capacity"] == b["capacity"]
                for a, b in zip(rows, rows[1:])), "inconsistent memory trace")


def one(exe, mode, data, size):
    child = subprocess.run([exe, mode], input=data, capture_output=True, timeout=30)
    require(child.returncode == 0 and not child.stderr and len(child.stdout) == size, "probe " + mode)
    return child.stdout


def components(frame):
    return frame[:FRAME // 2], frame[FRAME // 2:3 * FRAME // 4], frame[3 * FRAME // 4:]


def observe(exe, mode, q, raw):
    # The camera pilot remains independent of the public synthetic order.
    return observe_order(exe, mode, q, raw, (
        "6c1a7c6e1feffde92aac1ef5fad2b3938d07c7c785500d388b798ed3e8c7981d",
        "919d7076cfeed99799577f56f86656954738e25c636095f7cdff098c4b74a7f2"))


class _StoredPlane:
    """Keep long synthetic histories losslessly without holding 1.69 GB of raw pictures."""

    def __init__(self, data):
        self.checksum = zlib.crc32(data)
        self.packed = zlib.compress(data, 1)
        require(zlib.decompress(self.packed) == data, "history storage")

    def __eq__(self, other):
        # A checksum can rule out equality. A match still requires the bytes.
        if self.checksum != other.checksum:
            return False
        return (self.packed == other.packed or
                zlib.decompress(self.packed) == zlib.decompress(other.packed))


def observe_order(exe, mode, q, raw, fs3_prefix, *, compact=False):
    def remember(frame):
        planes = components(frame)
        return tuple(map(_StoredPlane, planes)) if compact else planes

    require(len(raw) == 4 * FRAME, "four HD input pictures")
    started = time.monotonic_ns()
    frames = [raw[i:i+FRAME] for i in range(0, len(raw), FRAME)]
    orders = [tuple(map(remember, frames))]
    inputs = list(map(sha, frames))
    rows = []
    packet_pin, pixel_pin = hashlib.sha256(), hashlib.sha256()
    with subprocess.Popen([exe, mode, str(q)], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        timer = threading.Timer(900, proc.kill)
        timer.start()
        try:
            proc.stdin.write(raw)
            proc.stdin.flush()
            for n in range(1, 51):
                current = []
                state = [0, 4, 0, 0]
                for i in range(4):
                    line = proc.stdout.readline(8192)
                    require(line.endswith(b"\n"), "missing trace")
                    row = json.loads(line, object_pairs_hook=unique)
                    check_row(row, mode, q, n, i, inputs[i], state)
                    state = row["after"]
                    packet = proc.stdout.read(row["size"])
                    packet_check(packet, row)
                    row["packet"] = sha(packet)
                    fresh = one(exe, "repeat", struct.pack("<I", len(packet)) + packet, FRAME)
                    require(sha(fresh) == row["output"], "fresh output")
                    if n <= 2:
                        packet_pin.update(packet)
                        pixel_pin.update(fresh)
                    image = remember(fresh)
                    for key, reference in [("source", orders[0][i]), ("previous", orders[-1][i]),
                                           ("first", orders[1][i] if n > 1 else image)]:
                        for c, plane in enumerate(image):
                            require((row[key][c][0] == 0) == (reference[c] == plane), "equality")
                    current.append(image)
                    rows.append(row)
                    # The child requires complete pixel equality with its own
                    # two decodes. These bytes cannot replace the feedback.
                    proc.stdin.write(fresh)
                    proc.stdin.flush()
                orders.append(tuple(current))
                inputs = [r["output"] for r in rows[-4:]]
                if q == 6 and n == 2:
                    require((packet_pin.hexdigest(), pixel_pin.hexdigest()) == fs3_prefix,
                            "independent CPU pilot")
            proc.stdin.close()
            require(not proc.stdout.read(1) and proc.wait(timeout=15) == 0, "incomplete sequence")
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
    start, period = history(orders)
    matches = repeated_positions(orders)
    elapsed = time.monotonic_ns() - started
    measurements(rows, elapsed)
    return dict(rows=rows, start=start, period=period, matches=matches, elapsed_ns=elapsed)


def run(exe, folder, mode):
    require(os.name != "nt", "camera measurement requires the macOS probe")
    import resource

    identity = sha(read_file(exe, 64 * 1024 * 1024))
    raw = one(exe, "prepare", crop(folder), 4 * FRAME)
    require(sha(raw) == NATIVE, "CG709 source")
    trials = {}
    for q in (6, 1, 2, 3, 4, 5):
        trials[PROFILES[q - 1]] = observe(exe, mode, q, raw)
        print("Checked", mode, PROFILES[q - 1], file=sys.stderr, flush=True)
    require(sha(read_file(exe, 64 * 1024 * 1024)) == identity, "probe changed")
    return dict(probe=identity, mode=mode, source=NATIVE, trials=trials,
                driver_peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                child_peak=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)


def digest(s):
    require(type(s) is str and len(s) == 64 and bytes.fromhex(s).hex() == s, "digest")


def load(path, mode):
    data = read_file(path, 4 * 1024 * 1024)
    obj = json.loads(data, object_pairs_hook=unique)
    require(set(obj) == {"probe", "mode", "source", "trials", "driver_peak", "child_peak"} and
            obj["mode"] == mode and obj["source"] == NATIVE and
            set(obj["trials"]) == set(PROFILES), "report identity")
    digest(obj["probe"])
    integers([obj["driver_peak"], obj["child_peak"]], 2, FRAME, 2 ** 40)
    validate_trials(obj["trials"], mode, INPUTS)
    return obj


def validate_trials(trials, mode, inputs):
    for q, profile in enumerate(PROFILES, 1):
        trial = trials[profile]
        require(set(trial) == {"rows", "start", "period", "matches", "elapsed_ns"} and
                len(trial["rows"]) == 200, "trial extent")
        integers([trial["elapsed_ns"]], 1, 1, 1000 * 10 ** 9)
        orders = [inputs]
        for n in range(1, 51):
            state = [0, 4, 0, 0]
            current = []
            for i, record in enumerate(trial["rows"][4*n-4:4*n]):
                row = record.copy()
                digest(row.pop("packet"))
                digest(row["output"])
                check_row(row, mode, q, n, i, orders[-1][i], state)
                state = row["after"]
                current.append(row["output"])
                for key, other in [("source", inputs[i]), ("previous", orders[-1][i]),
                                   ("first", orders[1][i] if n > 1 else current[i])]:
                    require((current[i] == other) == all(a[0] == 0 for a in row[key]), "error identity")
                if n == 1:
                    require(row["source"] == row["previous"], "initial errors")
                if n == 2:
                    require(row["first"] == row["previous"], "second errors")
            orders.append(tuple(current))
        measurements(trial["rows"], trial["elapsed_ns"])
        repeat = trial["start"], trial["period"]
        require(all(v is None or type(v) is int for v in repeat) and repeat == history(orders), "cycle")
        for pair in trial["matches"]:
            integers(pair, 3, 0, 50)
        require(trial["matches"] == repeated_positions(orders), "position matches")


def compare(cpu, apple):
    require(cpu["probe"] == apple["probe"], "different programs")
    for q, profile in enumerate(PROFILES):
        a, b = [v["trials"][profile] for v in (cpu, apple)]
        require((a["start"], a["period"]) == (b["start"], b["period"]), "different history")
        for r, s in zip(a["rows"], b["rows"]):
            require(all(r[k] == s[k] for k in r if k not in ("ns", "rss")), "different replay")
        require(row_digest(a["rows"]) == PILOT[q], "different from CPU pilot")


def row_digest(rows):
    # Both experiments bind every row, including intermediate generations.
    seal = hashlib.sha256()
    for row in rows:
        stable = {k: v for k, v in row.items() if k not in ("capacity", "ns", "rss")}
        line = json.dumps(stable, sort_keys=True, separators=(",", ":"), allow_nan=False)
        seal.update((line + "\n").encode("ascii"))
    return seal.hexdigest()


def pooled(rows, c, key):
    # All four positions at this generation, weighted by sample count.
    values = list(zip(*(r[key][c] for r in rows)))
    totals = [(max if j == 3 else sum)(v) for j, v in enumerate(values)]
    count = 4 * SAMPLES[c]
    s = errors(totals, count)
    # Round from integer totals. Converting to binary64 first can move
    # an exact decimal halfway case to the wrong side of the tie.
    with localcontext() as context:
        context.prec = 40
        context.rounding = ROUND_HALF_EVEN
        ratios = [format(Decimal(v) / count, ".9f") for v in totals[1:3]]
    return totals + ratios + ["inf" if not s["sse"] else f"{s['psnr']:.6f}"]


def report(cpu):
    keys = ("source", "first", "previous")
    columns = ("changed", "sum", "sse", "max", "new_zero", "new_1023", "bias", "mse", "psnr_db")
    yield ["quality", "generation", "component", "count", "packet_bytes", "limiter", "overrate"] + [
        k + "_" + column for k in keys for column in columns]
    for profile in PROFILES:
        for n in (1, 2, 5, 10, 25, 50):
            rows = cpu["trials"][profile]["rows"][4*n-4:4*n]
            sizes = sum(r["size"] for r in rows)
            states = ["/".join(str(r["used"][i]) for r in rows) for i in (1, 3)]
            for c, name in enumerate(("Y", "Cb", "Cr")):
                yield [profile, n, name, 4 * SAMPLES[c], sizes, *states] + [
                    v for k in keys for v in pooled(rows, c, k)]


def main(args):
    require(len(args) == 3, "use cpu|apple PROBE EXR_DIRECTORY or compare CPU_JSON APPLE_JSON")
    mode, left, right = args[0], Path(args[1]), Path(args[2])
    if mode == "compare":
        cpu, apple = load(left, "cpu"), load(right, "apple")
        compare(cpu, apple)
        csv.writer(sys.stdout, lineterminator="\n").writerows(list(report(cpu)))
    else:
        require(mode in ("cpu", "apple") and sys.byteorder == "little", "mode or byte order")
        print(json.dumps(run(left.absolute(), right, mode), separators=(",", ":"), sort_keys=True,
                         allow_nan=False))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, TypeError, RecursionError, struct.error, IndexError, KeyError,
            OverflowError, AttributeError, subprocess.SubprocessError):
        sys.exit("Adaptive HD check failed")
