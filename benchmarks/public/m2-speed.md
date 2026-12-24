# M2 Pro · historical 4K throughput

Native 10-bit 4:2:2, four timed trials. Frames per trial include all sub-batches. VT denotes Apple hardware video encode or decode. CLI includes file I/O and verification. Each operation and profile has its own scope.

| Operation | Codec | Profile | Frames | Median fps | Min fps | Max fps |
| --- | --- | --- | --- | --- | --- | --- |
| CPU encode | CFHD | Low | 24 | 27.810 | 27.756 | 28.240 |
| CPU encode | CFHD | Medium | 24 | 24.603 | 24.209 | 25.271 |
| CPU encode | CFHD | FilmScan 1 | 24 | 14.240 | 13.978 | 14.529 |
| CPU encode | CFHD | FilmScan 2 | 24 | 9.315 | 9.082 | 9.539 |
| VT encode | ProRes | Proxy | 96 | 429.600 | 429.502 | 429.716 |
| VT decode | ProRes | Proxy | 96 | 585.812 | 579.064 | 592.110 |
| VT encode | ProRes | LT | 96 | 429.040 | 428.952 | 429.096 |
| VT decode | ProRes | LT | 96 | 528.236 | 515.927 | 538.955 |
| VT encode | ProRes | 422 | 96 | 428.342 | 428.170 | 428.383 |
| VT decode | ProRes | 422 | 96 | 463.825 | 457.840 | 470.445 |
| VT encode | ProRes | HQ | 96 | 342.297 | 342.266 | 342.548 |
| VT decode | ProRes | HQ | 96 | 413.947 | 396.327 | 432.149 |
| CLI roundtrip | CFHD | Low | 24 | 14.994 | 14.870 | 15.098 |
| CLI roundtrip | CFHD | Medium | 24 | 13.163 | 13.130 | 13.255 |
| CLI roundtrip | CFHD | FilmScan 1 | 24 | 6.977 | 6.770 | 7.086 |
| CLI roundtrip | CFHD | FilmScan 2 | 24 | 4.425 | 4.302 | 4.472 |
| CLI roundtrip | ProRes | Proxy | 24 | 37.596 | 35.994 | 39.443 |
| CLI roundtrip | ProRes | LT | 24 | 32.104 | 31.478 | 32.457 |
| CLI roundtrip | ProRes | 422 | 24 | 25.976 | 25.872 | 26.203 |
| CLI roundtrip | ProRes | HQ | 24 | 21.708 | 21.686 | 21.820 |
