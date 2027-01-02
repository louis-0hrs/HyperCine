// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// #420: exercise the optional Vulkan stages through the shared CFHD writer.
// This test adapter makes no change to backend selection or session admission.
#include "../src/core/filmscan3_backend.h"
#include "../src/vulkan/vulkan_wavelet.h"
#include "hypercine/vulkan_frontend.h"
#include "reference_frame_generator.h"

#include "vulkan_test_device.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace {
using namespace hypercine::standalone;
using hypercine::EncodingQuality;
using hypercine::vulkan::ForwardLevel26;
using hypercine::vulkan::VulkanFrontend;

void Require(bool ok, const std::string& message) {
    if (!ok) throw std::runtime_error(message);
}

template<class F> void Reject(VulkanFrontend& vk, F operation, const char* label) {
    const auto before = vk.completed_dispatches();
    try {
        operation();
    } catch (const std::invalid_argument&) {
        Require(vk.completed_dispatches() == before, std::string(label) + " reached Vulkan");
        return;
    }
    throw std::runtime_error(std::string(label) + " was accepted");
}

void ComparePlane(const Plane& expected, const Plane& actual, const std::string& label) {
    Require(actual.width == expected.width && actual.height == expected.height, label + " shape");
    Require(actual.stride >= actual.width &&
            actual.pixels.size() >= static_cast<std::size_t>(actual.stride) * actual.height,
            label + " storage");
    for (int y = 0; y < expected.height; ++y) {
        for (int x = 0; x < expected.width; ++x) {
            const auto a = expected.pixels[y * expected.stride + x];
            const auto b = actual.pixels[y * actual.stride + x];
            if (a != b)
                throw std::runtime_error(label + " x=" + std::to_string(x) + " y=" + std::to_string(y)
                                         + " expected=" + std::to_string(a) + " actual=" + std::to_string(b));
        }
    }
}

void CompareLevel(const WaveletLevel& expected, const WaveletLevel& actual, const std::string& label) {
    for (int i = 0; i < 4; ++i)
        ComparePlane(expected.bands[i], actual.bands[i], label + " band=" + std::to_string(i));
}

void CheckPrescale(VulkanFrontend& vk) {
    // Includes quarter(a+b) != quarter(a)+quarter(b), negative residues,
    // saturating sums and the last six taps on a non-workgroup-aligned row.
    constexpr int16_t taps[] = {1, 1, -7, -4, -3, -2, -1, 0, 3, 5, 32767, 32767, -32768, -32768};
    Plane plane(14, 10);
    std::fill(plane.pixels.begin(), plane.pixels.end(), -12345);
    for (int y = 0; y < plane.height; ++y)
        for (int x = 0; x < plane.width; ++x)
            plane.pixels[y * plane.stride + x] = taps[(x + y) % plane.width];
    const auto saved = plane.pixels;
    for (int prescale : {0, 2}) {
        const auto expected = ForwardLevel(plane, prescale, WaveletIsa::Scalar);
        const auto before = vk.completed_dispatches();
        const auto actual = ForwardLevel26(vk, plane, prescale);
        Require(vk.completed_dispatches() == before + 3, "missing signed wavelet dispatch");
        CompareLevel(expected, actual, "signed prescale=" + std::to_string(prescale));
        Require(plane.pixels == saved, "modified signed input or padding");
    }
    Reject(vk, [&] { ForwardLevel26(vk, plane, 1); }, "unsupported prescale");
    plane.pixels.pop_back();
    Reject(vk, [&] { ForwardLevel26(vk, plane, 2); }, "short plane");
}

class StageAdapter final : public detail::Frontend {
public:
    StageAdapter(VulkanFrontend& vk, FilmScan3Geometry geometry) : vk_(vk), geometry_(geometry) {}
    FilmScan3Geometry Geometry() const noexcept override { return geometry_; }
    std::string DeviceName() const override { return vk_.info().device_name; }

    Planes Convert(const uint8_t* src, std::size_t bytes, int w, int h, std::size_t stride) override {
        detail::ValidateFilmScan3Input(src, bytes, w, h, stride);
        Planes out{Plane(w, h), Plane(w / 2, h), Plane(w / 2, h)};
        vk_.ConvertBgra(src, bytes, w, h, stride, out[0].pixels.data(), out[0].stride,
                        out[1].pixels.data(), out[2].pixels.data(), out[1].stride);
        return out;
    }
    WaveletLevel Forward(const Plane& plane, int prescale) override {
        Require(prescale == (levels_ % 3 == 1 ? 2 : 0), "unexpected L1/L2/L3 prescale");
        auto result = ForwardLevel26(vk_, plane, prescale);
        ++levels_;
        return result;
    }
    detail::FrontendFrame TransformPlanes(const Planes& planes, bool audit) override {
        ValidateFilmScan3Planes(planes, geometry_);
        return detail::WaveletPyramid(*this, planes, audit);
    }
private:
    VulkanFrontend& vk_;
    FilmScan3Geometry geometry_;
    unsigned levels_ = 0;
};

void ComparePyramid(const detail::FrontendFrame& cpu, const detail::FrontendFrame& gpu,
                    const std::string& label) {
    for (int c = 0; c < 3; ++c) {
        const auto channel = label + " channel=" + std::to_string(c);
        ComparePlane(cpu.color[c], gpu.color[c], channel);
        for (int l = 0; l < 3; ++l)
            CompareLevel(cpu.levels[c][l], gpu.levels[c][l], channel + " L" + std::to_string(l + 1));
    }
}

bool SameState(const FilmScan3State& a, const FilmScan3State& b) {
    return a.frame_index == b.frame_index && a.fs_rate_limiter == b.fs_rate_limiter &&
           a.previous_sample_bytes == b.previous_sample_bytes && a.fs_overbitrate == b.fs_overbitrate;
}

void ComparePacket(const FilmScan3Frame& cpu, const FilmScan3Frame& gpu, const std::string& label) {
    Require(!cpu.sample.empty() && cpu.sample == gpu.sample, label + " packet");
    Require(cpu.tables.quant == gpu.tables.quant, label + " quant");
    Require(cpu.tables.scale == gpu.tables.scale, label + " scale");
    Require(SameState(cpu.state, gpu.state), label + " frame state");
    Require(FilmScan3FullCoefficientHashesEqual(cpu, gpu), label + " coefficient hashes");
}

Planes Padded(const Planes& src) {
    auto dst = src;
    for (int c = 0; c < 3; ++c) {
        auto& p = dst[c];
        const int next_stride = p.stride + 8 * (c + 1);
        if (!PlaneStorageFits(next_stride, p.height)) continue;
        p.stride = next_stride;
        p.pixels.assign(static_cast<std::size_t>(p.stride) * p.height, -12345);
        for (int y = 0; y < p.height; ++y)
            std::copy_n(src[c].pixels.data() + y * src[c].stride, p.width, p.pixels.data() + y * p.stride);
    }
    return dst;
}

void RunSequence(VulkanFrontend& vk, FilmScan3Geometry g, EncodingQuality quality) {
    const std::string label = std::string(hypercine::EncodingQualityName(quality)) + " "
                            + std::to_string(g.width) + "x" + std::to_string(g.height);
    const auto scalar = detail::CpuFrontend(g, WaveletIsa::Scalar);
    const auto stages = std::make_shared<StageAdapter>(vk, g);
    FilmScan3Encoder cpuBgra(g, WaveletIsa::Scalar), cpuNative(g, WaveletIsa::Scalar);
    cpuBgra.SetSessionQuality(quality);
    cpuNative.SetSessionQuality(quality);
    std::array<FilmScan3Encoder, 2> bgra, native;
    for (auto* encoder : {&bgra[0], &bgra[1], &native[0], &native[1]}) {
        detail::FrontendAccess::Use(*encoder, stages);
        encoder->SetSessionQuality(quality);
    }

    using namespace reference_fixture;
    const int row = g.width * 4;
    for (int frame = 0; frame < 2; ++frame) {
        const auto pattern = frame == 0 ? Phase3APattern::DeterministicNoise : Phase3APattern::HorizontalGradient;
        AlignedVector<uint8_t> pixels(static_cast<std::size_t>(row) * g.height);
        GeneratePhase3AFrame(g.width, g.height, frame, pattern, pixels.data(), row, 0x1337BEEFu);
        auto planes = ConvertFilmScan3Bgra(pixels.data(), pixels.size(), g.width, g.height, row);
        // Distinguish native input from reconversion and exercise both code limits.
        planes[0].pixels[0] = 1024;
        planes[2].pixels[0] = 0;
        const auto cpuColor = cpuBgra.Encode(pixels.data(), pixels.size(), row);
        const auto cpuPlanes = cpuNative.Encode(planes);

        for (int pad = 0; pad <= 1; ++pad) {
            const auto context = label + " frame=" + std::to_string(frame) + (pad ? " padded" : " packed");
            const int stride = row + 16 * pad;
            AlignedVector<uint8_t> input(static_cast<std::size_t>(stride) * (g.height - 1) + row, 0xa5);
            for (int y = 0; y < g.height; ++y)
                std::copy_n(pixels.data() + y * row, row, input.data() + y * stride);
            const auto source = pad ? Padded(planes) : planes;

            // Audit every pre-quantization band, including the two intermediate LLs.
            if (frame == 0 && quality == EncodingQuality::FilmScan3) {
                const auto auditStart = vk.completed_dispatches();
                ComparePyramid(scalar->Transform(pixels.data(), pixels.size(), g.width, g.height, row, true),
                               stages->Transform(input.data(), input.size(), g.width, g.height, stride, true),
                               context + " BGRA");
                ComparePyramid(scalar->TransformPlanes(planes, true), stages->TransformPlanes(source, true),
                               context + " native");
                Require(vk.completed_dispatches() == auditStart + 55, context + " audit dispatch count");
            }

            const auto before = vk.completed_dispatches();
            const auto color = bgra[pad].Encode(input.data(), input.size(), stride);
            Require(vk.completed_dispatches() == before + 28, context + " BGRA dispatch count");
            ComparePacket(cpuColor, color, context + " BGRA");
            Require(SameState(cpuBgra.state(), bgra[pad].state()), context + " BGRA session state");
            const auto fromPlanes = native[pad].Encode(source);
            Require(vk.completed_dispatches() == before + 28 + 27, context + " native dispatch count");
            ComparePacket(cpuPlanes, fromPlanes, context + " native");
            Require(SameState(cpuNative.state(), native[pad].state()), context + " native session state");

            if (frame == 0 && g.width == 128) {
                Reject(vk, [&] { bgra[pad].Encode(input.data(), input.size() - 1, stride); }, "short BGRA");
                auto invalid = source;
                invalid[1].pixels[0] = 1025;
                Reject(vk, [&] { native[pad].Encode(invalid); }, "native sample above range");
                Require(SameState(cpuBgra.state(), bgra[pad].state()) &&
                        SameState(cpuNative.state(), native[pad].state()), context + " refusal changed state");
            }
        }
        std::cout << label << " frame=" << frame << " packed+padded BGRA=28 native=27 dispatches each"
                  << " packet/quant/scale/state/30 hashes equal, native FNV64" << std::hex;
        for (auto hash : cpuPlanes.coefficient_fnv64) std::cout << ' ' << hash;
        std::cout << std::dec << '\n';
    }
}
void CheckUnequalChromaAndDiagOff(VulkanFrontend& vk, FilmScan3Geometry g) {
    const auto scalar = detail::CpuFrontend(g, WaveletIsa::Scalar);
    const auto stages = std::make_shared<StageAdapter>(vk, g);
    using namespace reference_fixture;
    const int row = g.width * 4;
    AlignedVector<uint8_t> pixels(static_cast<std::size_t>(row) * g.height);
    GeneratePhase3AFrame(g.width, g.height, 0, Phase3APattern::DeterministicNoise, pixels.data(), row, 0x1337BEEFu);
    auto base_planes = ConvertFilmScan3Bgra(pixels.data(), pixels.size(), g.width, g.height, row);
    // Unequal chroma strides (Cr.stride != Cb.stride) with distinct poisoned sentinels.
    const int pads[3] = {16, 8, 24};
    const int16_t sentinels[3] = {-11111, -22222, 22222};
    Planes planes{Plane(g.width, g.height), Plane(g.width / 2, g.height), Plane(g.width / 2, g.height)};
    for (int c = 0; c < 3; ++c) {
        auto& p = planes[c];
        const int tight = (p.width + 7) & ~7;
        const int wanted = tight + pads[c];
        p.stride = PlaneStorageFits(wanted, p.height) ? wanted : tight;
        p.pixels.assign(static_cast<std::size_t>(p.stride) * p.height, sentinels[c]);
        for (int y = 0; y < p.height; ++y)
            std::copy_n(base_planes[c].pixels.data() + static_cast<std::size_t>(y) * base_planes[c].stride,
                        p.width, p.pixels.data() + static_cast<std::size_t>(y) * p.stride);
        p.pixels[0] = c == 0 ? 1024 : 0;
        p.pixels[static_cast<std::size_t>(p.height - 1) * p.stride + p.width - 1] = c == 2 ? 1024 : 512;
    }
    const std::array<AlignedVector<int16_t>, 3> saved{{planes[0].pixels, planes[1].pixels, planes[2].pixels}};
    ComparePyramid(scalar->TransformPlanes(planes, true), stages->TransformPlanes(planes, true),
                   "unequal-chroma " + std::to_string(g.width) + "x" + std::to_string(g.height));
    FilmScan3Encoder enc_cpu(g, WaveletIsa::Scalar), enc_gpu(g), enc_off(g);
    detail::FrontendAccess::Use(enc_gpu, stages);
    detail::FrontendAccess::Use(enc_off, stages);
    enc_cpu.SetSessionQuality(EncodingQuality::FilmScan3);
    enc_gpu.SetSessionQuality(EncodingQuality::FilmScan3);
    enc_off.SetSessionQuality(EncodingQuality::FilmScan3);
    enc_off.SetCoefficientHashing(false);
    const auto p_cpu = enc_cpu.Encode(planes);
    const auto p_gpu = enc_gpu.Encode(planes);
    const auto p_off = enc_off.Encode(planes);
    ComparePacket(p_cpu, p_gpu, "unequal-chroma packet");
    Require(p_off.coefficient_hash == FilmScan3CoefficientHash::DiagnosticOff &&
            p_off.sample == p_cpu.sample && p_off.tables.quant == p_cpu.tables.quant &&
            p_off.tables.scale == p_cpu.tables.scale && SameState(p_off.state, p_cpu.state),
            "diagnostics-off parity failed on unequal chroma");
    for (int c = 0; c < 3; ++c)
        Require(planes[c].pixels == saved[c], "Vulkan modified unequal-chroma input or padding");
    std::cout << "PASS V2 unequal-chroma+diag-off " << g.width << "x" << g.height
              << " strides=" << planes[0].stride << "/" << planes[1].stride << "/" << planes[2].stride << '\n';
}

} // namespace

int main(int argc, char** argv) try {
    bool uhd = false;
    std::vector<char*> filtered;
    filtered.push_back(argv[0]);
    for (int i = 1; i < argc; ++i) {
        if (std::string_view(argv[i]) == "--uhd") uhd = true;
        else filtered.push_back(argv[i]);
    }
    const auto options = hypercine_test::ParseVulkanOptions(static_cast<int>(filtered.size()), filtered.data());
    const bool required = options.required;
    const auto discovery = hypercine::vulkan::DiscoverDevice();
    if (!discovery.available) {
        std::cout << "Vulkan device unavailable: " << discovery.notes << '\n';
        if (required) throw std::runtime_error("physical GPU required");
        std::cout << "SKIP (no Vulkan device; not required)\n";
        return 77;
    }
    VulkanFrontend vk(options.index);
    Require(vk.info().available, "Vulkan initialization failed: " + vk.info().notes);
    Require(!vk.info().device_name.empty(), "missing Vulkan device identity");
    std::cout << "Vulkan device: " << vk.info().device_name
              << (vk.is_hardware_gpu() ? " (hardware GPU)\n" : " (non-hardware or unverified)\n");
    Require(!required || vk.is_hardware_gpu(), "physical GPU required");
    std::cout << vk.ShaderFingerprint();
    CheckPrescale(vk);
    for (auto shape : {FilmScan3Geometry{128, 24}, FilmScan3Geometry{256, 256},
                       FilmScan3Geometry{1920, 1080}})
        CheckUnequalChromaAndDiagOff(vk, shape);
    if (uhd) CheckUnequalChromaAndDiagOff(vk, {3840, 2160});
    using Q = EncodingQuality;
    for (auto q : {Q::Low, Q::Medium, Q::High, Q::FilmScan1, Q::FilmScan2, Q::FilmScan3}) {
        for (auto shape : {FilmScan3Geometry{128, 24}, FilmScan3Geometry{256, 256},
                           FilmScan3Geometry{1920, 1080}})
            RunSequence(vk, shape, q);
        if (uhd) RunSequence(vk, {3840, 2160}, q);
    }
    std::cout << "RESULT: PASS (Vulkan CFHD stage and packet parity, dispatches="
              << vk.completed_dispatches() << ")\n";
    return 0;
} catch (const std::exception& e) {
    std::cerr << "RESULT: FAIL (" << e.what() << ")\n";
    return 1;
}
