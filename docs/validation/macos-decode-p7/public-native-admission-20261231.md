<!-- Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under the MIT License or Apache License, Version 2.0.
See LICENSE-MIT and LICENSE-APACHE for details. -->

# P7.A · Public AVI CpuHost admission and pixel comparison

[Issue #47](https://github.com/louis-0hrs/HyperCine/issues/47) ·
[#381](https://github.com/louis-0hrs/HyperCine/issues/381) ·
31 December 2026 · Windows x86_64, MSVC 19.44.35229 Release; Linux x86_64, GCC 14.2.0 Release; Apple arm64, AppleClang 21.0.0.21000101 Release

**The public CpuHost decoder now produces 96 of 96 pictures** from the
unchanged public AVI — 24 packets at Full, Half, Quarter and Eighth — and
all four active/ordered digest pairs match the published values. This
supersedes the refusal observation of [30 December](public-native-boundary-20261230.md),
which remains the record of the Apple M2 Pro run on the pre-admission
parser. The [CpuHost profile](../CPU_HOST_PICTURE.md) now admits the
positive input-format hint at or above the upstream threshold 100 and the
optional-signed channel metadata (#898, integrated as `cdac130d`). This
manual audit therefore verifies admission with a pixel comparison instead
of a refusal; it is not a new parser or codec result.

## Results on Windows x64 (local, CPU only)

| Check | Result per process |
|---|---|
| Unchanged public AVI, 24 packets | 24/24 admitted by the CpuHost profile, 30 band descriptors each |
| CpuHost Full, Half, Quarter, Eighth | **96/96** `Ready` pictures |
| Published active/ordered digest pairs | **8/8** matched (four stops × active, ordered) |
| 128×128 control field matrix | 40 combinations × 4 stops = 160 requests: **120** accepted, **40** `InvalidSample`, **0** `UnsupportedEncodingMode` |
| Accepted control combinations | each equals the SDK p10 golden (Full) or the original control decoded at the same stop in the same process |
| Refused control combinations | 40 failed tickets on the same single slot; 40 recoveries, **1,310,720** exact p10 value comparisons |
| Flipped control tag `+71/12` | 1 refusal and 1 recovery, **32,768** exact p10 value comparisons |

The public decoder is used through its regular API: one worker, one slot,
planar top-down 10-bit Y/Cb/Cr, BT.709 VideoSystems. Every picture is
serialized as tight top-down Y, Cb, Cr little-endian 16-bit words, the
same layout the separate [internal reconstruction](../../../tests/decoder_differential/avi_cpu_layers.cpp)
writes. The digests below are those published in
[`check_avi_cpu_layers.py`](../../../tests/decoder_differential/check_avi_cpu_layers.py);
only Full has an external Windows observation, the three coarser stops are
regression values from the separate internal arithmetic.

| Stop | Active (24 concatenated pictures) | Ordered (24 frame digests) |
|---|---|---|
| Full | `cb5f9387c161b042a430c0c14c05b60d63889366da54777579a14e3742590f7b` | `04ca94759696141a07b6639e755a9dbced8a7677bb54a87e476eee87df910571` |
| Half | `2a944b5a0d9022ff81f512c34e487297fe9e8bc8ea1aa39ccb8759c6ca316add` | `397936cbafb7c6959920d99d1694cf39f938f5fea18d96046e1f0a2c6e93475f` |
| Quarter | `ff597283e507f1bf5627d2907df22a8a8bed9d7367689bef714a1eb7bfd010c5` | `27163229af399a74a47ecfe37d85d8fb8b54b07f22246de8ef08055cdb29a871` |
| Eighth | `0e3586bb5b3da4e9a99bc123d3133e4bd530ed629b931721334b96345055fa76` | `4856db8543d2f28dad02583bfebe771d076bba93f6512e5b3351241c16fb0d45` |

## Results on Linux x86_64 and Apple arm64 (manual, 31 December 2026)

The same commit `e0dc0092` (tree `e6ddabee`) was built CPU-only in Release
and the unchanged probe source was compiled on both hosts. Both reproduce
the Windows observation byte for byte: 24/24 admitted packets, 96/96
`Ready` pictures, 8/8 published digest pairs matched, and the exact
100-byte admission observation (SHA-256
`7ff8fb9995aee9de496a07f268c3144b5e820ae5621230feca0bdeff17f6d4c3`). The
1,218-byte field report is identical to Windows (SHA-256
`b1d2c68845f54dabb64a6cbe3174d3d4b5f3184f4e6590f36de37f47e51817d7`).

| Host | Toolchain | Probe SHA-256 | Admission / field checks |
| --- | --- | --- | --- |
| Linux x86_64 | GCC 14.2.0, CMake 3.31.6, Ninja 1.13.0, CPython 3.13.5 | `e9845629cca11cc2a14279b99dac647c171849eb84fd823b2e7ed404ec71c9ab` | verified in 13.2 s, both `-B` and `-BO` |
| Apple arm64 (M2 Pro, macOS 26.5.2) | AppleClang 21.0.0.21000101, CMake 3.31.5, Ninja 1.13.2, CPython 3.9.6 | `3174ddf88c8efadcd7cbe856b361a4f7908a455568d338a4cf6b101d26a109ea` | verified in 5.5 s, both `-B` and `-BO` |

Both hosts pass the portable controls `test_native_boundary.py` **8/8**
in `-B` and `-BO`, match the repository fixture SHA-256 pins (public AVI,
JSON index, control, SDK p10), and pass the focused CTests **8/8**
(18.95 s on Linux, 5.81 s on Apple). The staged admission input is the
same 6,939,220 bytes on both hosts (SHA-256
`a192c3c71e78cecab52a878890150c1c2d81765e20371253ec2ad462061ca2dc`), as
is the 74,720-byte field-only input (SHA-256
`14fd662230cbd8f61724d1098726f82f062777b0cbe4f593f2e911662814946d`).
Each executable digest was checked before and after both fresh processes.

## Control field matrix

The `--verify-fields` experiment uses only the accepted 128×128 Windows
control and its SDK p10 picture, as before. The header words at byte 32
and 96 are varied on memory copies; the original AVI is never altered.

| Words inserted as signed tag/value | +71/12 | −71/12, −71/120, +71/120 |
| --- | --- | --- |
| None, one −80/0, two −80/0 | `InvalidSample` | Ready |
| −93/0 or −93/1 | `InvalidSample` | Ready |
| −92/1 or −92/2 | `InvalidSample` | Ready |
| −92/1 with −93/0, or −92/2 with either index | `InvalidSample` | Ready |

`+71/12` stays below the upstream threshold 100 and remains the refusal
control; `+71/120` is admitted as advisory metadata and the profile still
requires encoded format `+84 = 1`. The signed channel count and index are
advisory and do not alter the coded samples. Every newly admitted
combination decodes to the same pixels as the original control: Full
equals the SDK golden, and each reduced stop equals the original control
at that stop.

## Reports and identities

| Item | Value |
| --- | --- |
| Admission observation, 100 bytes LF | SHA-256 `7ff8fb9995aee9de496a07f268c3144b5e820ae5621230feca0bdeff17f6d4c3` |
| Field report, 1,218 bytes LF | SHA-256 `b1d2c68845f54dabb64a6cbe3174d3d4b5f3184f4e6590f36de37f47e51817d7` |
| Release probe (`p7.exe`, Windows) | SHA-256 `29ba604cbb588e58ad89d12c314a134a3c064052a3fcb0c8ac1c7d92f7bb66a0` |
| Release probe, Linux x86_64 | SHA-256 `e9845629cca11cc2a14279b99dac647c171849eb84fd823b2e7ed404ec71c9ab` |
| Release probe, Apple arm64 | SHA-256 `3174ddf88c8efadcd7cbe856b361a4f7908a455568d338a4cf6b101d26a109ea` |
| Staged admission input, 6,939,220 bytes | SHA-256 `a192c3c71e78cecab52a878890150c1c2d81765e20371253ec2ad462061ca2dc` |
| Staged field-only input, 74,720 bytes | SHA-256 `14fd662230cbd8f61724d1098726f82f062777b0cbe4f593f2e911662814946d` |
| Base `main` | `78800abc60046c57ae32f591c5059d5fecbf9778`, tree `84c71c77dfc7c95434ad6982d414dbe1d2a28772` |
| Public AVI | `18baa60e401a9ebddddb5691d1c23c48ab1e26bc6f6cbc1aaa5b00869a2ccb44` |
| Public JSON index | `9779aad17186a11ed3a9c54b275687453367c38a36c28f3389be27dc32e5f902` |
| Windows control | `2d9d57e3bd9334eca6e9a2e26b27df8a05555ee910bc673cdf0bd44a2671e411` |
| Windows SDK p10 | `816499be6629179393e20af57e066a295c909a03d3dcc9326ab9568dfce48d75` |

The probe pins the eight digests in source; the driver pins the exact
100-byte admission observation and the exact 1,218-byte field report.
Two fresh processes receive separate temporary copies of the staged
input. Each has a 60 s bound for the admission mode (about 9 s per
process in Release, 18.8 s for the two-process verification) and a 30 s
bound for the field mode, a 256-byte stdout limit (the field report size
in field mode) and zero allowed stderr bytes. The executable digest is
checked before starting and after each run.

## Digest scope

The eight digests cover decoded sample bytes only. For each of the 24
packets and each stop the probe serializes the three output planes in
order Y, Cb, Cr as tight, top-down, little-endian 16-bit words of the
10-bit samples, with Y width `width` and each chroma plane `width/2`.
Plane pitch must equal `width * 2`, so padding is rejected rather than
hashed. `active` is SHA-256 over the concatenation of the 24 picture
buffers in packet order (199,065,600 bytes at Full, 49,766,400 at Half,
12,441,600 at Quarter and 3,110,400 at Eighth). `ordered` is SHA-256 over
the concatenation of the 24 per-picture SHA-256 digests, in packet order.
The AVI length prefixes, container metadata, JSON index bytes (which only
pin and select packet payloads), control and SDK p10 files (used only for
the refusal/recovery line and the field matrix), padding, ticket/output
metadata, file names and timestamps are not part of the digest.

## Reproduce on Windows

Use a fresh checkout, x64 MSVC developer PowerShell and the CPU-only
standalone Release configuration below, omitting the macOS architecture.
With the `hypercine_decoder` and `hypercine_decode_core` targets built in
`build`, run from the root.

```powershell
$test = 'tests/macos_decode_portability'
cl.exe /nologo /std:c++17 /O2 /DNDEBUG /EHsc /MD /W4 /Iinclude `
    /Fobuild/p7.obj /Febuild/p7.exe "$test/native_public_boundary.cpp" `
    build/hypercine_decoder.lib build/hypercine_decode_core.lib
if ($LASTEXITCODE) { throw 'probe build failed' }
$pin = (Get-FileHash build/p7.exe -Algorithm SHA256).Hash.ToLowerInvariant()
foreach ($opt in '-B','-BO') {
    python $opt "$test/test_native_boundary.py"
    if ($LASTEXITCODE) { throw 'portable controls failed' }
    python $opt "$test/check_native_boundary.py" --verify-fields build/p7.exe $pin
    if ($LASTEXITCODE) { throw 'field observation changed' }
    python $opt "$test/check_native_boundary.py" --verify-admission build/p7.exe $pin
    if ($LASTEXITCODE) { throw 'admission observation changed' }
}
```

The probe build emits no warnings at `/W4` on MSVC 19.44.35229. The
previous binary lines of the 30 December report (Apple arm64, ASan/UBSan,
Rosetta, Wine-free Linux GCC) bind the pre-admission probe and are not
reused here; Linux x86_64 GCC 14.2.0 and Apple arm64 AppleClang 21 were
re-run manually on this revision as recorded above. The source keeps only
standard C++17 and the portable driver imports only the standard library
and the audit helpers.

## Reproduce on Linux and macOS

Use a fresh checkout and the CPU-only standalone Release configuration
above (omit `-DCMAKE_OSX_ARCHITECTURES` on Linux), with the
`hypercine_decoder` and `hypercine_decode_core` targets built in `build`.
On Linux compile with `g++`; on macOS use `clang++ -std=c++17 -arch arm64`
instead and `shasum -a 256` for the digest. Both builds emit no warnings.

```sh
suite=tests/macos_decode_portability
g++ -std=c++17 -O3 -DNDEBUG -Wall -Wextra -Werror -pedantic-errors -Iinclude \
  "$suite/native_public_boundary.cpp" \
  build/libhypercine_decoder.a build/libhypercine_decode_core.a \
  build/libhypercine_cpu_isa.a build/libhypercine_quality_state.a \
  -o build/p7_public_boundary
sha256sum build/p7_public_boundary
set -- "$(sha256sum build/p7_public_boundary | cut -d' ' -f1)"
for opt in -B -BO; do
  python3 "$opt" "$suite/test_native_boundary.py" || exit 1
  python3 "$opt" "$suite/check_native_boundary.py" --verify-fields build/p7_public_boundary "$1" || exit 1
  python3 "$opt" "$suite/check_native_boundary.py" --verify-admission build/p7_public_boundary "$1" || exit 1
done
```

## Local checks

- Windows 11 x64, MSVC 19.44.35229 Release, CMake 3.31.12, Ninja 1.13.2,
  CPython 3.12.10. Portable controls `test_native_boundary.py` **8/8 OK**
  in both `-B` and `-BO` (2.6 s and 2.4 s).
- Focused CTests **8/8** passed in 36.91 s: `test_decoder_cpu`,
  `cpu_host_picture`, `cpu_host_picture_reduced`,
  `cpu_host_encoder_packets`, `reduced_decode_reference`,
  `p7_plane_contract`, `p7_json_contract`, `p7_public_sdk_fixture`.
- Three deliberate mutations, each restored afterwards, made the driver
  exit 1 with the fixed diagnostic: (a) one hex digit changed in the pinned
  Full ordered digest, (b) the threshold constant lowered to 12 in the
  probe, (c) the driver's refused-row pin changed to `Ready`.
- The full serial strict standalone gate (`ci/run_standalone.py --system
  Windows --machine x86_64`, fresh Ninja standalone Release build of this
  tree): **297/297** registered and passed, 0 failed, 0 skipped,
  3,823.46 s, `ctest_parallel_jobs: 1`.
- Linux x86_64 (GCC 14.2.0, CMake 3.31.6, Ninja 1.13.0, CPython 3.13.5)
  and Apple arm64 (AppleClang 21.0.0.21000101, CMake 3.31.5, Ninja 1.13.2,
  CPython 3.9.6): portable controls **8/8 OK** in `-B` and `-BO`; focused
  CTests **8/8** (18.95 s and 5.81 s); both verification modes exit 0
  against the pinned executable and produce the exact 100-byte observation
  and 1,218-byte field report above.

## Limits

Digest equality is a comparison against published values, not a new
external reference: only Full has the external Windows observation, and
the three coarser stops remain regression values. This observation adds
no automated CI requirement, no tolerance, no golden change, no decoder
or parser change, no GPU, SDK, VC-5, product or P7.B claim. Linux x86_64
and Apple arm64 re-ran the manual admission and field checks on this
revision; the manual ASan/UBSan probe remains **NOT_RUN** (the hosted
Linux ASan/UBSan standalone suite passes on the same head but does not
run this probe), and the 30 December pre-admission sanitizer rows are not
reused. The earlier [public refusal record](public-native-boundary-20261230.md)
and all input bytes stay immutable.
