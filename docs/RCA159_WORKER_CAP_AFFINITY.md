# RCA #159 S4 — bounded worker-cap / affinity arms (1, 2, 4, 8 LP)

**Scope:** Linux CPU-only, test-only harness, synthetic gradient input. This is
slice **S4** of the #159 slice plan, stacked on S2 (#744) and S1 (#743).
No product code, no `upstream/` change, no decoder change, no merge or release.

**Evidence:** [`docs/validation/rca159_worker_cap_affinity_2026-12-25.json`](validation/rca159_worker_cap_affinity_2026-12-25.json).

## What was run

`tests/rca159_worker_cap/worker_cap_affinity.py` drives fresh processes of
`tools/hypercine_decoder_thread_probe.cpp` across four arms:

| arm | `TAG_CPU_MAX` | affinity | logical processors | fresh processes |
| --- | ---: | --- | ---: | ---: |
| `lp1` | 1 | lowest allowed 1 CPU | 1 | 20 |
| `lp2` | 2 | lowest allowed 2 CPUs | 2 | 20 |
| `lp4` | 4 | lowest allowed 4 CPUs | 4 | 20 |
| `lp8` | 8 | lowest allowed 8 CPUs | 8 | 20 |

Each process decodes **one** call and is given a **20 s** child timeout; on
expiry the whole process group is killed. `TAG_PROCESS_PATH` is set to
`PROCESSING_ALL_ON` by the probe. The packet is a 1920x1080 BGRA gradient
encoded once per run by the probe (364240 bytes); no private bytes are used or
emitted.

The packet bytes are **not identical across runs**. Every harness run encodes a
fresh packet, and the upstream encoder writes per-encode metadata into it: a
random 16-byte `TAG_CLIP_GUID` from `uuid_generate()`
(`upstream/EncoderSDK/MetadataWriter.cpp:325-337`, called from
`upstream/EncoderSDK/EncoderPool.cpp:457-460`) and wall-clock `DATE`/`TIME`/
`TIMC` from `time()`/`localtime()` (`upstream/EncoderSDK/EncoderPool.cpp:464-480`,
`:499`). The receipt's `packet_sha256`
`f14b6bb2b6a2ecc24c6637e61c0d5dc98cde2f35d88e2ed7505d47b902d8eb1d` is therefore
the **per-run** digest of the single packet generated for the 2026-12-25 run,
not a reproducible constant.

Measured on 2026-12-26 with the built probe:

- Four full harness runs on 2026-12-26 (`--lp 1 2 4 8 --processes 20 --timeout 20`;
  three before and one after this docs-only edit) produced four different packet
  digests — `57757da876fbcddc635a511e3d3f5be268c84f94901508f6f6f727fd6a26e91e`,
  `cb1e646732f17340981c75bd956bf012470089a43ef7083e005d88bd5c050e3d`,
  `0c84ce24d98e8888a44abe0410be3377bf548c9375bf19f945574da2e1ed2652` and
  `67f964a4db3a2e2eb4f162e155a94769228ff77c3381f3589f3dde743dacc3fe` — all
  364240 bytes, all exit **0** with status `COMPLETE` and 0 timeouts.
- Five back-to-back fresh probe packet generations produced five different
  digests; pairwise comparisons differed in 15–16 bytes, all inside the 16-byte
  GUID value at zero-based offsets 108–123 (one-based 109–124), consistent with
  the independent verification's 16-byte difference at 109–124.
- One generation in a different wall-clock second also differed in 6 timestamp
  bytes at zero-based offsets 156, 158, 159, 172, 174 and 175.
- What **is** stable: packet size (364240 bytes), the modal frame digest
  `b9312ee5ae77f923afb1db0a031f0c05a630d3a7be6a14428ba6c9a03ca4e427` in every
  arm across the receipt run and all four runs, clean process exits
  (`rc 0`) and zero timeouts. The occasional divergent calls described below
  vary from run to run.

Every arm emits one `*.jsonl` per fresh process in the existing probe
vocabulary consumed by `ci/build_rca159_evidence.py`, plus a sanitized report.
Evidence kind is **`linux_synthetic_control`** and classification is
**`SYNTHETIC_CONTROL`**: this is not an original-SDK matched-input oracle and
is never reported as `PASS`.

## Measured on this host (2026-12-25 receipt run, n = 20 per arm)

Linux x86-64 CPU-only, 48 logical CPUs, shared with other lanes. Every arm is
labelled `host_contended: true` and `vm_controlled: false`.

| arm | processes clean | timeouts | decode calls | status codes | worker threads | decoder threads | distinct digests | divergent calls |
| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| `lp1` | 20/20 | 0 | 20 | 0 | 0 | 1 | 1 | 0 |
| `lp2` | 20/20 | 0 | 20 | 0 | 2 | 3 | 2 | 1 |
| `lp4` | 20/20 | 0 | 20 | 0 | 4 | 5 | 2 | 1 |
| `lp8` | 20/20 | 0 | 20 | 0 | 4 | 5 | 1 | 0 |

All 80 processes exited with return code 0, no child timed out, and every
decode returned `CFHD_ERROR_OKAY` (code 0) at 1920x1080, pitch 7680. The modal
frame digest is `b9312ee5ae77f923afb1db0a031f0c05a630d3a7be6a14428ba6c9a03ca4e427`
in all four arms. One divergent frame was observed in each of `lp2` and `lp4`
(1/20 each); `lp1` and `lp8` observed none (0/20 each).

These per-arm distinct/divergent counts are a single host-contended sample, not
a fixed or reproducible outcome: `n = 20` per arm in one run, and the shared
host can preempt processes for reasons unrelated to this harness. Re-runs vary:
across four runs on 2026-12-26 (three before and one after this docs edit)
`lp2` showed 0, 0, 0 and 5 divergent calls and `lp4` showed 1, 0, 2 and 3,
while `lp1` and `lp8` showed 0 each time (this receipt run: `lp2` distinct 2 /
divergent 1 / modal 19, `lp4` divergent 1). The independent verification
likewise saw the `lp2` sample differ from the receipt. The table records only
the 2026-12-25 receipt run.

## Limits (not claimed)

- **No private instrumented copy.** Band `valid`/`started` words at inverse
  acceptance were not captured; the report records
  `band_valid_started_words: "not_measured_no_private_instrumented_copy"`.
  Divergent frame digests are not a live band-0 early-acceptance witness.
- **Not a VM-controlled experiment.** The host is shared with other lanes, so
  all arms are `host_contended`. Controlled 1/2/4/8-LP work belongs to the VM
  lane.
- **Worker-pool saturation.** The frozen SDK clamps the entropy worker pool to
  4 threads on this synthetic packet, so `lp8` runs 4 workers on 8 CPUs and
  `lp1` is serial (0 workers). The recorded `worker_threads` and
  `oversubscribed` flags show this instead of hiding it; no arm is oversubscribed
  by the probe's own `worker_threads > affinity_cpus` test in this run.
- **Synthetic input only.** The pinned 900396-byte matched-input packet is
  absent on this host; this arm is a `linux_synthetic_control`, not a
  matched-input or oracle result.
- **Payload bytes are per-run.** `packet_sha256` is not a cross-process
  constant (see above); only the 364240-byte size and the modal frame digest
  are stable across runs.

## Negative controls and contract tests

`tests/rca159_worker_cap/test_worker_cap_affinity.py` runs without private
bytes or a built probe:

- invalid LP counts (`0`, `3`, `5`, `16`, negative) fail plan validation, and
  `--lp 3` exits **2** before any run;
- forced child timeout marks `timed_out: true`, `clean_exit: false` on the
  process and arm, and exits **1** with `BLOCKED_INCOMPLETE`;
- unavailable affinity (`taskset -c 99999`) records a non-clean exit and exits
  **1**;
- a decode failure code and a non-zero process exit both set
  `clean_exit: false` and exit **1**;
- a clean fake run emits the expected JSONL and report vocabulary, and
  `ci/build_rca159_evidence.py` consumes all four arms.
- the optional positive CTest probes its host prerequisites before the first
  arm (`taskset` executable, and at least `max(LP)` allowed CPUs) and passes
  `--skip-if-unavailable`, so an unavailable host reports
  `SKIP_PREREQUISITES` and exit 77 (CTest `SKIP_RETURN_CODE`) with `arms: []`
  instead of starting a partial matrix. The contract/negative tests keep the
  strict behaviour: without that flag a missing `taskset` fails closed
  (`BLOCKED_INCOMPLETE`, exit 1) and a matrix larger than the allowed CPU set
  is a usage error (exit 2). A matrix that starts and is incomplete still
  exits 1, never 0 and never PASS.

## Reproduce

```sh
cmake -S . -B <build-dir> -DCMAKE_BUILD_TYPE=Release \
      -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_METAL=OFF \
      -DHYPERCINE_BUILD_STANDALONE=OFF -DPython3_EXECUTABLE=/usr/bin/python3 \
      -DHYPERCINE_BUILD_TESTS=ON
cmake --build <build-dir> -j8
ctest --test-dir <build-dir> -R rca159_worker_cap_affinity_contract --output-on-failure
# Optional positive run: exit 77 = explicit prerequisite skip on a small host.
ctest --test-dir <build-dir> -R rca159_worker_cap_affinity_positive --output-on-failure

python3 -B tests/rca159_worker_cap/worker_cap_affinity.py \
    --probe <build-dir>/hypercine_decoder_thread_probe \
    --out <arms-out-dir> --lp 1 2 4 8 --processes 20 --timeout 20
```

This is the default SDK (non-standalone) build mode in which the receipt was
produced. `HYPERCINE_BUILD_STANDALONE=ON` returns before
`add_subdirectory(tests)` in `CMakeLists.txt` and registers **0**
`rca159_worker_cap_affinity_*` tests (verified 2026-12-26), so standalone-ON is
not the mode for this evidence. The `packet_sha256` in each
`<arms-out-dir>/report.json` is the per-run digest of that run's synthetic
packet.

Exit codes: 0 means the run completed cleanly (still `SYNTHETIC_CONTROL`, never
`PASS`); 1 means blocked/incomplete (timeout, non-clean exit, missing
measurement); 2 means usage or invalid plan.

## Source binding

The receipt is bound to slice S4 head
`da8f03b45375de1e7658ac70e237369c0f44c5bf`, tree
`614b5403350428d5e6f914c50eae3b863096e7e4`, branch
`test/159-s4-worker-cap-affinity-20261225`. It is stacked on S2 head
`7b50a543d739025b64c51546ca395a1b269555f2` / tree
`f78f8ec748b27548c79e2db0d6cadd792b827c4c`, with stack base
`34cb6583bb83640f8bb61cc0fdb16f42393ee4e9` (merge of PR #741). No `upstream/`
file was modified.
