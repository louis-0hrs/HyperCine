# Windows · historical CFHD encode

Ryzen 9 7940HS and RTX 4090 Laptop GPU. Phase 3A.2c, FilmScan 3, BGRA8 → YUV 4:2:2. Class prefixes abbreviate the full IDs in CSV. One row per timing contract. The CPU baseline uses the upstream encoder.

| Class | Record | Width | Height | Input | Frames | Trials | Median fps | Min fps | Max fps | Median ms | P95 ms | Mean bytes | Checked frames |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| encode-a7a3ba49 | [record](submissions/windows-ryzen9-7940hs-rtx4090-deviceinput-1080p.json) | 1920 | 1080 | DeviceInput | 1000 | 5 | 792.8249 | 649.7370 | 819.9919 | 2.0681 | 3.8058 | 1757179 | 24 |
| encode-8e5fe74c | [record](submissions/windows-ryzen9-7940hs-rtx4090-hostpageableendtoend-1080p.json) | 1920 | 1080 | HostPageableEndToEnd | 1000 | 5 | 450.6541 | 414.0801 | 461.9272 | 3.3382 | 4.7454 | 1757179 | 24 |
| encode-758c1dab | [record](submissions/windows-ryzen9-7940hs-rtx4090-hostpinnedapi-1080p.json) | 1920 | 1080 | HostPinnedApi | 1000 | 5 | 551.3729 | 491.3102 | 556.7329 | 2.4787 | 3.7508 | 1757179 | 24 |
| encode-d20cffaa | [record](submissions/windows-ryzen9-7940hs-rtx4090-cpu-baseline.json) | 1920 | 1080 | UpstreamCpuEncodeSample | 1000 | 5 | 63.2733 | 60.2563 | 74.3905 | 11.5820 | 33.5299 | 1757179 | 24 |
| encode-860c650f | [record](submissions/windows-ryzen9-7940hs-rtx4090-deviceinput-4k-uhd.json) | 3840 | 2160 | DeviceInput | 300 | 5 | 393.6037 | 341.9516 | 405.2930 | 5.4866 | 12.3221 | 6761383 | 24 |
| encode-cb0ad298 | [record](submissions/windows-ryzen9-7940hs-rtx4090-hostpageableendtoend-4k-uhd.json) | 3840 | 2160 | HostPageableEndToEnd | 300 | 5 | 222.5559 | 200.8906 | 234.7362 | 10.9088 | 17.6975 | 6761383 | 24 |
| encode-ef4a1ee4 | [record](submissions/windows-ryzen9-7940hs-rtx4090-hostpinnedapi-4k-uhd.json) | 3840 | 2160 | HostPinnedApi | 300 | 5 | 290.2720 | 184.7512 | 293.9609 | 9.2058 | 15.6035 | 6761383 | 24 |
| encode-7d1a651e | [record](submissions/windows-ryzen9-7940hs-rtx4090-upstreamcpuencodesample-4k-uhd.json) | 3840 | 2160 | UpstreamCpuEncodeSample | 300 | 5 | 17.5163 | 16.4648 | 19.9359 | 40.8083 | 124.9175 | 6761383 | 24 |
| encode-d48162e0 | [record](submissions/windows-ryzen9-7940hs-rtx4090-deviceinput-8k-uhd.json) | 7680 | 4320 | DeviceInput | 120 | 5 | 93.2232 | 93.0144 | 95.4272 | 17.0455 | 33.6021 | 33988680 | 12 |
| encode-0409e3f0 | [record](submissions/windows-ryzen9-7940hs-rtx4090-hostpageableendtoend-8k-uhd.json) | 7680 | 4320 | HostPageableEndToEnd | 120 | 5 | 36.8206 | 36.1822 | 38.0093 | 38.9715 | 53.8321 | 33988680 | 12 |
| encode-6be1f9aa | [record](submissions/windows-ryzen9-7940hs-rtx4090-hostpinnedapi-8k-uhd.json) | 7680 | 4320 | HostPinnedApi | 120 | 5 | 45.7403 | 43.9154 | 45.9384 | 27.7661 | 45.3929 | 33988680 | 12 |
| encode-c474e3e4 | [record](submissions/windows-ryzen9-7940hs-rtx4090-upstreamcpuencodesample-8k-uhd.json) | 7680 | 4320 | UpstreamCpuEncodeSample | 120 | 5 | 3.6103 | 3.5461 | 3.6633 | 207.0522 | 567.9870 | 33988680 | 12 |
