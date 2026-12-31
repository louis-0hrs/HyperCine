# M2 Pro · research Metal 4K encode

Apple M2 Pro, 28 December 2026. FilmScan 3, BGRA8 to YUV 4:2:2, synthetic inputs. Serial completed encode with full coefficient hashing; warmup frames excluded. CPU and Metal rows in one class share the same pattern, geometry and timing contract. This is a research artifact from an open PR, not a qualified cross-device ranking.

| Class | Path | Pattern | Width | Height | Frames | Warm n | Mean ms | P50 ms | P95 ms | Min ms | Max ms | FPS | MP/s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| encode-f53a1265 | CPU NEON | flat mid-gray | 3840 | 2160 | 32 | 84 | 29.262 | 29.190 | 29.825 | 28.555 | 31.423 | 34.174 | 283.45 |
| encode-f53a1265 | Metal | flat mid-gray | 3840 | 2160 | 32 | 84 | 25.823 | 26.038 | 26.882 | 23.914 | 27.994 | 38.725 | 321.20 |
| encode-6c2ffbbc | CPU NEON | horizontal gradient | 3840 | 2160 | 32 | 84 | 22.644 | 22.671 | 24.827 | 20.676 | 30.102 | 44.161 | 366.29 |
| encode-6c2ffbbc | Metal | horizontal gradient | 3840 | 2160 | 32 | 84 | 19.331 | 19.091 | 21.490 | 16.475 | 25.994 | 51.730 | 429.07 |
| encode-ec1ab0c0 | CPU NEON | deterministic noise | 3840 | 2160 | 32 | 84 | 22.549 | 22.305 | 24.314 | 20.963 | 35.649 | 44.348 | 367.84 |
| encode-ec1ab0c0 | Metal | deterministic noise | 3840 | 2160 | 32 | 84 | 19.586 | 19.229 | 21.436 | 16.632 | 47.202 | 51.058 | 423.49 |
| encode-bc8ba0df | CPU NEON | 11-pattern cycle | 3840 | 2160 | 16 | 36 | 25.500 | 25.872 | 29.920 | 19.304 | 30.220 | 39.216 | 325.27 |
| encode-bc8ba0df | Metal | 11-pattern cycle | 3840 | 2160 | 16 | 36 | 23.119 | 22.852 | 27.091 | 15.941 | 48.475 | 43.255 | 358.78 |
