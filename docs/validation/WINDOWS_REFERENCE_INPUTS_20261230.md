<!-- Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under the MIT License or Apache License, Version 2.0.
See LICENSE-MIT and LICENSE-APACHE for details. -->

# Reproducing the Windows reference input hashes

On 2026-12-30 the portable generator reproduced **40/40 small inputs, 16/16
Tier A HD inputs and 120/120 sequence inputs** on Windows x64. The first 16
sequence inputs repeat the Tier A HD frames. There are 120 distinct HD images
across the two lists. A single call with the sequence index reproduced only
the first five Tier A HD inputs.

This is the input-only part of [#10](https://github.com/louis-0hrs/HyperCine/issues/10).
It preserves [the #704 observations](https://github.com/louis-0hrs/HyperCine/pull/704)
outside the [pinned corpus](../../tests/reference_corpus/README.md).
The 128×128 rows still record **0/40** normalized SDK/CUDA packet matches.
The Windows report leaves binary parity and production **BLOCKED**. No archived
pixels, encoded files, private corpus, SDK or GPU were needed for this check.
Encoder state, decoded pixels and conformance remain unqualified.

## Why the first five HD frames match both ways

Let `p` be the pattern enum value and `i` the manifest frame index. Use
[the generator](../../tests/reference_frame_generator.h) with seed
`0x1337BEEF` and tight top-down BGRA8. The pitches are 512 and 7,680 bytes
for 128×128 and 1920×1080 respectively. Hash every byte of the image.

1. Call `GeneratePhase3AFrame` with frame index **p** and pattern **p**.
   This builds the archetype and already stamps it where the dimensions allow.
2. On a fresh copy call `StampFrameIdentityBlocks` with index **i** and
   the same pattern. This is the procedure used by the
   [reference probe](../../tools/hypercine_reference_probe.cpp).

| Procedure | 128×128 | Tier A HD | Sequence HD |
| --- | ---: | ---: | ---: |
| Archetype at p, restamp i | 40/40 | 16/16 | 120/120 |
| Generate directly at i | 13/40 | 5/16 | Not run |
| Keep the archetype at p | 40/40 | 5/16 | Not run |
| Archetype at p, restamp i + 16 | 40/40 | 0/16 | Not run |

For HD frames 0–4, `i == p`. For frames 5–15, direct generation
reproduced the correct stamp region but changed the surrounding image.
Keeping the archetype instead retained the original stamp for **p**.
Changing just the second stamp to **i + 16** altered the region in all
16 images and left every byte outside it unchanged in the hash comparison.
The region covers pixels 0–511 of rows 0–95, including the detail band
on rows 64–95.

At width 128 the stamp does nothing. The 40 rows have only **11 distinct
images**, one per pattern with this procedure. The digest cannot identify
the frame number there. A separate 256×128 comparison disabled stamping by
geometry and changed the generator index from 0 to 5. Only `FlatBlack`,
`FlatMidGray` and `FlatWhite` stayed byte-identical. Both gradients and the
six other patterns changed.

## Tier A HD measurements

Each two-step digest below matched the corresponding `input_sha256` in
[`manifest.json`](../../tests/reference_corpus/manifest.json) and in the
[sequence](../../tests/reference_corpus/phase3a_1080p_120_manifest.json).
The last column reports the single-call control.

| i | p | Pattern | Measured SHA-256 | Direct match |
| ---: | ---: | --- | --- | --- |
| 0 | 0 | `FlatBlack` | `760ea8d69feb7f0d9bc12a2ebcc0d4ed037deea9c85391e289021b4ce4bd74b9` | yes |
| 1 | 1 | `FlatMidGray` | `72bd977203155e3f2bae4fe9849ae3531a1f63ea914d1d295b2773bb975dbc80` | yes |
| 2 | 2 | `FlatWhite` | `22835c812c4fa1abb7fff5e3d8a108cfc1efebcf48e810cf99d74f06636cdf0c` | yes |
| 3 | 3 | `HorizontalGradient` | `b1a98238671a4911a493c980a7f42edd65ba2c1326e6afa64e6839759071ee57` | yes |
| 4 | 4 | `VerticalGradient` | `7d76bb77e5b0b9b453267c1c833d720868a93ad118748af5b810a93ef7a96030` | yes |
| 5 | 9 | `LowDetailPhotographicSynthetic` | `a287368b73d7e093ed8a197bb9e784436844e3fe8bc1f431d1a316b9a5c8a799` | no |
| 6 | 7 | `DeterministicNoise` | `9bd7cc9db72c7424eea3cdb423f9582fef24c42baf089b6441197e0b9581fe53` | no |
| 7 | 8 | `HighFrequencyPattern` | `825b36833e483c8b1c31ce4cc09c9dad5c26dd68fd72a4f7739df6975e5ec889` | no |
| 8 | 7 | `DeterministicNoise` | `8593c3a17ed54702df6dca9678620744acbf4aa357757a134ee6ffa078a5634a` | no |
| 9 | 8 | `HighFrequencyPattern` | `06d0ada5b683f944fdf609806fad5aab09770bb9d59a435633d949d0d30e4132` | no |
| 10 | 7 | `DeterministicNoise` | `abf31d2bde84d87070f80bfd7945375351b2d38c6033d1378daaa8ce8ff5630d` | no |
| 11 | 8 | `HighFrequencyPattern` | `bc7d47985249a1d173a3f8d0d3232b4f5746673a1130251c36569a56a827a8e2` | no |
| 12 | 5 | `Checkerboard` | `e8a96a6baaa6d3694b04573e81427d66508b2251de1d395405f5e589a1376ba9` | no |
| 13 | 6 | `HardEdges` | `217671c82b8fcb89a3586dc8bab1fedd46798d49dffb41e082e643691c833878` | no |
| 14 | 10 | `HighDetailPhotographicSynthetic` | `f28da5114161487e25e08dbb61cd59d337194d0d931bf896ce5cc4835c93c821` | no |
| 15 | 5 | `Checkerboard` | `23625baa230e1cfacd541b35db625da798600a0d0a1f07b9fcf198087858c4c5` | no |

## Reproduction

The source baseline was `f65855deb359397cc5fcb328e7540f54d7922df6`
on Windows 11 x64, MSVC 19.44 Release, CPython 3.12.10 and CMake 4.4.4.
The Git tree for `tests/reference_corpus` was
`8902d868d4ca2ed667a7c15d7658c880e8c6aba8`. The generator header at LF
had SHA-256 `14328b642368ad4b2f1667f9cedac44825e401502d12a7d638bcfcedf2b94672`.
No corpus contents, provenance records or pins changed.

With an SDK-free Release standalone build, run the existing HD checks from
the repository root. The input gate selects 1920×1080 only. Its 16 and 120
rows agreed with the measurement below by index, order, pattern and digest.

```powershell
ctest --test-dir build-standalone -C Release -j1 --output-on-failure -R '^(windows_reference_inputs|windows_reference_report_artifact|windows_reference_report_provenance|windows_reference_guardrails|reference_corpus_manifest_contract|reference_corpus_manifest_contract_optimized|windows_reference_process_contract)$'
python -B ci/test_standalone_gate.py RequiredCommandReferenceCorpusContentTests
python -B -O ci/test_standalone_gate.py RequiredCommandReferenceCorpusContentTests
```

For each list, concatenate the **binary** 32-byte two-step digests in
manifest order, including repeated frames, then take SHA-256 once.

| List | Ordered SHA-256 |
| --- | --- |
| 128×128 | `e6dd37287f0c614a546ee7ffbc6c4330d0db0dd336ebf77f0859f69e7da6614d` |
| Tier A HD | `42a171a05f7e8efb97d3bb4e85582a0e205582606e757c1ea771d2edde67af83` |
| Sequence HD | `4b3d9a7a38691e59c600ebd7f73bdcd1abf479fd9cc7fcb63448311182bd2fc2` |

<details>
<summary>Repeat the small frames, HD table and index controls on Windows</summary>

In a fresh directory outside the checkout, save the two blocks as
`input-check.cpp` and `input-check.py`. Set `$scratch` to that directory.
Run the commands below from the repository root in an x64 MSVC developer
PowerShell. The reader writes one image to a binary pipe per invocation.
The driver checks the full ordered record, including the control hashes,
then prints the counts and ordered digests above. It uses the same generator
as the probe, so this is a check on the calling procedure.

```powershell
cl.exe /nologo /std:c++17 /EHsc /utf-8 /MD /W4 /WX /O2 /DNDEBUG /Iinclude /Itests "$scratch/input-check.cpp" "/Fo$scratch/input-check.obj" "/Fe$scratch/input-check.exe" /link /INCREMENTAL:NO
python -B "$scratch/input-check.py" "$scratch/input-check.exe"
python -B -O "$scratch/input-check.py" "$scratch/input-check.exe"
```

```cpp
// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "hypercine/standalone.h"
#include "reference_frame_generator.h"
#include <cstdio>
#include <string>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

int main(int argc, char** argv) {
    if (argc != 6) return 2;
    const int w = std::stoi(argv[1]), h = std::stoi(argv[2]), p = std::stoi(argv[3]);
    const int body = std::stoi(argv[4]), stamp = std::stoi(argv[5]);
    if (w < 8 || w > 1920 || w % 8 || h < 1 || h > 1080 || p < 0 || p > 10 ||
        body < 0 || body > 135 || stamp < -1 || stamp > 135) return 2;
    const uint16_t one = 1;
    if (*reinterpret_cast<const unsigned char*>(&one) != 1) return 3;
#ifdef _WIN32
    if (_setmode(_fileno(stdout), _O_BINARY) < 0) return 4;
#endif
    namespace rf = reference_fixture;
    const auto pattern = static_cast<rf::Phase3APattern>(p);
    hypercine::standalone::AlignedVector<uint32_t> v(size_t(w) * h);
    auto* a = reinterpret_cast<uint8_t*>(v.data());
    rf::GeneratePhase3AFrame(w, h, body, pattern, a, 4*w, 0x1337BEEFu);
    if (stamp >= 0) rf::StampFrameIdentityBlocks(a, w, h, 4*w, stamp, pattern);
    return std::fwrite(a, 4, v.size(), stdout) == v.size() && !std::fflush(stdout) ? 0 : 5;
}
```

```python
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
from hashlib import sha256
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path("tools").resolve()))
from compat_process import run_bounded

exe = Path(sys.argv[1]).resolve(strict=True)
corpus = Path("tests/reference_corpus")
patterns = ["FlatBlack", "FlatMidGray", "FlatWhite", "HorizontalGradient",
            "VerticalGradient", "Checkerboard", "HardEdges", "DeterministicNoise",
            "HighFrequencyPattern", "LowDetailPhotographicSynthetic",
            "HighDetailPhotographicSynthetic"]

def image(w, h, p, source, stamp=-1):
    args = [str(x) for x in (exe, w, h, p, source, stamp)]
    data = run_bounded(args, timeout=15, stdout_limit=w*h*4, reject_any_stderr=True)
    if len(data) != w*h*4:
        raise ValueError("short image")
    return data

def digest(data):
    return sha256(data).hexdigest()

def split(data):
    # HD only. The stamp covers the first 512 pixels of the first 96 rows.
    pitch = 7680
    region = b"".join(data[y*pitch:y*pitch+2048] for y in range(96))
    body = b"".join(data[y*pitch+2048:(y+1)*pitch] for y in range(96))
    return digest(region), digest(body + data[96*pitch:])

def measure(row, controls):
    w, h, i = (row[k] for k in ("width", "height", "frame_index"))
    p = patterns.index(row["pattern"])
    if (row["frame_order"], row["pitch"], row["input_byte_length"]) != (i, w*4, w*h*4):
        raise ValueError("layout")
    data = image(w, h, p, p, i)
    hashes = [digest(data)]
    if controls:
        direct = image(w, h, p, i)
        base = image(w, h, p, p)
        shifted = image(w, h, p, p, i+16)
        hashes.extend(map(digest, (direct, base, shifted)))
        if w == 1920:
            region, body = split(data)
            if (split(direct)[0] != region or split(shifted)[0] == region or
                    split(shifted)[1] != body or split(base)[1] != body):
                raise ValueError("stamp extent")
    return [w, i, p, row["pattern"], hashes, [x == row["input_sha256"] for x in hashes]]

a, b = [json.loads((corpus / n).read_bytes())["frames"]
        for n in ("manifest.json", "phase3a_1080p_120_manifest.json")]
rows = [measure(x, True) for x in a] + [measure(x, False) for x in b]
bodies = [image(256, 128, p, 0) == image(256, 128, p, 5) for p in range(11)]

# Keep order, all control hashes and their match bits in a single LF record.
record = (json.dumps([rows, bodies], separators=(",", ":")) + "\n").encode()
if digest(record) != "13252d7cf49325a7f755b270aa69b5b5910f2f3820164c48e9337ecde8ef1e86":
    raise ValueError("input or control changed")
for group in (rows[:40], rows[40:56], rows[56:]):
    ordered = b"".join(bytes.fromhex(r[4][0]) for r in group)
    matches = [sum(col) for col in zip(*(r[5] for r in group))]
    print(len(group), "rows", len({r[4][0] for r in group}), "distinct",
          "matches", matches, digest(ordered))
```

</details>
