// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// Matched-packet legacy CFHD compatibility diagnostic. Only this test links
// the SDK peer. The CPU decoder receives the packet through its public API.
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include "decode_phase0_support.h"
#include "hypercine/decoder.h"
#include <cmath>
#include <iostream>
#include <limits>
#include <utility>

namespace {
using DecodePhase0::Bytes;
using DecodePhase0::Check;
using DecodePhase0::Hash;
using DecodePhase0::Sample;
using Words = HyperCineTest::AlignedVector<uint16_t>;

void Require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

// Top-down YU64 (Y0, Cr, Y1, Cb). Distinct chroma ranges expose swaps.
// The luma detail varies at both odd and even pixel positions.
Words Source(int w, int h) {
    Words input(size_t(w) * h * 2);
    for (int y = 0; y < h; ++y) {
        const auto luma = [=](int x) { return 96 + x * 593 / w + y * 147 / h + (x ^ y) % 13; };
        for (int x = 0; x < w; x += 2) {
            const size_t i = (size_t(y) * w + x) * 2;
            input[i]     = uint16_t(luma(x) << 6);
            input[i + 1] = uint16_t((610 + x * 155 / w - y * 67 / h) << 6);
            input[i + 2] = uint16_t(luma(x + 1) << 6);
            input[i + 3] = uint16_t((242 + y * 131 / h + x * 72 / w) << 6);
        }
    }
    return input;
}

Sample Encode(int w, int h, Words input) {
    CFHD_EncoderRef raw = nullptr;
    const auto status = CFHD_OpenEncoder(&raw, nullptr);
    DecodePhase0::Encoder encoder(raw);
    Check(status, "open encoder");
    Check(CFHD_PrepareToEncode(raw, w, h, CFHD_PIXEL_FORMAT_YU64, CFHD_ENCODED_FORMAT_YUV_422,
                               CFHD_ENCODING_FLAGS_NONE, CFHD_ENCODING_QUALITY_FILMSCAN3), "prepare YU64");
    std::srand(DecodePhase0::Seed);
    Check(CFHD_EncodeSample(raw, input.data(), w * 4), "encode YU64");
    void* data = nullptr;
    size_t size = 0;
    Check(CFHD_GetSampleData(raw, &data, &size), "get sample");
    Require(data && size && size <= 32u * 1024 * 1024, "packet size");
    const auto* begin = static_cast<const uint8_t*>(data);
    Sample sample{w, h, 0, Bytes(begin, begin + size), {}};
    DecodePhase0::NormalizeMetadata(sample.compressed);
    return sample;
}

// Two independent handles, with a second decode on the first handle.
// Never vote across divergent captures or feed one decoder's output to the other.
bool StablePeer(const Sample& sample, Bytes& expected) {
    for (int session = 0; session < 2; ++session) {
        auto copy = sample;
        DecodePhase0::ReferenceDecoder peer(copy, CFHD_PIXEL_FORMAT_YU64);
        Require(peer.pitch == 4 * sample.width, "SDK pitch");
        for (int repeat = 0; repeat < 2 - session; ++repeat) {
            std::fill(peer.output.begin(), peer.output.end(), uint8_t(0x33 + session + repeat));
            peer.SeedDither();
            peer.Decode(copy);
            peer.VerifyThreads();
            Require(copy.compressed == sample.compressed, "peer modified packet");
            if (expected.empty()) expected = peer.output;
            else if (expected != peer.output) return false;
        }
    }
    return true;
}

bool Compare(int w, int h) {
    using namespace HyperCine;
    const auto source = Source(w, h);
    const auto sample = Encode(w, h, source);
    const auto& packet = sample.compressed;
    std::cout << w << 'x' << h << " normalized_packet_fnv1a64=" << Hash(packet.data(), packet.size())
              << " bytes=" << packet.size() << std::flush;
    DecoderConfig config;
    config.backend = DecodeBackend::CpuHost;
    config.maximum_width = w;
    config.maximum_height = h;
    config.slot_count = 1;
    HyperCine::Decoder decoder(config);
    Require(decoder.Initialize() == DecodeError::None, "CPU initialization");
    DecodeRequest request;
    request.format = DecodePixelFormat::HostYUV422P10;
    request.orientation = DecodeOrientation::TopDown;
    request.range = DecodeRange::VideoSystems;
    DecodeError error{};
    const auto ticket = decoder.QueueDecode(packet.data(), packet.size(), request, &error);
    HostOutput out;
    Require(ticket && error == DecodeError::None && decoder.WaitForDecode(ticket).state == DecodeState::Ready &&
            decoder.GetHostOutput(ticket, &out), "CPU host decode");
    Require(out.width == w && out.height == h && out.precision == 10 && out.plane_count == 3, "CPU geometry");

    Bytes peer;
    const bool stable = StablePeer(sample, peer);
    size_t mismatches = 0;
    for (int ch = 0; ch < 3; ++ch) {
        const auto& plane = out.planes[ch];
        const int width = ch ? w / 2 : w;
        Require(plane.samples && uintptr_t(plane.samples) % 16 == 0 && plane.width == width &&
                plane.height == h && plane.pitch_bytes >= size_t(width) * 2 && plane.pitch_bytes % 16 == 0,
                "CPU plane descriptor");
        double squared = 0;
        for (int y = 0; y < h; ++y) {
            const auto* row = plane.samples + size_t(y) * (plane.pitch_bytes / 2);
            for (int x = 0; x < width; ++x) {
                const size_t i = size_t(y) * w * 2 + (ch ? 4 * x + (ch == 1 ? 3 : 1) : 2 * x);
                const int actual = row[x];
                Require(actual <= 1023, "CPU p10 range");
                const int diff = actual - (source[i] >> 6);
                squared += diff * diff;
                const int yu64 = peer[2 * i] | (int(peer[2 * i + 1]) << 8);
                if (stable && actual != (yu64 >> 6)) ++mismatches;
            }
        }
        // Compare to the original source independently of the peer comparison.
        const double psnr = squared ? 10 * std::log10(1023.0 * 1023 * width * h / squared)
                                    : std::numeric_limits<double>::infinity();
        std::cout << " " << (ch == 0 ? "Y" : ch == 1 ? "Cb" : "Cr") << "_dB=" << psnr;
        Require(psnr > 35.0, "source PSNR <= 35 dB");
    }
    Require(decoder.ReleaseOutput(ticket), "CPU release");
    if (!stable) {
        std::cout << " UNQUALIFIED: SDK captures differ\n";
        return false;
    }
    std::cout << " samples=" << 2 * w * h << " mismatches=" << mismatches << '\n';
    Require(mismatches == 0, "SDK p10 comparison");
    return true;
}
} // namespace

int main() try {
    // 320 exercises chroma gaps. 352 adds luma gaps and another chroma
    // level. 336 and 720 have odd-width chroma LL, with and without a
    // final alignment word. 704x488 isolates odd LL height at even width.
    bool stable = true;
    for (const auto& size : {std::pair<int, int>{320, 192}, {352, 192}, {336, 192}, {336, 200},
                             {720, 480}, {720, 576}, {720, 488}, {704, 488},
                             {1280, 720}, {1920, 1080}, {1920, 1088}})
        if (!Compare(size.first, size.second)) stable = false;
    return stable ? 0 : 77;
} catch (const std::exception& e) {
    std::cerr << " CPU host geometry failed: " << e.what() << '\n';
    return 1;
}
