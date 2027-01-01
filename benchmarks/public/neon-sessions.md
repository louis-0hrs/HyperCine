# M2 Pro · CPU encode sessions

29 December 2026 · Research on one Apple M2 Pro. Each row pairs the scalar and NEON CG709 and wavelet paths. Both use the same NEON block quantizer and host writer. Full and disabled coefficient hashing have separate classes.

Each mode pooled 96 timed BGRA8 encodes across three processes after four warmups per process. FPS uses total encode time. P50 and P95 are measured call latencies in milliseconds. [All 48 rows and full class IDs](neon-sessions.csv) · [Method and limits](../../docs/validation/NEON_SESSIONS_20261229.md)

| Class | Size | Quality | Hash | Scalar FPS | NEON FPS | Scalar P50 | NEON P50 | Scalar P95 | NEON P95 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| session-fbb9fd9 | 1920×1080 | low | full | 64.91 | 135.06 | 14.959 | 7.286 | 17.798 | 9.807 |
| session-1f0b91a | 1920×1080 | low | off | 80.50 | 229.14 | 12.199 | 4.485 | 13.342 | 5.621 |
| session-9660e2c | 1920×1080 | medium | full | 65.51 | 132.28 | 15.150 | 7.614 | 17.775 | 9.745 |
| session-415fc92 | 1920×1080 | medium | off | 81.91 | 226.18 | 12.553 | 4.677 | 13.491 | 5.795 |
| session-7f45d4e | 1920×1080 | high | full | 65.97 | 134.13 | 14.951 | 7.378 | 17.807 | 9.662 |
| session-7f8fb2a | 1920×1080 | high | off | 83.01 | 231.06 | 12.452 | 4.595 | 13.172 | 5.369 |
| session-de89a79 | 1920×1080 | filmscan1 | full | 66.59 | 137.88 | 14.667 | 6.930 | 17.822 | 9.854 |
| session-5d24833 | 1920×1080 | filmscan1 | off | 84.12 | 241.21 | 12.093 | 4.386 | 12.807 | 5.085 |
| session-925d112 | 1920×1080 | filmscan2 | full | 67.07 | 138.82 | 14.488 | 6.924 | 17.915 | 9.571 |
| session-f390f73 | 1920×1080 | filmscan2 | off | 84.59 | 245.08 | 11.981 | 4.229 | 12.666 | 4.893 |
| session-5442ed7 | 1920×1080 | filmscan3 | full | 66.62 | 138.79 | 14.586 | 6.851 | 17.847 | 9.823 |
| session-8a16fc6 | 1920×1080 | filmscan3 | off | 84.13 | 244.22 | 11.940 | 4.238 | 12.779 | 5.055 |
| session-6b1298c | 3840×2160 | low | full | 17.30 | 40.84 | 56.397 | 23.171 | 62.240 | 29.544 |
| session-929eafe | 3840×2160 | low | off | 21.44 | 71.81 | 46.837 | 13.655 | 51.016 | 18.217 |
| session-6654868 | 3840×2160 | medium | full | 17.38 | 40.40 | 56.292 | 23.631 | 62.034 | 29.258 |
| session-dd929b7 | 3840×2160 | medium | off | 21.32 | 70.91 | 47.001 | 14.275 | 50.700 | 18.141 |
| session-a464e9f | 3840×2160 | high | full | 17.40 | 41.83 | 55.231 | 22.303 | 62.413 | 29.414 |
| session-f5005ba | 3840×2160 | high | off | 21.66 | 74.24 | 47.050 | 13.537 | 49.034 | 16.569 |
| session-14de530 | 3840×2160 | filmscan1 | full | 17.63 | 42.14 | 55.261 | 22.225 | 62.380 | 29.098 |
| session-33c6d44 | 3840×2160 | filmscan1 | off | 21.69 | 75.57 | 46.032 | 13.394 | 49.197 | 16.213 |
| session-3a9458f | 3840×2160 | filmscan2 | full | 17.34 | 42.12 | 55.171 | 22.165 | 62.191 | 29.395 |
| session-1c9c345 | 3840×2160 | filmscan2 | off | 21.77 | 75.88 | 46.092 | 13.191 | 48.654 | 15.929 |
| session-d4d0e58 | 3840×2160 | filmscan3 | full | 17.70 | 42.31 | 55.293 | 22.370 | 62.041 | 29.398 |
| session-1ed4c7d | 3840×2160 | filmscan3 | off | 21.80 | 76.29 | 45.893 | 12.940 | 49.432 | 16.000 |
