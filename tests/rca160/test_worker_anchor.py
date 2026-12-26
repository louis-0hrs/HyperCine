# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.

"""The #161 worker-path anchors must stay true of the frozen tree.

These tests do not decode anything. They pin the source-level chain behind the
#161 decision board: worker setup caps the CPU count, starts the entropy pool,
and derives ``threading`` from the pool rather than from TAG_CPU_MAX.
"""
import importlib.util
from pathlib import Path
import re
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[2]
CODEC = REPO / "upstream" / "Codec"

TOOL = REPO / "tools" / "rca160_all_channel_contract.py"
spec = importlib.util.spec_from_file_location("rca160_all_channel_contract", TOOL)
contract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(contract)


class WorkerAnchorError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise WorkerAnchorError(message)


def _unique(path, anchor, label):
    try:
        return contract.find_unique(path, anchor)[0]
    except contract.ContractError as error:
        raise WorkerAnchorError("%s: %s" % (label, error))


def _function_region(path, signature, label):
    line = _unique(path, signature, label)
    try:
        return contract.function_region(path, line)
    except contract.ContractError as error:
        raise WorkerAnchorError("%s: %s" % (label, error))


def _fast_runs_region(path):
    hits = contract.find_all(
        path, "bool DecodeFastRunsFSM16s(DECODER *decoder, BITSTREAM *stream, IMAGE *wavelet,")
    require(len(hits) == 1,
            "DecodeFastRunsFSM16s must have exactly one definition in decoder.c")
    try:
        return contract.function_region(path, hits[0])
    except contract.ContractError as error:
        raise WorkerAnchorError("DecodeFastRunsFSM16s: %s" % error)


def _one_in(path, region, anchor, message):
    hits = [n for n in contract.find_all(path, anchor)
            if region[0] <= n <= region[1]]
    require(len(hits) == 1, message)
    return hits[0]


def _threading_assignment(path):
    region = _fast_runs_region(path)
    lines = contract.lines_of(path)
    hits = []
    for number in range(region[0], region[1] + 1):
        raw = contract.strip_comment(lines[number - 1])
        if re.match(r"^\s*threading\s*=", raw):
            hits.append((number, contract.norm(raw)))
    require(hits, "threading must depend on pool.thread_count")
    require(len(hits) == 1,
            "threading must be assigned exactly once in DecodeFastRunsFSM16s")
    number, text = hits[0]
    require("decoder->entropy_worker_new.pool.thread_count > 1" in text,
            "threading must depend on pool.thread_count")
    return number, region


def _tag_cpu_max_hits(codec_dir):
    hits = {}
    for path in sorted(p for p in codec_dir.rglob("*") if p.is_file()):
        text = path.read_text(encoding="utf-8", errors="replace")
        count = len(re.findall(r"\bTAG_CPU_MAX\b", text))
        if count:
            hits[path.relative_to(codec_dir).as_posix()] = count
    return hits


def validate(codec_dir=CODEC):
    codec_dir = Path(codec_dir)
    decoder = codec_dir / "decoder.c"
    demoasic = codec_dir / "DemoasicFrames.cpp"
    require(decoder.is_file() and demoasic.is_file(),
            "upstream/Codec anchor sources are missing")

    # This runs before the token scan so a threading line rewritten to
    # TAG_CPU_MAX is reported as a lost pool dependency, not just a stray token.
    threading_line, fast_region = _threading_assignment(decoder)

    tag_hits = _tag_cpu_max_hits(codec_dir)
    require("decoder.c" not in tag_hits,
            "TAG_CPU_MAX must not be parsed in decoder.c")
    require(tag_hits == {"DemoasicFrames.cpp": 1},
            "TAG_CPU_MAX must appear exactly once in upstream/Codec, in DemoasicFrames.cpp")

    entropy = _function_region(decoder, "void DecodeEntropyInit(DECODER *decoder)",
                               "DecodeEntropyInit")
    capabilities_call = _one_in(
        decoder, entropy, "SetDecoderCapabilities(decoder);",
        "DecodeEntropyInit must determine processor capabilities")
    cpus_read = _one_in(
        decoder, entropy, "cpus = decoder->thread_cntrl.capabilities >> 16;",
        "DecodeEntropyInit must read the high-word CPU count")
    cap_test = _one_in(
        decoder, entropy,
        "if (cpus > (int)decoder->cfhddata.cpu_limit && decoder->cfhddata.cpu_limit)",
        "DecodeEntropyInit must compare cpus with the CPU limit")
    cap_assign = _one_in(
        decoder, entropy, "cpus = decoder->cfhddata.cpu_limit;",
        "DecodeEntropyInit must apply the CPU limit")
    mask_clear = _one_in(
        decoder, entropy, "decoder->thread_cntrl.capabilities &= 0xffff;",
        "DecodeEntropyInit must clear the capability CPU word")
    cap_write = _one_in(
        decoder, entropy, "decoder->thread_cntrl.capabilities |= cpus<<16;",
        "DecodeEntropyInit must write the capped CPU count back")
    pool_condition = _one_in(
        decoder, entropy,
        "if(cpus > 1 && decoder->entropy_worker_new.pool.thread_count == 0)",
        "DecodeEntropyInit must start the pool from the capped CPU count")
    pool_create = _one_in(
        decoder, entropy, "ThreadPoolCreate(&decoder->entropy_worker_new.pool,",
        "DecodeEntropyInit must create the entropy worker pool")
    require(
        capabilities_call < cpus_read < cap_test < cap_assign < mask_clear
        < cap_write < pool_condition < pool_create,
        "DecodeEntropyInit must cap cpus and write them back before creating the pool")
    require(pool_create < threading_line,
            "threading must be derived after the entropy worker pool is created")

    update = _function_region(
        demoasic,
        "void UpdateCFHDDATA(DECODER *decoder, unsigned char *ptr, int len, int delta, int priority)",
        "UpdateCFHDDATA")
    case_line = _one_in(
        demoasic, update, "case TAG_CPU_MAX:",
        "UpdateCFHDDATA must parse TAG_CPU_MAX")
    cpu_limit = _one_in(
        demoasic, update, "cfhddata->cpu_limit = *((uint32_t *)data);",
        "TAG_CPU_MAX must set cfhddata->cpu_limit")
    cap_mask = _one_in(
        demoasic, update, "decoder->thread_cntrl.capabilities &= 0xffff;",
        "TAG_CPU_MAX must update the capability CPU word")
    cap_value = _one_in(
        demoasic, update, "decoder->thread_cntrl.capabilities |= cpus<<16;",
        "TAG_CPU_MAX must write the limited CPU count into capabilities")
    require(case_line < cpu_limit < cap_mask < cap_value,
            "TAG_CPU_MAX must limit cpus before updating capabilities")

    return {
        "tag_cpu_max_hits": tag_hits,
        "entropy_init_region": entropy,
        "fast_runs_region": fast_region,
        "case_line": case_line,
        "threading_line": threading_line,
    }


class WorkerAnchorTests(unittest.TestCase):
    def test_rca160_worker_anchor_contract(self):
        report = validate(CODEC)
        self.assertEqual(report["tag_cpu_max_hits"], {"DemoasicFrames.cpp": 1})
        self.assertLess(report["case_line"], report["threading_line"])
        self.assertLess(report["entropy_init_region"][1], report["fast_runs_region"][0])


class MutatedCopyTests(unittest.TestCase):
    def copy_codec(self):
        temp = tempfile.TemporaryDirectory(prefix="rca160-worker-anchor-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "Codec"
        shutil.copytree(CODEC, root)
        return root

    def insert_in_function(self, path, signature, label, inserted):
        line = _unique(path, signature, label)
        _, last = contract.function_region(path, line)
        lines = path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").split("\n")
        lines.insert(last - 1, inserted)
        path.write_text("\n".join(lines), encoding="utf-8")

    def test_decoder_parsing_tag_cpu_max_is_refused(self):
        codec = self.copy_codec()
        decoder = codec / "decoder.c"
        self.insert_in_function(decoder, "void DecodeEntropyInit(DECODER *decoder)",
                                "DecodeEntropyInit", "\tcase TAG_CPU_MAX: break;")
        with self.assertRaisesRegex(WorkerAnchorError,
                                    r"TAG_CPU_MAX must not be parsed in decoder\.c"):
            validate(codec)

    def test_threading_on_tag_cpu_max_is_refused(self):
        codec = self.copy_codec()
        decoder = codec / "decoder.c"
        start, last = _fast_runs_region(decoder)
        lines = decoder.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").split("\n")
        replaced = 0
        for index in range(start - 1, last):
            if re.match(r"^\s*threading\s*=", contract.strip_comment(lines[index])):
                lines[index] = "threading = TAG_CPU_MAX;"
                replaced += 1
        self.assertEqual(replaced, 1)
        decoder.write_text("\n".join(lines), encoding="utf-8")
        with self.assertRaisesRegex(WorkerAnchorError,
                                    r"threading must depend on pool\.thread_count"):
            validate(codec)

    def test_duplicate_tag_cpu_max_occurrence_is_refused(self):
        codec = self.copy_codec()
        demoasic = codec / "DemoasicFrames.cpp"
        self.insert_in_function(
            demoasic,
            "void UpdateCFHDDATA(DECODER *decoder, unsigned char *ptr, int len, int delta, int priority)",
            "UpdateCFHDDATA", "\tcase TAG_CPU_MAX: break;")
        with self.assertRaisesRegex(
                WorkerAnchorError,
                r"TAG_CPU_MAX must appear exactly once in upstream/Codec"):
            validate(codec)


if __name__ == "__main__":
    unittest.main()
