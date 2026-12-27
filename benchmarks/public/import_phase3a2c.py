# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Materialize the reviewed Phase 3A.2c headline rows as records."""
import argparse
import json
from pathlib import Path

import phase3a2c as source
import validate

HERE = Path(__file__).resolve().parent
SUBMISSIONS = HERE / "submissions"


def records():
    artifact, digest = validate.artifact_snapshot(validate.REPO_ROOT, source.ARTIFACT)
    source.require(digest == source.DIGEST, "unreviewed artifact")
    result = {}
    for resolution in source.SHAPES:
        for mode in source.MODES:
            row = source.derive(artifact, resolution, mode, digest)
            baseline = mode == source.MODES[0] and resolution == "1080p"
            suffix = ("cpu-baseline" if baseline else
                      mode.lower() + "-" + resolution.lower().replace("_", "-"))
            name = "windows-ryzen9-7940hs-rtx4090-" + suffix
            record = dict(record_schema="hypercine-benchmark-record/1", record_id=name,
                          submitted_at="2026-12-14" if baseline else "2026-12-24", **row)
            record["limits"] = [
                "Historical host measurement. No new run or current product qualification.",
                "Synthetic pool identified by source and generator. No source-frame digest.",
                "Equivalence covers the separate validation window only. No cross-class ranking."
            ]
            result[name + ".json"] = json.dumps(record, indent=2, allow_nan=False) + "\n"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--write", action="store_true")
    args = parser.parse_args()
    try:
        validate._inspect(SUBMISSIONS, directory=True)
        for name, body in records().items():
            path = SUBMISSIONS / name
            if path.exists() or path.is_symlink():
                validate._inspect(path)
            if args.write:
                path.write_text(body, encoding="utf-8", newline="\n")
            if path.read_text(encoding="utf-8") != body:
                raise ValueError("stale record " + name)
            if validate.validate(path).errors:
                raise ValueError("invalid record " + name)
    except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError) as error:
        parser.exit(1, "Import refused: %s\n" % error)


if __name__ == "__main__":
    main()
