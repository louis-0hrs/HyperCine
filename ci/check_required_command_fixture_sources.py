#!/usr/bin/env python3
# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Verify the five remaining fixture {source} arguments exist with their type.

Reads REQUIRED_COMMAND_SPECS from the runner and imports the S12 helper from
the same ci/ directory. It reads no build directory or cache, calls no Git and
writes nothing.
"""
import argparse
from pathlib import Path, PurePosixPath
import sys
if __package__:
    from .check_required_command_sources import (
        SOURCE_PATTERN, normalize_command_source, required_command_source_paths)
    from .run_standalone import REQUIRED_COMMAND_SPECS
else:
    from check_required_command_sources import (
        SOURCE_PATTERN, normalize_command_source, required_command_source_paths)
    from run_standalone import REQUIRED_COMMAND_SPECS


def is_fixture_directory(tokens, index, prefix):
    """A fixture argument is a directory when its flag names fixtures."""
    previous = tokens[index - 1].split('=')[-1].lstrip('-') if index else ''
    return prefix.endswith('FIXTURES=') or previous.endswith('fixtures')


def required_command_fixture_source_paths(specs=None, path_class=PurePosixPath):
    """Return the sorted non-.py/.json {source} paths with directory flags."""
    if specs is None:
        specs = REQUIRED_COMMAND_SPECS
    py_json = set(required_command_source_paths(specs, path_class))
    kinds = {}
    for templates, _labels, _timeout in specs.values():
        for index, template in enumerate(templates):
            for match in SOURCE_PATTERN.finditer(template):
                relative = match.group(1).lstrip('/')
                normalized = normalize_command_source(relative, path_class)
                if normalized in py_json:
                    continue
                prefix = template[:match.start()]
                kinds[normalized] = is_fixture_directory(templates, index, prefix)
    return tuple((relative, kinds[relative]) for relative in sorted(kinds))


def check_required_command_fixture_sources(source, specs=None, path_class=Path,
                                           rel_class=PurePosixPath):
    """Raise ValueError on the first missing or wrong-type fixture path."""
    root = path_class(source)
    entries = required_command_fixture_source_paths(specs, rel_class)
    for relative, directory in entries:
        target = root.joinpath(*relative.split('/'))
        if directory:
            if not target.is_dir():
                raise ValueError(
                    'Required standalone command fixture source is not a directory: ' + relative)
        elif not target.is_file():
            raise ValueError('Required standalone command fixture source missing: ' + relative)
    return len(entries)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    args = parser.parse_args(argv)
    try:
        count = check_required_command_fixture_sources(args.source)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    print('Required standalone command fixture sources: ' + str(count))
    return 0


if __name__ == '__main__':
    sys.exit(main())
