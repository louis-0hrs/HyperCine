# Tesla M4 · kernel-only forward wavelet pyramid

Windows x86_64 host and NVIDIA Tesla M4, 25 December 2026. Three-level, three-channel 2-6 forward wavelet pyramid, int16, identity quantization. Kernel-only: no entropy, packet framing, decode or end-to-end encode. Host CPU and device CUDA rows are separate lanes; pinned and pageable input are separate memory contracts.

| Class | Lane | Path | Width | Height | Input | Runs | Total ms | Compute ms | H2D ms | D2H ms | Wait ms | Staging B | Implicit syncs | VRAM B | Bands | Selected |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| kernel-363d06de | device | CUDA pinned | 128 | 24 | pinned | 8 | 0.3513 | 0.0971 | 0.0400 | 0.0733 | 0.0418 | 0 | 0 | 53424 | 30 | cpu_scalar |
| kernel-b5eb3cbe | device | CUDA pageable | 128 | 24 | pageable | 8 | 0.3602 | 0.1142 | 0.0322 | 0.0862 | 0.0391 | 12288 | 3 | 53424 | 30 | cpu_scalar |
| kernel-05b7b349 | host | CPU scalar | 128 | 24 | host | 8 | 0.1166 | 0.1166 |  |  |  |  |  |  |  | cpu_scalar |
| kernel-0f013492 | device | CUDA pinned | 1280 | 720 | pinned | 6 | 1.9934 | 0.6650 | 0.5814 | 0.6171 | 1.7146 | 0 | 0 | 15898032 | 30 | cuda |
| kernel-e832dff5 | device | CUDA pageable | 1280 | 720 | pageable | 6 | 2.1073 | 0.6652 | 0.6759 | 0.6170 | 1.3430 | 3686400 | 3 | 15898032 | 30 | cuda |
| kernel-a631db1e | host | CPU scalar | 1280 | 720 | host | 6 | 18.1760 | 18.1760 |  |  |  |  |  |  |  | cuda |
| kernel-46388325 | device | CUDA pinned | 1920 | 1080 | pinned | 6 | 4.1037 | 1.3803 | 1.2840 | 1.3052 | 3.8414 | 0 | 0 | 35770032 | 30 | cuda |
| kernel-a916ea0c | device | CUDA pageable | 1920 | 1080 | pageable | 6 | 4.2684 | 1.3807 | 1.4719 | 1.3030 | 2.7032 | 8294400 | 3 | 35770032 | 30 | cuda |
| kernel-779652e3 | host | CPU scalar | 1920 | 1080 | host | 6 | 38.5639 | 38.5639 |  |  |  |  |  |  |  | cuda |
| kernel-fa0be6ca | device | CUDA pinned | 3840 | 2160 | pinned | 3 | 15.0417 | 4.8148 | 5.0585 | 5.0435 | 14.7238 | 0 | 0 | 143078832 | 30 | cuda |
| kernel-87fdeaf6 | device | CUDA pageable | 3840 | 2160 | pageable | 3 | 15.3116 | 4.4259 | 5.6975 | 5.0438 | 9.4120 | 33177600 | 3 | 143078832 | 30 | cuda |
| kernel-1cefd865 | host | CPU scalar | 3840 | 2160 | host | 3 | 178.7033 | 178.7033 |  |  |  |  |  |  |  | cuda |
