<!-- Copyright (c) 2026 HyperCine Contributors.
Dual-licensed under the MIT License or Apache License, Version 2.0.
See LICENSE-MIT and LICENSE-APACHE for details. -->

# Reference bundles, SHA256SUMS and the repository boundary

The [bundle verifier](../../tools/verify_reference_bundle.py) checks the
[reference corpus](../../tests/reference_corpus/README.md) for [issue #10](https://github.com/louis-0hrs/HyperCine/issues/10).
It uses the Python standard library and Git for repository checks. It never
executes corpus-supplied code. Run the following from the repository root.

```sh
python3 -B tools/verify_reference_bundle.py --repo-root .
```

This checks both manifests and leaves artifact bytes `PENDING`. With
`--repo-root`, each selected manifest must match the repository's SHA-256
import pin for that filename. A separate `--manifest-dir` works for exact
copies. Changing whitespace or line endings changes the digest. The tool
parses the same repository snapshots it inventories and checks the selected
bytes before verifying an archive or writing output. These checks cover
the files as read, without freezing a changing directory.

Git must track only `README.md`, `manifest.json`, `manifest.schema.json`,
`import_provenance.json` and `phase3a_1080p_120_manifest.json` under
`tests/reference_corpus/`. The budget is 4 MiB per file, 8 MiB total and at
most 1% of the indexed artifact bytes. The verifier checks the import pins
for both manifests and `tests/reference_frame_generator.h`. The schema pin
records the historical import. The schema has since changed. Local sums,
sidecars, frame trees and ZIP or Zstandard packages stay outside Git.

## Verify a restored archive

`manifest.json` declares the Tier A ZIP path, length and SHA-256 in
`artifact_bundle`. Run each operation separately with local paths.

```sh
python3 -B tools/verify_reference_bundle.py --repo-root . --manifest manifest.json --archive bundle.zip
python3 -B tools/verify_reference_bundle.py --repo-root . --manifest manifest.json --sidecar bundle.sha256
python3 -B tools/verify_reference_bundle.py --repo-root . --manifest manifest.json --emit-sums SHA256SUMS
python3 -B tools/verify_reference_bundle.py --repo-root . --manifest manifest.json --sums SHA256SUMS
```

The archive check compares the declared length and digest and reads each ZIP
member within its size bound. It checks paths, file types, byte lengths and
SHA-256 values. Missing or extra members, duplicate or case-colliding names,
traversal, links, encryption and unsupported compression fail verification.
The sidecar and sums checks alone leave artifact bytes `PENDING`. The emitted
GNU checksum file uses sorted paths. Run `sha256sum -c SHA256SUMS` from the
extracted root to check the files there.

## Build a separate local package

```sh
python3 -B tools/verify_reference_bundle.py --repo-root . \
  --manifest phase3a_1080p_120_manifest.json --build-root DIR \
  --archive-out sequence.zip --sidecar-out bundle.sha256 --sums-out SHA256SUMS
```

Use fresh output names outside `DIR`. The tool verifies the exact artifact
inventory, sizes and hashes before packing regular files in sorted order
with fixed timestamps. It refuses to overwrite existing outputs.

The [archive replay](https://github.com/louis-0hrs/HyperCine/pull/708#issuecomment-8223218254)
distinguishes the declared 280-member Tier A ZIP from a locally rebuilt
package with a different digest. The 120-frame sequence has no declared ZIP.
Its transport contains three extra entries. An artifact-only package made
from the 480 indexed files can verify with `artifact_bundle=NOT_DECLARED`.
Neither rebuild changes the historical declaration. Pixel accuracy, codec
interoperability, GPU results and standards conformance require separate evidence.
