#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Check the Linux job's actual LeakSanitizer runtime with a tiny local fixture.

This compiles trusted synthetic source, then compares a freed allocation with
an intentionally leaked allocation in the same binary. It does not qualify
codec code or provide a sandbox for arbitrary compilers/programs. Raw compiler
and sanitizer diagnostics are bounded in memory and never printed.
"""

import argparse
import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import tempfile
import time

ASAN_OPTIONS = 'detect_leaks=1:halt_on_error=1'
MAX_CAPTURE_BYTES = 64 * 1024
COMPILE_TIMEOUT = 60
RUN_TIMEOUT = 15
SOURCE = r'''
#include <cstdlib>

__attribute__((noinline)) void allocation_control(bool leak) {
    void *memory = std::malloc(37);
    if (memory == nullptr) std::exit(3);
    static_cast<volatile unsigned char *>(memory)[0] = 1;
    if (!leak) std::free(memory);
}

int main(int argc, char **) {
    allocation_control(argc == 2);
    return 0;
}
'''


class RuntimeCheckError(ValueError):
    """Fixed refusal code; it never includes argv, paths or child diagnostics."""


def run_bounded(argv, environment, timeout):
    """Capture at most 64 KiB from one trusted tool within a fixed deadline."""
    try:
        process = subprocess.Popen(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, env=environment)
    except OSError:
        raise RuntimeCheckError('tool-unavailable') from None
    output = bytearray()
    deadline = time.monotonic() + timeout
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeCheckError('tool-timeout')
                events = selector.select(remaining)
                if not events:
                    raise RuntimeCheckError('tool-timeout')
                for key, _ in events:
                    # The extra byte detects growth beyond the admitted bound;
                    # no unbounded read or retained diagnostic is possible.
                    chunk = os.read(key.fd, min(4096, MAX_CAPTURE_BYTES + 1 - len(output)))
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    output.extend(chunk)
                    if len(output) > MAX_CAPTURE_BYTES:
                        raise RuntimeCheckError('tool-output-limit')
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeCheckError('tool-timeout')
            return process.wait(timeout=remaining), bytes(output)
    except subprocess.TimeoutExpired:
        raise RuntimeCheckError('tool-timeout') from None
    except OSError:
        raise RuntimeCheckError('tool-capture-failed') from None
    finally:
        try:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            raise RuntimeCheckError('tool-cleanup-failed') from None
        finally:
            process.stdout.close()


def verify(compiler='c++', *, environment=None, runner=None):
    """Return the measured runtime verdict; missing evidence is a refusal."""
    if not sys.platform.startswith('linux'):
        raise RuntimeCheckError('linux-runtime-required')
    environment = dict(os.environ if environment is None else environment)
    if environment.get('ASAN_OPTIONS') != ASAN_OPTIONS:
        # Do not silently repair the environment: the following CTest invocation
        # must receive the same options this runtime control actually measured.
        raise RuntimeCheckError('asan-options-differ')
    runner = run_bounded if runner is None else runner
    with tempfile.TemporaryDirectory(prefix='hypercine-leak-runtime-') as directory:
        source = Path(directory) / 'probe.cpp'
        executable = Path(directory) / 'probe'
        source.write_text(SOURCE, encoding='utf-8')
        code, _ = runner(
            [compiler, '-std=c++17', '-O0', '-g0', '-fsanitize=address',
             '-fno-omit-frame-pointer', '-fno-lto', str(source), '-o', str(executable)],
            environment, COMPILE_TIMEOUT)
        if code != 0:
            raise RuntimeCheckError('asan-compile-failed')
        clean_code, clean_output = runner([str(executable)], environment, RUN_TIMEOUT)
        if clean_code != 0 or clean_output:
            raise RuntimeCheckError('clean-control-failed')
        leak_code, leak_output = runner([str(executable), 'leak'], environment, RUN_TIMEOUT)
        if (leak_code <= 0
                or b'LeakSanitizer: detected memory leaks' not in leak_output
                or b'37 byte(s) leaked in 1 allocation(s)' not in leak_output):
            raise RuntimeCheckError('leak-control-failed')
    return {'status': 'PASS', 'asan_options': ASAN_OPTIONS,
            'clean_exit_code': clean_code, 'leak_exit_code': leak_code,
            'leak_bytes': 37, 'leak_diagnostic_observed': True}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compiler', default=os.environ.get('CXX', 'c++'))
    args = parser.parse_args(argv)
    try:
        result = verify(args.compiler)
    except RuntimeCheckError as error:
        print(f'LeakSanitizer runtime control: FAIL ({error})', file=sys.stderr)
        return 1
    except OSError:
        print('LeakSanitizer runtime control: FAIL (fixture-unavailable)', file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
