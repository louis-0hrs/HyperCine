// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include "../src/opencl/filmscan3_opencl.h"
#include "test_vectors.h"
#include <algorithm>
#include <array>
#include <cstdio>
#include <iterator>
#include <memory>
#include <set>
#include <stdexcept>
#include <string>

namespace opencl_test {
using namespace hypercine::standalone;
using hypercine::EncodingQuality;
using hypercine::opencl::DevicePolicy;
using hypercine::opencl::FilmScanFrontend;

inline void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

inline bool same(const FilmScan3State& a, const FilmScan3State& b) {
    return a.frame_index == b.frame_index && a.fs_rate_limiter == b.fs_rate_limiter &&
           a.fs_overbitrate == b.fs_overbitrate && a.previous_sample_bytes == b.previous_sample_bytes;
}

inline void exact(const Plane& a, const Plane& b, int channel, int level, int band) {
    check(a.width == b.width && a.height == b.height && a.stride == b.stride &&
          !a.pixels.empty() && a.pixels.size() == b.pixels.size(), "OpenCL plane layout differs");
    const auto at = std::mismatch(a.pixels.begin(), a.pixels.end(), b.pixels.begin());
    if (at.first == a.pixels.end()) return;
    const auto i = at.first - a.pixels.begin();
    throw std::runtime_error("OpenCL plane=" + std::to_string(channel) +
        " level=" + std::to_string(level) + " band=" + std::to_string(band) +
        " x=" + std::to_string(i % a.stride) + " y=" + std::to_string(i / a.stride) +
        " scalar=" + std::to_string(*at.first) + " device=" + std::to_string(*at.second));
}

inline void pyramid(const detail::FrontendFrame& cpu, const detail::FrontendFrame& gpu) {
    for (int c = 0; c < 3; ++c) {
        exact(cpu.color[c], gpu.color[c], c, 0, 0);
        for (int l = 0; l < 3; ++l)
            for (int b = 0; b < 4; ++b)
                exact(cpu.levels[c][l].bands[b], gpu.levels[c][l].bands[b], c, l + 1, b);
    }
}

inline void dispatches(const FilmScanFrontend& gpu, std::uint64_t before, unsigned expected) {
    const auto stats = gpu.stages().resources();
    check(stats.dispatches == before + expected && !stats.buffers_live && !stats.bytes_live,
          "unexpected OpenCL dispatch count or live buffers");
}

inline void signed_prescale(FilmScanFrontend& gpu) {
    // At L2 lowpass rounds each pair once, highpass rounds individual taps.
    // Include negative nonmultiples of four and sums outside signed 16-bit range.
    constexpr int16_t values[] = {-32768, -32767, -9, -6, -3, -1, 0, 1, 2, 3, 5, 11, 32766, 32767};
    for (int width : {6, 18, 130}) {
        Plane input(width, 10);
        std::fill(input.pixels.begin(), input.pixels.end(), -12345);
        for (int y = 0; y < input.height; ++y)
            for (int x = 0; x < width; ++x)
                input.pixels[y * input.stride + x] = values[(x + y * 3) % std::size(values)];
        const auto saved = input.pixels;
        const auto expected = ForwardLevel(input, 2, WaveletIsa::Scalar);
        const auto before = gpu.stages().dispatch_count();
        const auto actual = gpu.Forward(input, 2);
        dispatches(gpu, before, 3);
        check(input.pixels == saved, "OpenCL modified signed input or padding");
        for (int b = 0; b < 4; ++b) exact(expected.bands[b], actual.bands[b], 0, 2, b);
    }
}

template<class Error, class F>
void refuse(F call) {
    try { call(); }
    catch (const Error&) { return; }
    throw std::runtime_error("OpenCL pyramid unexpectedly accepted a negative control");
}

#if defined(__APPLE__)
inline void apple_staging(DevicePolicy policy) {
    constexpr int w = 128, h = 24;
    constexpr std::size_t plane_bytes = w * h * 2;
    const FilmScan3Geometry geometry{w, h};
    FilmScanFrontend gpu(geometry, policy);
    const auto cpu = detail::CpuFrontend(geometry, WaveletIsa::Scalar, detail::Cg709Isa::Scalar);
    HyperCineTest::DeterministicPRNG rng(0x1337beef);
    for (bool padded : {false, true}) {
        // The last BGRA row ends at its last active byte.
        const std::size_t pitch = w * 4 + (padded ? 16 : 0);
        AlignedVector<uint8_t> bgra(pitch * (h - 1) + w * 4, 0xa5);
        for (int y = 0; y < h; ++y)
            for (int x = 0; x < w * 4; ++x) bgra[y * pitch + x] = rng.NextByte();
        const auto saved = bgra;
        const auto before = gpu.stages().resources();
        const auto color = gpu.Convert(bgra.data(), bgra.size(), w, h, pitch);
        const auto expected = cpu->Convert(bgra.data(), bgra.size(), w, h, pitch);
        dispatches(gpu, before.dispatches, 1);
        for (int c = 0; c < 3; ++c) exact(expected[c], color[c], c, 0, 0);
        const auto after = gpu.stages().resources();
        check(saved == bgra && after.direct_uploads - before.direct_uploads == (padded ? 0u : 1u) &&
              after.direct_upload_bytes - before.direct_upload_bytes == (padded ? 0 : 2 * plane_bytes) &&
              after.private_reads - before.private_reads == 3 &&
              after.private_read_bytes - before.private_read_bytes == 2 * plane_bytes,
              "Apple BGRA host staging");
    }

    // Width 24 has a tight input but padded horizontal and vertical outputs.
    // Width 130 requires padding throughout. Padding may never become active.
    for (int width : {w, 24, 130}) for (bool padded : {false, true}) {
        Plane input(width, h);
        if (padded) input.stride += 8;
        input.pixels.assign(std::size_t(input.stride) * h, -12345);
        for (int y = 0; y < h; ++y)
            for (int x = 0; x < width; ++x)
                input.pixels[y * input.stride + x] = static_cast<int16_t>(int(rng.Next() % 4096) - 2048);
        const auto saved = input.pixels;
        const auto before = gpu.stages().resources();
        const auto actual = gpu.Forward(input, 2);
        const auto expected = ForwardLevel(input, 2, WaveletIsa::Scalar);
        dispatches(gpu, before.dispatches, 3);
        for (int b = 0; b < 4; ++b) exact(expected.bands[b], actual.bands[b], 0, 2, b);
        const auto after = gpu.stages().resources();
        const unsigned horizontal = !padded && width != 130 ? 1 : 0;
        const unsigned vertical = width == w ? 2 : 0;
        check(saved == input.pixels && after.direct_uploads - before.direct_uploads == horizontal + vertical &&
              after.direct_upload_bytes - before.direct_upload_bytes ==
                  std::size_t(width) * h * (2 * horizontal + vertical) &&
              after.private_reads - before.private_reads == (width == w ? 6u : 0u) &&
              after.private_read_bytes - before.private_read_bytes == (width == w ? 2 * plane_bytes : 0),
              "Apple wavelet host staging");
    }

    // Reject publication even after the last mapped bytes reached a private plane.
    for (bool native : {false, true}) {
        auto pending = std::make_shared<FilmScanFrontend>(geometry, policy);
        FilmScan3Encoder encoder(geometry);
        detail::FrontendAccess::Use(encoder, pending);
        AlignedVector<uint8_t> bgra(2 * plane_bytes, 0x7f);
        const auto planes = cpu->Convert(bgra.data(), bgra.size(), w, h, w * 4);
        const auto packet = encoder.Encode(planes);
        check(!packet.sample.empty(), "Apple rollback precondition");
        const auto state = encoder.state();
        const auto before = pending->stages().resources();
        pending->fail_next_final_unmap_for_testing();
        for (int attempt = 0; attempt < 2; ++attempt) {
            refuse<std::runtime_error>([&] {
                if (native) encoder.Encode(planes);
                else encoder.Encode(bgra.data(), bgra.size(), w * 4);
            });
            dispatches(*pending, before.dispatches, 1);
            const auto after = pending->stages().resources();
            check(same(state, encoder.state()) && pending->stages().poisoned() &&
                  pending->stages().injected_failure_count() == 1 &&
                  after.reads - before.reads == (native ? 1u : 2u) &&
                  after.private_reads - before.private_reads == after.reads - before.reads,
                  "Apple failed private unmap published state or allowed retry");
        }
    }
}
#endif

inline void rollback(FilmScanFrontend& gpu, FilmScan3Encoder& encoder, const Planes& planes,
                     const AlignedVector<uint8_t>& bgra, std::size_t pitch) {
    const auto saved = encoder.state();
    const auto before = gpu.stages().resources();
    auto invalid = planes;
    invalid[1].pixels[0] = 1025;
    refuse<std::invalid_argument>([&] { gpu.TransformPlanes(invalid); });
    refuse<std::invalid_argument>([&] { encoder.Encode(invalid); });
    invalid[1].pixels[0] = 0;
    invalid[2].pixels.pop_back();
    refuse<std::invalid_argument>([&] { gpu.TransformPlanes(invalid); });
    refuse<std::invalid_argument>([&] { gpu.Forward(planes[0], 1); });
    const auto g = gpu.Geometry();
    const auto active = pitch * (g.height - 1) + g.width * 4;
    refuse<std::invalid_argument>([&] { encoder.Encode(bgra.data(), active - 1, pitch); });
    // A valid but differently sized image must fail the bound geometry check.
    const AlignedVector<uint8_t> taller(pitch * (g.height + 8), 0);
    refuse<std::invalid_argument>([&] {
        gpu.Convert(taller.data(), taller.size(), g.width, g.height + 8, pitch);
    });
    dispatches(gpu, before.dispatches, 0);
    check(same(saved, encoder.state()), "invalid OpenCL input changed state");

    // The first horizontal kernel completes one read before the injected
    // refusal. A second attempt must stop before any further dispatch.
    gpu.fail_next_final_read_for_testing();
    for (int attempt = 0; attempt < 2; ++attempt) {
        refuse<std::runtime_error>([&] { encoder.Encode(planes); });
        check(gpu.stages().poisoned() && gpu.stages().injected_failure_count() == 1 &&
              gpu.stages().successful_read_count() == before.reads + 1 &&
              same(saved, encoder.state()), "OpenCL failed read changed state or allowed reuse");
        dispatches(gpu, before.dispatches, 1);
    }
}

inline void packet(const FilmScan3Frame& cpu, const FilmScan3Frame& gpu, unsigned index,
                   std::size_t previous) {
    check(!cpu.sample.empty() && cpu.sample == gpu.sample, "OpenCL packet differs");
    check(cpu.tables.quant == gpu.tables.quant && cpu.tables.scale == gpu.tables.scale,
          "OpenCL profile tables differ");
    check(FilmScan3FullCoefficientHashesEqual(cpu, gpu), "OpenCL coefficient hashes differ");
    check(same(cpu.state, gpu.state) && gpu.state.frame_index == index &&
          gpu.state.previous_sample_bytes == previous, "OpenCL state chain differs");
}

inline void exercise(FilmScan3Geometry geometry, DevicePolicy policy, bool required) {
    const int w = geometry.width, h = geometry.height;
    const auto cpu = detail::CpuFrontend(geometry, WaveletIsa::Scalar, detail::Cg709Isa::Scalar);
    const auto gpu = std::make_shared<FilmScanFrontend>(geometry, policy);
    check(!required || gpu->stages().info().is_gpu, "OpenCL pyramid requires a GPU");
    if (w == 128) signed_prescale(*gpu);

    const std::size_t pitch = std::size_t(w) * 4 + 32;
    AlignedVector<uint8_t> bgra(pitch * (h - 1) + w * 4, 0xa5);
    HyperCineTest::DeterministicPRNG rng(0x1337beef);
    for (int y = 0; y < h; ++y)
        for (int x = 0; x < w * 4; ++x) bgra[y * pitch + x] = rng.NextByte();

    Planes planes{Plane(w, h), Plane(w / 2, h), Plane(w / 2, h)};
    for (int c = 0; c < 3; ++c) {
        auto& p = planes[c];
        const int padded = p.stride + 8 * (c + 1);
        if (PlaneStorageFits(padded, h)) p.stride = padded;
        p.pixels.assign(std::size_t(p.stride) * h, -12345);
        for (int y = 0; y < h; ++y)
            for (int x = 0; x < p.width; ++x)
                p.pixels[y * p.stride + x] = static_cast<int16_t>(rng.Next() % 1025);
        p.pixels[0] = 0;
        p.pixels[(h - 1) * p.stride + p.width - 1] = 1024;
    }

    auto before = gpu->stages().dispatch_count();
    pyramid(cpu->Transform(bgra.data(), bgra.size(), w, h, pitch, true),
            gpu->Transform(bgra.data(), bgra.size(), w, h, pitch, true));
    dispatches(*gpu, before, 28);
    before = gpu->stages().dispatch_count();
    pyramid(cpu->TransformPlanes(planes, true), gpu->TransformPlanes(planes, true));
    dispatches(*gpu, before, 27);

    std::set<std::array<unsigned, 36>> quantizers;
    for (auto quality : {EncodingQuality::Low, EncodingQuality::Medium, EncodingQuality::High,
                         EncodingQuality::FilmScan1, EncodingQuality::FilmScan2, EncodingQuality::FilmScan3}) {
        FilmScan3Encoder scalar(geometry), opencl(geometry);
        detail::FrontendAccess::Use(scalar, cpu, hypercine::detail::CpuIsa::Scalar);
        detail::FrontendAccess::Use(opencl, gpu);
        scalar.SetSessionQuality(quality);
        opencl.SetSessionQuality(quality);
        std::size_t previous = 0;
        bool overrate = false, limiter_changed = false;
        int initial_limiter = 0;
        for (unsigned i = 0; i < 4; ++i) {
            const bool native = i % 2 != 0;
            // Change active samples on the second visit to each input domain.
            bgra[0] = static_cast<uint8_t>(17 + i * 57);
            planes[1].pixels[1] = static_cast<int16_t>(i * 251);
            auto encode = [&](FilmScan3Encoder& e) {
                return native ? e.Encode(planes) : e.Encode(bgra.data(), bgra.size(), pitch);
            };
            const auto reference = encode(scalar);
            before = gpu->stages().dispatch_count();
            const auto actual = encode(opencl);
            dispatches(*gpu, before, native ? 27 : 28);
            packet(reference, actual, i, previous);
            if (i == 0) {
                quantizers.insert(actual.tables.quant);
                initial_limiter = actual.state.fs_rate_limiter;
            }
            limiter_changed |= actual.state.fs_rate_limiter != initial_limiter;
            overrate |= actual.state.fs_overbitrate != 0;
            previous = actual.sample.size();
            check(same(scalar.state(), opencl.state()) && opencl.state().frame_index == i + 1 &&
                  opencl.state().previous_sample_bytes == previous, "OpenCL state commit differs");
        }
        if (w == 1920 && h == 1080 && quality <= EncodingQuality::High)
            check(overrate, "OpenCL sequence missed HD rate feedback");
        if (quality >= EncodingQuality::FilmScan2)
            check(limiter_changed, "OpenCL sequence missed FilmScan limiter change");
        if (w > 1920 || h > 1080) check(!overrate, "OpenCL overbitrate above HD");
        if (w == 128 && quality == EncodingQuality::FilmScan3)
            rollback(*gpu, opencl, planes, bgra, pitch);
    }
    check(quantizers.size() == 6, "OpenCL profile test did not distinguish six initial tables");
    const auto stats = gpu->stages().resources();
    std::printf("OpenCL pyramid %dx%d profiles=6 packets=24 audited_bands=72 dispatches=%llu "
                "reads=%llu buffers_created=%u peak_bytes=%zu live=%u\n", w, h,
                static_cast<unsigned long long>(stats.dispatches),
                static_cast<unsigned long long>(stats.reads), stats.buffers_created,
                stats.peak_bytes, stats.buffers_live);
}

inline void run(DevicePolicy policy, bool required, bool uhd) {
#if defined(__APPLE__)
    apple_staging(policy);
#endif
    refuse<std::invalid_argument>([&] { FilmScanFrontend bad({4224, 24}, policy); });
    refuse<std::length_error>([&] { FilmScanFrontend bad({7680, 4320}, policy); });
    for (const FilmScan3Geometry g : {FilmScan3Geometry{128, 24}, {256, 256}, {1920, 1080}})
        exercise(g, policy, required);
    if (uhd) exercise({3840, 2160}, policy, required);
}
} // namespace opencl_test
