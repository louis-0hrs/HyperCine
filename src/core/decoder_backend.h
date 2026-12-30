// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once
#include "hypercine/decoder.h"
#include "hypercine/decode_entropy_cuda.h"
namespace HyperCine {
// Private production validation; legacy research entry points retain their ABI.
bool ParseCineFormSampleValidated(const uint8_t*, size_t, int,
                                  std::vector<GpuEntropyBandDescriptor>&, std::string*, DecodeError* = nullptr);
bool ParseCineFormCpuHostSample(const uint8_t*, size_t,
                                std::vector<GpuEntropyBandDescriptor>&, DecodeError*);
bool GenerateSingleBandCheckpointsValidated(const uint8_t*, size_t,
    const GpuEntropyBandDescriptor&, int, const GpuFsmEntry*, size_t,
    GpuEntropyMode, int, std::vector<GpuEntropySegmentDescriptor>&, std::string*);
DecodeStrategy ClassifyDecodeFrame(const std::vector<GpuEntropyBandDescriptor>&, DecodeFrameInfo&);
#if defined(HYPERCINE_CUDA_AVAILABLE) || defined(__CUDACC__)
cudaError_t LaunchRestoreDecodePeaks(const uint8_t*, size_t, const GpuEntropyBandDescriptor*,
                                   int, cudaStream_t, uint32_t* frame_error = nullptr);
#endif
} // namespace HyperCine
