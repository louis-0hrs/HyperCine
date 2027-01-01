// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// Binary child of metal_picture.py. The parent authenticates the packets.
// No source picture, reference coefficients or expected output enter this process.
#include "hypercine/decoder.h"
#include "hypercine/standalone.h"

#include <array>
#include <cstdint>
#include <cstdio>
#include <fstream>
#include <stdexcept>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

namespace {
using namespace HyperCine;
using Bytes = hypercine::standalone::AlignedVector<uint8_t>;
using Words = hypercine::standalone::AlignedVector<uint16_t>;

void Require(bool ok) {
    if (!ok) throw std::runtime_error("packet pair");
}

void Append(Decoder& decoder, const Bytes& packet, int level, Words& words) {
    constexpr DecodeResolution scales[] = {DecodeResolution::Full, DecodeResolution::Half,
                                            DecodeResolution::Quarter, DecodeResolution::Eighth};
    DecodeRequest req;
    req.format = DecodePixelFormat::HostYUV422P10;
    req.orientation = DecodeOrientation::TopDown;
    req.matrix = DecodeMatrix::BT709;
    req.range = DecodeRange::VideoSystems;
    req.resolution = scales[level];
    DecodeError err{};
    const auto t = decoder.QueueDecode(packet.data(), packet.size(), req, &err);
    Require(t && err == DecodeError::None);
    const auto end = decoder.WaitForDecode(t);
    HostOutput out{};
    Require(end.state == DecodeState::Ready && end.error == DecodeError::None &&
            decoder.GetHostOutput(t, &out) && out.ticket.owner == t.owner && out.ticket.value == t.value &&
            out.width == (1920 >> level) && out.height == (1080 >> level) &&
            out.resolution == req.resolution && out.precision == 10 && out.plane_count == 3);
    for (int c = 0; c < 3; ++c) {
        const auto& plane = out.planes[c];
        Require(plane.width == (c ? out.width / 2 : out.width) && plane.height == out.height &&
                plane.samples && uintptr_t(plane.samples) % 16 == 0 && plane.pitch_bytes % 16 == 0 &&
                plane.pitch_bytes == (size_t(plane.width) * 2 + 15) / 16 * 16);
        for (int y = 0; y < plane.height; ++y) {
            const auto* row = plane.samples + size_t(y) * (plane.pitch_bytes / 2);
            words.insert(words.end(), row, row + plane.width);
        }
    }
    Require(decoder.ReleaseOutput(t) && !decoder.GetHostOutput(t, &out));
}
} // namespace

int main(int argc, char** argv) try {
    Require(argc == 2);
    const uint16_t one = 1;
    Require(*reinterpret_cast<const unsigned char*>(&one) == 1);
    std::ifstream input(argv[1], std::ios::binary);
    std::array<Bytes, 2> packets{Bytes(185648), Bytes(315720)};
    for (auto& packet : packets)
        Require(bool(input.read(reinterpret_cast<char*>(packet.data()), std::streamsize(packet.size()))));
    Require(input.peek() == std::char_traits<char>::eof() && input.eof() && !input.bad());

    HyperCine::DecoderConfig cfg;
    cfg.backend = HyperCine::DecodeBackend::CpuHost;
    cfg.maximum_width = 1920;
    cfg.maximum_height = 1080;
    cfg.host_worker_count = 1;
    cfg.slot_count = 1;
    HyperCine::Decoder decoder(cfg);
    Require(decoder.Initialize() == HyperCine::DecodeError::None && decoder.Capabilities().host_yuv422_p10);
    Words words;
    constexpr size_t total = 2 * 2 * (4147200 + 1036800 + 259200 + 64800);
    words.reserve(total);
    for (int pass = 0; pass < 2; ++pass)
        for (const auto& packet : packets)
            for (int level = 3; level >= 0; --level)
                Append(decoder, packet, level, words);
    Require(words.size() == total);
#ifdef _WIN32
    Require(_setmode(_fileno(stdout), _O_BINARY) != -1);
#endif
    Require(std::fwrite(words.data(), sizeof(uint16_t), total, stdout) == total && !std::fflush(stdout));
    return 0;
} catch (...) {
    return 1;
}
