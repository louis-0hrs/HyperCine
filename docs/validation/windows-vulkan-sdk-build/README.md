# Windows Vulkan SDK build and fail-closed device refusal (issue #420)

Recorded 2026-12-09 on the Windows x86_64 CPU lane. Scope: the first bounded
slice of [#420](https://github.com/louis-0hrs/HyperCine/issues/420) Deliverable 1
— the SDK-present Windows configure/build and the device-admission refusal — not
the complete frontend and not a GPU claim.

Machine-readable summary: `docs/validation/windows-vulkan-sdk-build/validation.json`.

## Environment

| Item | Value |
|------|-------|
| OS | Windows 11 Pro 10.0.26100, QEMU guest, 16 logical CPUs |
| Compiler | MSVC 19.44.35229 (Visual Studio 2022 Build Tools, x64); toolset directory `14.44.35207` |
| CMake | 3.31.12 |
| Vulkan SDK | 1.4.363.0 (`glslc`, `glslangValidator`, headers, `vulkan-1.lib`) |
| Vulkan loader | `vulkan-1.dll` 1.4.363.0 (system32, vendor default install) |
| Vulkan ICD | none registered under `HKLM\SOFTWARE\Khronos\Vulkan\Drivers` |
| `vulkaninfo --summary` | `Failed to detect any valid GPUs in the current config` |
| Python | 3.12.10 |

The loader is present and the SDK is installed, so this host exercises the
real admission path with zero usable Vulkan physical devices — the
configuration the fail-closed refusal exists for. A physical GPU (NVIDIA Tesla
M4) is present, but no Vulkan ICD is registered and no software ICD is
installed, so there is no Vulkan physical device and no dispatch is possible
here.

## 1. SDK-present configure and build

```
cmake -S . -B build-vulkan -G "Visual Studio 17 2022" -A x64 \
  -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF \
  -DHYPERCINE_ENABLE_VULKAN=ON -DHYPERCINE_BUILD_TESTS=ON
cmake --build build-vulkan --config Release --target test_vulkan_filmscan3
```

**PASS.** `find_package(Vulkan)` located the SDK 1.4.363.0, the deterministic
SPIR-V embedder built the three shaders, `hypercine_standalone` linked with
`VK_NO_PROTOTYPES` and no GPU SDK runtime requirement, and
`test_vulkan_filmscan3.exe` linked.

Shader fingerprints from the generated manifest are byte-identical to the
Linux/A2 record in `docs/validation/linux-vulkan-p1/`:

| shader | words | fnv1a64 |
|--------|-------|---------|
| `color_cg709` | 1968 | `b382a2254df10ccb` |
| `wavelet_h26` | 2024 | `2c3e3eae4d8e5abc` |
| `wavelet_v26` | 2022 | `40fc48953eed6386` |

So the embedder is reproducible across the two build hosts, not just across
repeated runs on one.

## 2. Device refusal with a real loader (native, executed)

```
test_vulkan_filmscan3.exe                 -> "Vulkan device unavailable: no Vulkan physical devices"
                                             "SKIP (no Vulkan device; not required)"      exit 77
test_vulkan_filmscan3.exe --gpu-required   -> "Vulkan device unavailable: no Vulkan physical devices"
                                             "GPU REQUIRED run: FAIL (no Vulkan device)"  exit 1
```

Both runs are native: the real loader, the real discovery code and the real
binary. Neither run falls back to the CPU, and neither reports a parity result.
The optional run's 77 is the documented `SKIP_RETURN_CODE`; the required run's 1
is the fail-closed refusal.

## 3. New device-independent CTest control

`tests/test_vulkan_device_refusal.py` runs the same binary twice — as CTest does
and with `--gpu-required` — and binds the two results:

* not required: 0 (parity PASS) or 77 (no device), nothing else
* required: 0 (real parity on GPU hardware) or 1 (documented device-less or
  software-device refusal), **never 77**
* a device-less refusal must be the documented no-Vulkan-device refusal of both
  runs, so a host without a Vulkan physical device cannot be mistaken for a
  device that passed
* every device-bearing run (including a software-device refusal) must print
  exactly one explicit `Vulkan device type: <type> (software=0|1)` line; the
  type name and marker must agree. Only `discrete-gpu`/`integrated-gpu` with
  `software=0` are GPU hardware; `cpu`/`virtual-gpu`/`other` with `software=1`
  are refused. A missing, duplicated, unknown or contradictory line is a
  violation, never an implicit hardware pass
* on a software Vulkan device (llvmpipe), the non-required run may pass, but
  the required run must report `GPU REQUIRED run: FAIL (selected device is not
  GPU hardware)`, never exit 0; the two runs must agree on software vs hardware
* a parity mismatch stays a failure, and a fake PASS without a device line is
  rejected

Registered as `vulkan_filmscan3_device_refusal_control` and
`..._optimized` (labels `vulkan;negative-control`). It is device-independent:
on a host with GPU hardware both runs reach the parity harness, on a
software-only host the required run must refuse, and on a host without a
Vulkan physical device the required run must refuse.

### Causal controls (deterministic, disposable synthetic children)

Three synthetic children - all outside the repository - were run through the
same control and through a disposable CMake project that registers them the way
CTest registers the parity test:

| synthetic child | control result | CTest on the plain registration |
|-----------------|----------------|-------------------------------|
| always skips, even for `--gpu-required` | **FAIL**: "a GPU-required run must never report a skip" | **Skipped**: "100% tests passed, 0 tests failed out of 1" |
| prints `RESULT: PASS` with no device line, exit 0 | **FAIL**: "a passing non-required run must name the Vulkan device" | **Passed**: "100% tests passed, 0 tests failed out of 1" |
| refuses with exit 1 but drops the documented line | **FAIL**: "non-required run returned 1" | Failed (already caught) |

The last column is the defect this control closes. On the existing registration
alone, a required run that degrades to a skip and a run that prints a PASS
without ever naming a device are both recorded as success; the control rejects
each. Only the third regression was already caught by the exit code.

Follow-up 2026-12-31: the control now also rejects a software device counted as
a GPU-required success and accepts the documented software-device refusal.
Deterministic cases cover both, and the real binary was exercised with the
llvmpipe ICD (`--gpu-required` exits 1 with the hardware refusal line).
Controller follow-up: every device-bearing run (pass, parity failure or
software refusal) must now print exactly one explicit
`Vulkan device type: <type> (software=0|1)` line. The harness accepts only
`discrete-gpu`/`integrated-gpu` with `software=0`; `cpu`, `virtual-gpu`,
`other` and unknown types are refused with exit 1. Missing, duplicated,
unknown or contradictory markers are deterministic violations, never an
implicit hardware assumption.

Against the real binary the control passes on this host and states which
evidence it produced:

```
1/2 vulkan_filmscan3_cpu_parity .............. Skipped  0.67 sec
2/2 vulkan_filmscan3_device_refusal_control ... Passed   1.76 sec
RESULT: PASS (required run refused fail-closed; Vulkan dispatch NOT_RUN on this host)
```

## 4. Full available CTest in this configuration

`ctest --test-dir build-vulkan -C Release --output-on-failure`, standalone,
Vulkan ON, all targets built:

```
99% tests passed, 2 tests failed out of 176
Total Test time (real) = 1853.65 sec
```

CTest counts the two failed tests against the 176 total, so 174 were not
failed (the 99% figure); one of those 174 was reported as skipped
(`vulkan_filmscan3_cpu_parity`, exit 77, no device). Actual passes: **173
passed, 1 skipped, 2 failed** out of 176. Both new controls passed (1.79 s and
1.78 s). The earlier summary that called all 174 "passed" double-counted the
skip.

Both failures are the same VC-5 ledger test, and both are host speed, not this
change:

```
16 test_vc5_synthetic_ledger           Timeout at 120.02 s
17 test_vc5_synthetic_ledger_optimized Timeout at 120.08 s
```

Standalone runs of that test on this guest measured **117 s and 121 s** against
its registered **120 s** `TIMEOUT`. The same test passes at **118.5 s** in the
pre-existing `build/` configuration, which does not contain this change, and the
first attempt in this configuration passed the `-O` variant at **107.25 s**. So
the result sits inside the measurement noise around the limit on this host
class. `tests/test_vc5_synthetic_ledger.py` and its tools belong to #303 and are
untouched here; the measurement is reported on that issue rather than patched
from this lane.

## 5. Explicitly not claimed

* No real Vulkan dispatch, packet or plane equality, ordered frames, active
  bands, quant/scale entries or coefficient hashes: no device exists here.
* No six-profile Low/Medium/High/FilmScan1/2/3 qualification, no 1080p/4K/8K
  GPU geometry, no resource or rollback evidence, no validation-layer run.
* No software-Vulkan result; `vulkaninfo` finds no ICD and none was installed.
* No macOS/Linux/Vulkan-ON lane, no hosted-CI result and no CI work here: no
  workflow enables `HYPERCINE_ENABLE_VULKAN` (only the CUDA build passes it as
  `OFF`), so this receipt is local, not a qualification.
* No performance, FPS or throughput claim; `#419`'s admission/lifetime slice
  and `#259`'s shared writer contract are untouched.

## 6. Follow-up for the maintainer (not done here)

The SDK-present Windows build only runs where a maintainer or agent configures
it explicitly, because no workflow sets `HYPERCINE_ENABLE_VULKAN=ON`. A Windows
or SDK-header compile regression therefore stays invisible to required checks.
Adding a hosted job would spend CI budget, so it is left to the maintainer under
the current #349 routing policy; this change only makes a local Vulkan-enabled
lane fail closed on the refusal contract.
