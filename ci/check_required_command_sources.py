#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Verify the .py/.json source arguments of the mandatory standalone commands exist.

Reads REQUIRED_COMMAND_SPECS from the runner in the same ci/ directory. It reads
no build directory or cache, calls no Git and writes nothing.
"""
import argparse
from pathlib import Path, PurePosixPath
import re
import sys
if __package__:
    from .run_standalone import REQUIRED_COMMAND_SPECS
else:
    from run_standalone import REQUIRED_COMMAND_SPECS

SOURCE_PATTERN = re.compile(r'\{source\}(/[^{}\s]*)')


def normalize_command_source(relative, path_class=PurePosixPath):
    """Collapse .. segments of a relative {source} argument to a POSIX path."""
    path = path_class(*relative.split('/'))
    if path.is_absolute() or path.anchor:
        raise ValueError('Required standalone command source is not relative: ' + relative)
    parts = []
    for part in path.parts:
        if part in ('', '.'):
            continue
        if part == '..':
            if not parts:
                raise ValueError('Required standalone command source escapes source tree: ' + relative)
            parts.pop()
        else:
            parts.append(part)
    return path_class(*parts).as_posix()


def required_command_source_paths(specs=None, path_class=PurePosixPath):
    """Return the sorted unique normalized .py/.json {source} arguments."""
    if specs is None:
        specs = REQUIRED_COMMAND_SPECS
    paths = set()
    for templates, _labels, _timeout in specs.values():
        for template in templates:
            for match in SOURCE_PATTERN.finditer(template):
                relative = match.group(1).lstrip('/')
                if relative.endswith(('.py', '.json')):
                    paths.add(normalize_command_source(relative, path_class))
    return tuple(sorted(paths))


def check_required_command_sources(source, specs=None, path_class=Path,
                                   rel_class=PurePosixPath):
    """Raise ValueError on the first missing or directory source path."""
    root = path_class(source)
    paths = required_command_source_paths(specs, rel_class)
    for relative in paths:
        if not root.joinpath(*relative.split('/')).is_file():
            raise ValueError('Required standalone command source missing: ' + relative)
    return len(paths)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    args = parser.parse_args(argv)
    try:
        count = check_required_command_sources(args.source)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    print('Required standalone command sources: ' + str(count))
    return 0


if __name__ == '__main__':
    sys.exit(main())
