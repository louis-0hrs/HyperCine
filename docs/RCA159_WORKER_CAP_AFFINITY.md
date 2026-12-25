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
`PROCESSING_ALL_ON` by the probe. The packet is the deterministic 1920x1080 BGRA
gradient encoded once per run by the probe (364240 bytes, SHA-256
`f14b6bb2b6a2ecc24c6637e61c0d5dc98cde2f35d88e2ed7505d47b902d8eb1d`); no
private bytes are used or emitted.

Every arm emits one `*.jsonl` per fresh process in the existing probe
vocabulary consumed by `ci/build_rca159_evidence.py`, plus a sanitized report.
Evidence kind is **`linux_synthetic_control`** and classification is
**`SYNTHETIC_CONTROL`**: this is not an original-SDK matched-input oracle and
is never reported as `PASS`.

## Measured on this host (2026-12-25)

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

That observation is a bounded, host-contended sample, not a divergence-rate
claim: `n = 20` per arm in one run, and the shared host can preempt processes
for reasons unrelated to this harness.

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

## Reproduce

```sh
cmake -S . -B <build-dir> -DCMAKE_BUILD_TYPE=Release \
      -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_METAL=OFF \
      -DPython3_EXECUTABLE=/usr/bin/python3 -DHYPERCINE_BUILD_TESTS=ON
cmake --build <build-dir> -j8
ctest --test-dir <build-dir> -R rca159_worker_cap_affinity_contract --output-on-failure
ctest --test-dir <build-dir> -R rca159_worker_cap_affinity_positive --output-on-failure

python3 -B tests/rca159_worker_cap/worker_cap_affinity.py \
    --probe <build-dir>/hypercine_decoder_thread_probe \
    --out <arms-out-dir> --lp 1 2 4 8 --processes 20 --timeout 20
```

Exit codes: 0 means the run completed cleanly (still `SYNTHETIC_CONTROL`, never
`PASS`); 1 means blocked/incomplete (timeout, non-clean exit, missing
measurement); 2 means usage or invalid plan.
