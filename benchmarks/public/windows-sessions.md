# Windows 11 x64 · Ryzen 9 5950X & RTX 4060 Ti research

2 January 2027 · Research extract from paired ABBA runs across Draft PRs #917 (CPU AVX2 prescale-2), #920 (CUDA workspace reuse), #921 (CPU reduced decode), #923 (OpenCL staging fix), scratch #919+#920 (C2+C3 combined vs origin/main hybrid), and a separately scoped SDK-backed Phase 3A CUDA latency reference (pipelined steady-state FPS: 330.14 @ 1080p, 66.43 @ 4K). Comparison classes exclude hardware names, PR numbers, and measured values. Reduced-resolution decode skips omitted detail entropy (unverified). [All 30 rows and full class IDs](windows-sessions.csv)

| Class | Study | Scope | PR | Size | Mode | Hash | Base ms | Opt ms | Δ med ms | % Δ | Wins |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| win-session-bf8 | X3_cpu_prescale2 | sdk_free_standalone | 917 | 1920×1080 | cpu_scalar | full | 54.733 | 54.406 | -0.253 | -0.60 | 3/5 |
| win-session-2a8 | X3_cpu_prescale2 | sdk_free_standalone | 917 | 1920×1080 | cpu_scalar | diagnostic_off | 51.863 | 51.508 | -0.266 | -0.69 | 3/5 |
| win-session-02c | X3_cpu_prescale2 | sdk_free_standalone | 917 | 1920×1080 | cpu_avx2 | full | 38.931 | 37.536 | -1.482 | -3.58 | 5/5 |
| win-session-cbc | X3_cpu_prescale2 | sdk_free_standalone | 917 | 1920×1080 | cpu_avx2 | diagnostic_off | 35.988 | 34.744 | -1.367 | -3.46 | 5/5 |
| win-session-08b | C3_cuda_workspace | sdk_free_standalone | 920 | 1920×1080 | cuda_bgra8 | full | 58.739 | 49.283 | -9.213 | -15.81 | 5/5 |
| win-session-ce0 | C3_cuda_workspace | sdk_free_standalone | 920 | 1920×1080 | cuda_bgra8 | diagnostic_off | 56.923 | 47.749 | -9.386 | -16.19 | 5/5 |
| win-session-62a | C3_cuda_workspace | sdk_free_standalone | 920 | 1920×1080 | cuda_native_planes | full | 34.168 | 22.965 | -11.111 | -32.71 | 5/5 |
| win-session-cfb | C3_cuda_workspace | sdk_free_standalone | 920 | 1920×1080 | cuda_native_planes | diagnostic_off | 32.880 | 21.949 | -11.028 | -33.06 | 5/5 |
| win-session-0ed | C3_cuda_workspace | sdk_free_standalone | 920 | 3840×2160 | cuda_bgra8 | full | 191.924 | 180.940 | -11.538 | -5.52 | 5/5 |
| win-session-61b | C3_cuda_workspace | sdk_free_standalone | 920 | 3840×2160 | cuda_native_planes | full | 96.151 | 78.976 | -17.029 | -17.64 | 5/5 |
| win-session-8ac | C3_cuda_workspace | sdk_free_standalone | 920 | 3840×2160 | cuda_native_planes | diagnostic_off | 92.381 | 74.559 | -17.831 | -19.00 | 5/5 |
| win-session-751 | C6_cuda_c2c3_vs_hybrid | scratch_experiment | 919+920 | 1920×1080 | cuda_c2c3_bgra8 | full | 58.224 | 40.403 | -17.829 | -30.61 | 5/5 |
| win-session-f90 | C6_cuda_c2c3_vs_hybrid | scratch_experiment | 919+920 | 1920×1080 | cuda_c2c3_native_planes | full | 34.015 | 14.570 | -19.557 | -57.17 | 5/5 |
| win-session-92c | C6_cuda_c2c3_vs_hybrid | scratch_experiment | 919+920 | 3840×2160 | cuda_c2c3_bgra8 | full | 193.332 | 147.550 | -45.248 | -23.68 | 5/5 |
| win-session-072 | C6_cuda_c2c3_vs_hybrid | scratch_experiment | 919+920 | 3840×2160 | cuda_c2c3_native_planes | full | 97.913 | 46.161 | -51.678 | -52.86 | 5/5 |
| win-session-f27 | O3_opencl_staging | sdk_free_standalone | 923 | 1920×1080 | opencl_bgra8 | full | 55.745 | 38.267 | -15.152 | -31.35 | 5/5 |
| win-session-f48 | O3_opencl_staging | sdk_free_standalone | 923 | 1920×1080 | opencl_bgra8 | diagnostic_off | 52.171 | 37.153 | -14.027 | -28.79 | 5/5 |
| win-session-6d7 | O3_opencl_staging | sdk_free_standalone | 923 | 1920×1080 | opencl_bgra8_padded | diagnostic_off | 54.770 | 38.499 | -13.547 | -29.71 | 5/5 |
| win-session-6c2 | O3_opencl_staging | sdk_free_standalone | 923 | 1920×1080 | opencl_native_planes | full | 49.460 | 36.219 | -10.695 | -26.77 | 5/5 |
| win-session-5d1 | O3_opencl_staging | sdk_free_standalone | 923 | 1920×1080 | opencl_native_planes | diagnostic_off | 47.062 | 34.194 | -8.704 | -27.34 | 5/5 |
| win-session-7e0 | O3_opencl_staging | sdk_free_standalone | 923 | 3840×2160 | opencl_bgra8 | full | 180.984 | 106.418 | -66.153 | -41.20 | 5/5 |
| win-session-7b1 | O3_opencl_staging | sdk_free_standalone | 923 | 3840×2160 | opencl_bgra8 | diagnostic_off | 178.036 | 109.680 | -68.356 | -38.39 | 5/5 |
| win-session-712 | O3_opencl_staging | sdk_free_standalone | 923 | 3840×2160 | opencl_native_planes | full | 152.965 | 106.300 | -43.450 | -30.51 | 5/5 |
| win-session-de6 | O3_opencl_staging | sdk_free_standalone | 923 | 3840×2160 | opencl_native_planes | diagnostic_off | 145.326 | 95.270 | -43.884 | -34.44 | 5/5 |
| win-session-422 | D3_cpu_reduced_decode | sdk_free_standalone | 921 | 1920×1080 | cpu_host_scalar | not_applicable | 43.856 | 26.714 | -17.142 | -39.10 | 24/24 |
| win-session-c48 | D3_cpu_reduced_decode | sdk_free_standalone | 921 | 960×540 | cpu_host_scalar | not_applicable | 13.479 | 10.117 | -3.362 | -24.90 | 23/24 |
| win-session-8c8 | D3_cpu_reduced_decode | sdk_free_standalone | 921 | 480×270 | cpu_host_scalar | not_applicable | 3.185 | 2.381 | -0.804 | -25.20 | 24/24 |
| win-session-2f7 | D3_cpu_reduced_decode | sdk_free_standalone | 921 | 240×135 | cpu_host_scalar | not_applicable | 0.246 | 0.249 | 0.003 | 1.50 | 9/24 |
| win-session-613 | C6_sdk_phase3a_ref | sdk_backed_separate | none | 1920×1080 | sdk_cuda_phase3a | not_applicable | 5.182 | 5.182 | 0.000 | 0.00 | 0/5 |
| win-session-4b4 | C6_sdk_phase3a_ref | sdk_backed_separate | none | 3840×2160 | sdk_cuda_phase3a | not_applicable | 24.299 | 24.299 | 0.000 | 0.00 | 0/5 |
