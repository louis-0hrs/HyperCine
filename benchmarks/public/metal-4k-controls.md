# M2 Pro · research Metal 4K controls

Separate timing contracts for the Metal 4K study: serial encode with the diagnostic coefficient hash disabled, and the overlap pipeline slot. The slot is not a single-frame end-to-end latency.

| Class | Scope | Path | Pattern | Width | Height | Warm n | Mean ms | P50 ms | P95 ms | Min ms | Max ms | FPS | MP/s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| encode-901e6675 | E2E serial, hash-off diagnostic | Metal | flat mid-gray | 3840 | 2160 |  | 8.408 | 8.775 | 9.864 | 6.741 | 9.966 | 118.931 | 986.46 |
| slot-4be44cb882 | Overlap pipeline slot (not E2E) | Metal | flat mid-gray | 3840 | 2160 | 81 | 21.025 | 21.008 | 21.240 | 20.542 | 22.756 | 47.561 | 394.49 |
| encode-d5dc23a6 | E2E serial, hash-off diagnostic | Metal | horizontal gradient | 3840 | 2160 |  | 8.185 | 8.366 | 9.503 | 5.835 | 13.733 | 122.172 | 1013.34 |
| slot-25a111de6e | Overlap pipeline slot (not E2E) | Metal | horizontal gradient | 3840 | 2160 | 81 | 14.378 | 14.510 | 16.279 | 12.651 | 18.220 | 69.552 | 576.89 |
| encode-c81de8d4 | E2E serial, hash-off diagnostic | Metal | deterministic noise | 3840 | 2160 |  | 11.771 | 11.698 | 13.408 | 9.579 | 14.104 | 84.954 | 704.64 |
| slot-7cdbeccccf | Overlap pipeline slot (not E2E) | Metal | deterministic noise | 3840 | 2160 | 81 | 14.189 | 13.809 | 16.007 | 13.285 | 16.406 | 70.479 | 584.58 |
| encode-abb94380 | E2E serial, hash-off diagnostic | Metal | 11-pattern cycle | 3840 | 2160 |  | 9.598 | 9.288 | 12.092 | 7.409 | 12.174 | 104.187 | 864.17 |
| slot-f43f6a30f3 | Overlap pipeline slot (not E2E) | Metal | 11-pattern cycle | 3840 | 2160 | 33 | 16.940 | 15.162 | 21.251 | 10.765 | 21.260 | 59.031 | 489.63 |
