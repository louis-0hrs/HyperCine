// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// Measurement probe only. Each generation is an entire one-frame sequence.
// Use coded p10 directly, with no RGB conversion, metadata application or sidecar.
#include "hypercine/decoder.h"
#include "hypercine/filmscan3.h"
#if defined(HYPERCINE_TEST_METAL_GENERATIONS) || defined(HYPERCINE_TEST_OPENCL_GENERATIONS)
#include "apple_generation_backend.h"
#define HYPERCINE_TEST_APPLE_GENERATIONS
#endif

#include <charconv>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {
namespace hc = hypercine::standalone;
using namespace HyperCine;
using Bytes = hc::AlignedVector<uint8_t>;
constexpr int width = 128, height = 64;
constexpr size_t frame_bytes = 4 * width * height;

void Require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

int Number(std::string_view text, int limit) {
    int value = 0;
    const auto end = text.data() + text.size();
    const auto result = std::from_chars(text.data(), end, value);
    Require(result.ec == std::errc{} && result.ptr == end && value >= 1 && value <= limit, "invalid argument");
    return value;
}

Bytes Load(const char* path) {
    std::ifstream input(path, std::ios::binary);
    Bytes raw(frame_bytes);
    Require(bool(input.read(reinterpret_cast<char*>(raw.data()), frame_bytes)), "missing or short input");
    Require(input.peek() == std::char_traits<char>::eof() && !input.bad(), "input extent");
    return raw;
}

// Match the raw Y, Cb, Cr input to the encoder's Y, Cr, Cb planes.
hc::Planes Planes(const Bytes& raw) {
    Require(raw.size() == frame_bytes, "frame extent");
    hc::Planes input{hc::Plane(width, height), hc::Plane(width / 2, height), hc::Plane(width / 2, height)};
    size_t i = 0;
    for (int c : {0, 2, 1}) {
        auto& p = input[c];
        Require(p.stride == p.width && p.stride % 8 == 0, "source stride");
        for (auto& sample : p.pixels) {
            const int v = raw[i] + 256 * raw[i + 1];
            Require(v <= 1023, "invalid input precision");
            sample = int16_t(v);
            i += 2;
        }
    }
    return input;
}

// Read back the planes actually submitted to Encode. A stale input, wrong
// plane order or depth change must be visible to the driver.
Bytes Submitted(const hc::Planes& planes) {
    Bytes raw;
    raw.reserve(frame_bytes);
    for (int c : {0, 2, 1}) {
        const auto& p = planes[c];
        Require(p.width == (c ? width / 2 : width) && p.height == height && p.stride == p.width,
                "unexpected encoder plane");
        for (auto v : p.pixels) {
            Require(v >= 0 && v <= 1023, "invalid encoder precision");
            raw.push_back(uint8_t(v & 255));
            raw.push_back(uint8_t(v >> 8));
        }
    }
    return raw;
}

Bytes Decode(Decoder& decoder, const Bytes& packet, size_t& capacity) {
    DecodeRequest req;
    req.format = DecodePixelFormat::HostYUV422P10;
    req.orientation = DecodeOrientation::TopDown;
    req.matrix = DecodeMatrix::BT709;
    req.range = DecodeRange::VideoSystems;
    DecodeError err{};
    const auto ticket = decoder.QueueDecode(packet.data(), packet.size(), req, &err);
    Require(ticket && err == DecodeError::None && decoder.WaitForDecode(ticket).state == DecodeState::Ready,
            "native packet refused");
    HostOutput out{};
    Require(decoder.GetHostOutput(ticket, &out) && out.precision == 10 && out.plane_count == 3 &&
            out.width == width && out.height == height && out.ticket.owner == ticket.owner &&
            out.ticket.value == ticket.value, "wrong host descriptor");
    const auto stats = decoder.MemoryStats();
    Require(stats.slot_count == 1 && !stats.device_bytes && !stats.pinned_host_bytes &&
            !stats.cuda_allocation_calls, "unexpected backend storage");
    capacity = stats.pageable_capacity_bytes;
    Bytes raw;
    raw.reserve(frame_bytes);
    for (int c = 0; c < 3; ++c) {
        const auto& p = out.planes[c];
        Require(p.width == (c ? width / 2 : width) && p.height == height &&
                p.samples && uintptr_t(p.samples) % 16 == 0 && p.pitch_bytes == size_t(p.width) * 2,
                "unexpected decoded plane");
        for (int i = 0; i < p.width * p.height; ++i) {
            const auto code = p.samples[i];
            Require(code <= 1023, "invalid decoded precision");
            raw.push_back(uint8_t(code & 255));
            raw.push_back(uint8_t(code >> 8));
        }
    }
    Require(decoder.ReleaseOutput(ticket), "release failed");
    return raw;
}

std::string Hex(const Bytes& bytes) {
    constexpr char digits[] = "0123456789abcdef";
    std::string result;
    result.reserve(2 * bytes.size());
    for (const auto b : bytes) {
        result.push_back(digits[b >> 4]);
        result.push_back(digits[b & 15]);
    }
    return result;
}

template<class T> void Array(const T& values) {
    std::cout << '[';
    bool first = true;
    for (const auto v : values) {
        if (!first) std::cout << ',';
        std::cout << v;
        first = false;
    }
    std::cout << ']';
}

void State(const hc::FilmScan3State& s) {
    std::cout << '[' << s.frame_index << ',' << s.fs_rate_limiter << ','
              << s.previous_sample_bytes << ',' << s.fs_overbitrate << ']';
}
} // namespace

int main(int argc, char** argv) try {
    Require(argc == 4, "expected quality, generation count and raw input");
    const int quality = Number(argv[1], 6);
    const int count = Number(argv[2], 50);
    auto previous = Load(argv[3]);

    DecoderConfig cfg;
    cfg.backend = DecodeBackend::CpuHost;
    cfg.maximum_width = width;
    cfg.maximum_height = height;
    cfg.host_worker_count = 1;
    cfg.slot_count = 1;
    Decoder decoder(cfg);
    Require(decoder.Initialize() == DecodeError::None && decoder.Capabilities().host_yuv422_p10,
            "CpuHost unavailable");
#ifdef HYPERCINE_TEST_APPLE_GENERATIONS
    const auto device = apple_generation::Open({width, height});
#endif
    for (int n = 1; n <= count; ++n) {
        hc::FilmScan3Encoder encoder({width, height}, hc::WaveletIsa::Scalar);
        encoder.SetSessionQuality(static_cast<hypercine::EncodingQuality>(quality));
#ifdef HYPERCINE_TEST_APPLE_GENERATIONS
        hc::detail::FrontendAccess::Use(encoder, device);
#endif
        const auto input = Planes(previous);
        const auto frame = encoder.Encode(input);
        Require(frame.coefficient_hash == hc::FilmScan3CoefficientHash::Full, "missing coefficient trace");
        const Bytes packet(frame.sample.begin(), frame.sample.end());
        size_t capacity = 0, again = 0;
        auto pixels = Decode(decoder, packet, capacity);
        Require(Decode(decoder, packet, again) == pixels && again == capacity, "persistent repetition disagrees");

        std::cout << "{\"n\":" << n << ",\"quality\":" << int(encoder.session_quality())
                  << ",\"input\":\"" << Hex(Submitted(input)) << "\",\"packet\":\"" << Hex(packet)
                  << "\",\"output\":\"" << Hex(pixels) << "\",\"host_capacity\":" << capacity
                  << ",\"state_used\":";
        State(frame.state);
        std::cout << ",\"state_after\":";
        State(encoder.state());
        std::cout << ",\"quant\":";
        Array(frame.tables.quant);
        std::cout << ",\"scale\":";
        Array(frame.tables.scale);
        std::cout << ",\"coefficient_fnv64\":";
        Array(frame.coefficient_fnv64);
#ifdef HYPERCINE_TEST_APPLE_GENERATIONS
        apple_generation::Trace(std::cout, device, static_cast<unsigned>(n));
#endif
        std::cout << "}\n";
        Require(bool(std::cout), "trace write failed");
        previous.swap(pixels);
    }
    std::cout.flush();
    return std::cout ? 0 : 1;
} catch (const std::exception& e) {
    std::cerr << "CPU generation probe failed: " << e.what() << '\n';
    return 1;
}
