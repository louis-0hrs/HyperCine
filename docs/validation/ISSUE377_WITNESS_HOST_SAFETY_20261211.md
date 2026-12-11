# #377 — host-safe containment witness (independent review follow-up)

Windows x86_64 CPU/Python lane, 2026-12-11. Independent review of Draft
[#488](https://github.com/louis-0hrs/HyperCine/pull/488) at exact head
`dd918bc69795b7a4e3e296a297b28a179d310edb`. This branch is stacked on that
head; it does not edit #488. One test file changed plus this receipt. No
production runner, interface, CMake registration, workflow or frozen
`upstream/` change.

## The finding

The repaired negative arm reads the witness counter with
`Path.read_text()` while the grandchild publishes it with
`pending.write_text(...) ; pending.replace(beats)` every 50 ms. On Windows
`open()` does not share delete, so the reader and the replace collide in both
directions. On the reviewed head, `test_ended_parent_with_descendant_pipe_never_yields_partial_json`
was red in **2 of 30** isolated runs on an idle 16-logical-CPU host, in two
modes:

- `PermissionError: [Errno 13] Permission denied: ...\descendant-heartbeat`
  from `heartbeat()` — the read opened a delete-pending name.
- `AssertionError: 12 != 11 : owned grandchild survived cleanup` — one last
  heartbeat landed in the kill window after the counter was sampled. That is a
  sampling race, not a survivor, but the arm reports a survivor.

A controlled probe outside the test code shows the other direction: while one
process holds `descendant-heartbeat` open for reading, the writer's
`os.replace()` fails with `WinError 5` and the writer is gone after 80
reader-held iterations. A witness that a reader can stop is not a witness.

The focused module on the reviewed head is 36/36 OK in both Python modes
(11.6 s / 11.8 s), which is why a single run can look green.

## The correction

- The grandchild keeps one `open(beats, "ab", buffering=0)` handle and appends
  one byte per beat, so no side replaces the file while another has it open.
- `heartbeat()` counts bytes with `path.stat().st_size` and never opens the
  live counter, so no reader can make the writer fail.
- The arm samples a **settled** counter after the refused run
  (`settled_heartbeat`: two equal reads one heartbeat interval apart, bounded),
  so one beat already in flight is not reported as a survivor. A real survivor
  keeps advancing every heartbeat interval and never settles.

The verdict semantics, the strict negative deadline controls, the 1.0 s / 2.0 s
observation and the production runner are unchanged; no budget was inflated,
disabled or excluded. `tools/compat_process.py` is untouched.

## Causal controls on this branch

- `test_one_heartbeat_in_flight_is_not_a_survivor` runs a child whose last
  beat lands after the first sample and asserts that the strict
  sample-then-observe shape reports a survivor while the settled sample does
  not. Its first half is the causal arm for the sampling race.
- `test_heartbeat_witness_tolerates_a_reader_holding_the_file` drives the real
  witness script while the test holds the counter open for one second and
  requires the heartbeat to keep advancing. With the previous
  replace-based counter in a disposable copy of the same test, it is **RED**:
  `AssertionError: 0 not greater than or equal to 10 : heartbeat stalled
  while a reader held the file`.
- The negative arm itself is the repair control: on the reviewed head it was
  red in 2 of 30 runs; with this branch it was 30/30 on an idle host and
  30/30 under 16 CPU burners on a 16-logical-CPU host.

## Executed on this host

Windows 11 Pro x86_64, Python 3.12.10, MSVC 19.44 (VS 17 2022 Build Tools),
CMake/CTest 3.31.12, Ninja, FFmpeg/ffprobe 9.0.2, CUDA/Vulkan/Metal off.

- `python -B tests/test_compare_sdk_oracle.py`: **38/38 OK** in 16.5 s;
  `python -B -O tests/test_compare_sdk_oracle.py`: **38/38 OK**.
- `test_ended_parent_with_descendant_pipe_never_yields_partial_json`:
  **30/30** isolated runs and **30/30** with 16 busy-loop processes.
- Full strict standalone gate: see the pull request for the exact configure,
  registration count and serial result on this source tree.

## Boundaries

This is test-integrity evidence for one negative containment control. It is not
a codec, pixel, conformance, GoPro, VC-5, GPU, macOS or performance result,
and it does not re-open the positive-harness work merged through #446/#449.
The bound recorded on #488 still holds: a grandchild the host does not schedule
for the entire observation window is not distinguished by the heartbeat. The
Windows-only sharing control is skipped on POSIX with that reason stated, since
delete sharing is a Windows file semantic; the settled sampling and the
byte-counted append are portable. Frozen `upstream/`, the private corpus, native
GPU paths and CI policy are unchanged.
