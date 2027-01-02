// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "../src/core/decode_cpu.h"
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <limits>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {
using namespace HyperCine;
using Bytes = std::vector<uint8_t>;
const std::filesystem::path fixtures = HYPERCINE_CPU_PICTURE_FIXTURES;
constexpr size_t edge = 128;
constexpr const char* names[] = {"flat", "gradient", "canonical", "control"};
// FNV-1a over tight little-endian signed words, CFHD channel order Y/Cr/Cb.
// Columns 0..9: SDK after entropy and dequant. 10..11: reconstructed LL
// after inverse of wavelets 3 and 2. 12..13: finest vertical low/highpass
// before the final horizontal inverse. See docs/validation/CPU_HOST_PICTURE.md.
constexpr uint64_t sdk_stage[4][3][14] = {
    {
        {
            0xf6854b7a5096bf25ULL, 0x7da144b97d054b25ULL, 0x7da144b97d054b25ULL,
            0x7da144b97d054b25ULL, 0x28c31cf8df2ec325ULL, 0x28c31cf8df2ec325ULL,
            0x28c31cf8df2ec325ULL, 0xb9d103fd6854a325ULL, 0xb9d103fd6854a325ULL,
            0xb9d103fd6854a325ULL, 0x44149cea8fe5c325ULL, 0xf7d061bc54706325ULL,
            0xe7705e97390ca325ULL, 0x9c1bda7f8c872325ULL,
        },
        {
            0x3c0deb6cd11f8f25ULL, 0xd80ac658736bb725ULL, 0xd80ac658736bb725ULL,
            0xd80ac658736bb725ULL, 0x51d88627df287325ULL, 0x51d88627df287325ULL,
            0x51d88627df287325ULL, 0xb93a0c83ce3b6325ULL, 0xb93a0c83ce3b6325ULL,
            0xb93a0c83ce3b6325ULL, 0xbe3507472a3e4b25ULL, 0xd2c53d2703bda325ULL,
            0xf55c8128466da325ULL, 0xb9d103fd6854a325ULL,
        },
        {
            0x3c0deb6cd11f8f25ULL, 0xd80ac658736bb725ULL, 0xd80ac658736bb725ULL,
            0xd80ac658736bb725ULL, 0x51d88627df287325ULL, 0x51d88627df287325ULL,
            0x51d88627df287325ULL, 0xb93a0c83ce3b6325ULL, 0xb93a0c83ce3b6325ULL,
            0xb93a0c83ce3b6325ULL, 0xbe3507472a3e4b25ULL, 0xd2c53d2703bda325ULL,
            0xf55c8128466da325ULL, 0xb9d103fd6854a325ULL,
        },
    },
    {
        {
            0xc14214ee375b574dULL, 0xc6c9df10b41be44cULL, 0x3086c21fc6c8079cULL,
            0x5833dc7a0acebdddULL, 0x1b41c43584ffd09eULL, 0xf563820420997c35ULL,
            0xd7cda3fd57356a1dULL, 0x68d76d63a28d30cfULL, 0xf16ae0ce0c4cc68cULL,
            0x0ebab3b1904be33bULL, 0x2a46185560c71475ULL, 0x4cabd6556ab63b4dULL,
            0x53d0ceea9b50fa3fULL, 0x28aac09bb754f673ULL,
        },
        {
            0x7236beb6235bfa3dULL, 0x0ee152abc5c7036aULL, 0xa7856e6420b0b06cULL,
            0xec9a7e788f4bf4a3ULL, 0x4914c1e7e414d12dULL, 0xd88fcfb82d595b47ULL,
            0xa738f2ad94e5d3cfULL, 0xc37370cc8dd7dfaaULL, 0x59573f2539a90cbbULL,
            0x84aa4be4e1f1111aULL, 0x14642da40a731ee0ULL, 0x03e001ad8bde5cd8ULL,
            0x1ebdfc30f2d643a7ULL, 0x7ce9b877193632a9ULL,
        },
        {
            0xad071d41ec54e409ULL, 0x91d9046399bcf001ULL, 0xbbe7c1838a909c54ULL,
            0xb64b7f43a7e5d5f8ULL, 0x0e7a49866580b8bbULL, 0x6ee3bd8a1b4090a8ULL,
            0xf58cc0dfbacb27eaULL, 0xbce1f83257b53d6cULL, 0x70df341524229099ULL,
            0x86cac1440c5204a2ULL, 0x497d68174030d7adULL, 0xdd3f94ce9bc8a5e2ULL,
            0xcdff0baf182b35a6ULL, 0x4ef1d0a264cf5bb6ULL,
        },
    },
    {
        {
            0x18bc810680ab34deULL, 0xf4eee46caf503e19ULL, 0x20f8ffe6a1a40d3bULL,
            0xb48f036c83cd0c0bULL, 0x1094d31df28c4b29ULL, 0xd095c65b25f9df94ULL,
            0xefb1aea13d7ad2aeULL, 0xb13caeaa3c69ef1fULL, 0x00730908efeffa06ULL,
            0xd6d551023e060dc4ULL, 0x1292272af929f53aULL, 0x7ca97f88426f6e61ULL,
            0x4b2b6f9adb3dda35ULL, 0xc89aa628d4096687ULL,
        },
        {
            0x7661de4a3ad252e8ULL, 0x2d82c6794b296e7eULL, 0xf6c55066c078bb38ULL,
            0x1bfc4e74326b730cULL, 0x60c81debdee1de8fULL, 0x6000868558870251ULL,
            0x1a2a28acc4d64a50ULL, 0x4e5c6c77796a58c2ULL, 0x51efbb65be73dcdeULL,
            0x7ecb4ec3db5239acULL, 0xf8e050cb4ca3dcf2ULL, 0x9b8c1fd3f6dbfc2aULL,
            0x3afa171a7feddd21ULL, 0xf5edea9ad7b588d7ULL,
        },
        {
            0xb4b6dd4f14ac948cULL, 0xbc56fcfe6c2faf83ULL, 0xd3a6b6adaf45662aULL,
            0xbbac9f00c8d41249ULL, 0x327b3e6681f4f04bULL, 0xba2b47c867a7cd5aULL,
            0x35defb1fd93df428ULL, 0xb163dd52c1a56ae3ULL, 0x00156e6883d1694aULL,
            0xf223d351e6300cfbULL, 0x9f6f8fffd01f923cULL, 0x79ba92031c88d245ULL,
            0xdee9cd7984b256daULL, 0x986cfa39839bf59dULL,
        },
    },
    {
        {
            0x18bc810680ab34deULL, 0xf8a254d0a1ed92bdULL, 0x5e86288e7b401e70ULL,
            0x2e43117a4146d5c5ULL, 0xe90433ce01eeec0dULL, 0x50e5b9e204478740ULL,
            0xefb1aea13d7ad2aeULL, 0xe09a67ce3c0d8db1ULL, 0x1e32ef91f4d9089eULL,
            0x272089262b2014aaULL, 0xfc25128153c320f9ULL, 0xd19c3e45616879caULL,
            0x644b5bbaa9f0097eULL, 0x27f0ac7aed87fecbULL,
        },
        {
            0x7661de4a3ad252e8ULL, 0xd105fd35efeaea22ULL, 0xe683697451df8acdULL,
            0xa32e12a3f32884aaULL, 0x003e5ad191ea3ba1ULL, 0x6569d78c1909b690ULL,
            0x1a2a28acc4d64a50ULL, 0x000768296e8be7ddULL, 0x759e6db1657531f6ULL,
            0xb15a3c87565afcb9ULL, 0xf6aceb443f5e954bULL, 0x496f8aea55b4a54eULL,
            0x17fe6cdadcfd6acfULL, 0xcd49a60bb04dade7ULL,
        },
        {
            0xb4b6dd4f14ac948cULL, 0xc6e7622417f99c11ULL, 0xd80ac658736bb725ULL,
            0x3e361bfa9e62e5f6ULL, 0x07047e946ab86584ULL, 0x9ee950a8ea1bcfa1ULL,
            0x35defb1fd93df428ULL, 0x86afcde9908ae300ULL, 0x119701fed16d2ed0ULL,
            0xb93a0c83ce3b6325ULL, 0x8d6e66132ab772daULL, 0x614cbc9025c7e0d7ULL,
            0x5997f31f490eaae3ULL, 0x11014dca17b3af2bULL,
        },
    },
};
void Require(bool ok, const std::string& context) {
    if (!ok) throw std::runtime_error(context);
}
// A 64x64 4:2:2 frame has 4x8 coarsest chroma bands. Each highpass
// row codes four active positions followed by four implicit zero positions.
// These literal table-17 vectors are independent of the production writer.
void CheckHighpassRowGaps() {
    GpuEntropyBandDescriptor band{};
    band.width = 4;
    band.height = 8;
    band.pitch_samples = 8;
    band.pitch_bytes = 16;
    band.coefficient_count = 64;
    band.codebook_id = 1;
    band.quantization = 3;
    CpuDecodePlane plane;
    const auto decode = [&](const auto& payload) {
        band.payload_bytes = uint32_t(sizeof(payload));
        return DecodeCpuHostBand(payload, sizeof(payload), band, plane);
    };
    // +1, 15 zeros, -1, 42 zeros, +2, 4 zeros, end, word padding.
    // The 12- and 32-zero codes cross row boundaries.
    alignas(16) const uint8_t good[]{0x9a, 0x45, 0xc5, 0x00, 0x1c, 0x18, 0x8a, 0x5d, 0x18, 0x00, 0x00, 0x00};
    Require(decode(good) && plane.stride == 8 && plane.samples.size() == 64, "padded highpass extent");
    for (size_t i = 0; i < plane.samples.size(); ++i)
        Require(plane.samples[i] == (i == 0 ? 3 : i == 16 ? -3 : i == 59 ? 6 : 0), "padded highpass value");

    // All have a valid end code. Reject coefficients hidden in either gap,
    // a tight 32-position stream, a missing final zero, and a run past 64.
    alignas(16) const uint8_t first_gap[]{0x09, 0x8a, 0xd1, 0x01, 0x88, 0xa5, 0xd1, 0x80};
    alignas(16) const uint8_t last_gap[]{0xc5, 0x68, 0x80, 0x0b, 0x88, 0xa5, 0xd1, 0x80};
    alignas(16) const uint8_t tight[]{0xc5, 0x62, 0x29, 0x74, 0x60, 0x00, 0x00, 0x00};
    alignas(16) const uint8_t short_run[]{0xc5, 0x68, 0x80, 0x0c, 0x45, 0x2e, 0x8c, 0x00};
    alignas(16) const uint8_t long_run[]{0xc5, 0x68, 0xb4, 0xe2, 0x29, 0x74, 0x60, 0x00};
    Require(!decode(first_gap) && !decode(last_gap), "nonzero in highpass row gap");
    Require(!decode(tight) && !decode(short_run) && !decode(long_run), "highpass row gap length");

    const auto valid = band;
    band.pitch_samples = 4;
    Require(!decode(good), "inconsistent highpass stride");
    band = valid;
    band.pitch_bytes = 8;
    Require(!decode(good), "inconsistent highpass pitch");
    band = valid;
    band.coefficient_count = 32;
    Require(!decode(tight), "inconsistent highpass count");

    // The corresponding raw LL stores exactly 32 big-endian active words.
    band = valid;
    band.method = BandEncodingMethod::LowPass16S;
    band.channel_offset = 4;
    alignas(16) uint8_t ll[64]{};
    ll[9] = 3;   // First sample in the second row.
    ll[63] = 7;  // Last active sample.
    Require(decode(ll) && plane.samples[8] == 7 && plane.samples[59] == 11 &&
            plane.samples[4] == 0 && plane.samples[63] == 0, "tight raw LL with padded destination");
}

// A 5x9 LL has 45 tightly packed words. Only the enclosing chunk
// carries alignment. An odd *width* selects the legacy unsigned read,
// even when an even height eliminates the alignment word.
void CheckLowpassWords() {
    GpuEntropyBandDescriptor band{};
    band.method = BandEncodingMethod::LowPass16S;
    band.width = 5;
    band.height = 9;
    band.channel_offset = 5;
    alignas(16) uint8_t ll[96]{};
    ll[1] = 9;
    ll[2] = 0xff; ll[3] = 0xff;
    ll[4] = 0x80;
    ll[6] = 0x7f; ll[7] = 0xff;
    ll[11] = 20;
    ll[89] = 31;
    CpuDecodePlane p;
    const auto decode = [&](uint32_t bytes) {
        band.payload_bytes = bytes;
        return DecodeCpuHostBand(ll, sizeof(ll), band, p);
    };
    Require(decode(90) && p.stride == 8 && p.samples[0] == 14 && p.samples[1] == 32767 &&
            p.samples[2] == 32767 && p.samples[3] == 32767 && p.samples[5] == 0 &&
            p.samples[8] == 25 && p.samples[68] == 36 && p.samples[69] == 0, "odd LL words");
    Require(!decode(88) && !decode(92), "LL payload excludes alignment");
    band.channel_offset = 4;
    Require(!decode(90), "wrong odd LL offset");
    band.width = 4;
    Require(decode(72) && p.samples[0] == 13 && p.samples[1] == 3 &&
            p.samples[2] == -32764 && p.samples[3] == 32767, "signed even LL words");
    band.channel_offset = 5;
    Require(!decode(72), "wrong even LL offset");
}

Bytes Read(const std::filesystem::path& path, size_t max_size) {
    std::ifstream in(path, std::ios::binary | std::ios::ate);
    const auto length = in.tellg();
    Require(length > 0 && length <= std::streamoff(max_size), "fixture size");
    Bytes bytes(static_cast<size_t>(length));
    in.seekg(0);
    Require(bool(in.read(reinterpret_cast<char*>(bytes.data()), std::streamsize(bytes.size()))), "fixture read");
    return bytes;
}
Bytes Packet(size_t i) {
    return Read(fixtures / (i == 3 ? "windows-oracle" : "standalone") / (std::string(names[i]) + ".cfhd"), 65536);
}
constexpr uint64_t fnv_basis = 0xcbf29ce484222325ULL;
void HashRow(uint64_t& hash, const int16_t* row, int width) {
    for (int x = 0; x < width; ++x) {
        const uint16_t word = static_cast<uint16_t>(row[x]);
        hash = (hash ^ (word & 255u)) * 0x100000001b3ULL;
        hash = (hash ^ (word >> 8)) * 0x100000001b3ULL;
    }
}
uint64_t Hash(const CpuDecodePlane& plane) {
    uint64_t hash = fnv_basis;
    for (int y = 0; y < plane.height; ++y)
        HashRow(hash, plane.samples.data() + size_t(y) * plane.stride, plane.width);
    return hash;
}
void ObserveFinest(const CpuDecodePlane& rows, void* context) {
    auto& hash = *static_cast<std::array<uint64_t, 2>*>(context);
    for (size_t r = 0; r < 4; ++r)
        HashRow(hash[r / 2], rows.samples.data() + r * rows.stride, rows.width);
}
// Independently pinned buffers from the Full chain, in Half/Quarter/Eighth
// order and packet channel order. The reduced facade is exercised separately.
using ReducedOracle = std::array<std::array<CpuDecodePlane, 3>, 3>;
void CheckStages(const Bytes& packet, size_t i, ReducedOracle* oracle = nullptr) {
    std::vector<GpuEntropyBandDescriptor> d;
    DecodeError e{};
    Require(ParseCineFormCpuHostSample(packet.data(), packet.size(), d, &e) &&
            e == DecodeError::None && d.size() == 30, "stage parser admission");
    for (size_t ch = 0; ch < 3; ++ch) {
        const auto label = std::string(names[i]) + " channel " + std::to_string(ch);
        std::array<CpuDecodePlane, 10> bands;
        for (size_t s = 0; s < bands.size(); ++s) {
            Require(DecodeCpuHostBand(packet.data(), packet.size(), d[ch * 10 + s], bands[s]), label + " entropy");
            Require(Hash(bands[s]) == sdk_stage[i][ch][s], label + " band " + std::to_string(s));
        }
        if (oracle) (*oracle)[2][ch] = bands[0];
        auto ll = std::move(bands[0]);
        for (size_t s = 1; s < bands.size(); s += 3) {
            CpuDecodePlane next;
            const bool finest = s == 7;
            std::array<uint64_t, 2> rows{fnv_basis, fnv_basis};
            Require(InverseCpuHostStage(ll, bands[s], bands[s + 1], bands[s + 2],
                       d[ch * 10 + s].prescale == 2, next, finest ? ObserveFinest : nullptr, &rows),
                    label + " inverse");
            if (finest) {
                Require(rows[0] == sdk_stage[i][ch][12] && rows[1] == sdk_stage[i][ch][13],
                        label + " finest vertical strip");
            } else {
                Require(Hash(next) == sdk_stage[i][ch][10 + s / 3], label + " inverse stage " + std::to_string(s / 3));
                if (oracle) (*oracle)[1 - s / 3][ch] = next;
            }
            ll = std::move(next);
        }
    }
}
DecodeRequest Request() {
    DecodeRequest r;
    r.format = DecodePixelFormat::HostYUV422P10;
    r.orientation = DecodeOrientation::TopDown;
    r.range = DecodeRange::VideoSystems;
    return r;
}
void CheckPicture(Decoder& d, DecodeTicket t, size_t i, const Bytes& golden) {
    Require(d.PollDecode(t).state == DecodeState::Ready && d.WaitForDecode(t).error == DecodeError::None, "ready status");
    HostOutput out;
    Require(d.GetHostOutput(t, &out) && out.plane_count == 3 && out.precision == 10 &&
            out.width == int(edge) && out.height == int(edge) && out.resolution == DecodeResolution::Full &&
            out.ticket.owner == t.owner && out.ticket.value == t.value, "host output descriptor");
    size_t index = 0;
    for (size_t ch = 0; ch < 3; ++ch) {
        const auto& p = out.planes[ch];
        const size_t width = ch ? edge / 2 : edge;
        Require(p.samples && reinterpret_cast<uintptr_t>(p.samples) % 16 == 0 &&
                p.pitch_bytes == width * 2 && p.pitch_bytes % 16 == 0 &&
                p.width == int(width) && p.height == int(edge), "plane geometry/alignment");
        for (size_t y = 0; y < edge; ++y) {
            for (size_t x = 0; x < width; ++x, index += 2) {
                const unsigned expected = golden[index] | (unsigned(golden[index + 1]) << 8);
                if (p.samples[y * (p.pitch_bytes / 2) + x] != expected)
                    throw std::runtime_error(std::string(names[i]) + " pixel mismatch: plane=" + std::to_string(ch) +
                                             " x=" + std::to_string(x) + " y=" + std::to_string(y));
            }
        }
    }
    Require(index == golden.size(), "pixel extent");
    DeviceOutput device;
    int fake_stream = 0;
    Require(!d.GetDeviceOutput(t, &device) && device.plane_count == 0 &&
            !d.StreamWait(t, {&fake_stream}), "no device view/fallback on CPU");
}

void NoOutput(Decoder& d, DecodeTicket t) {
    HostOutput view;
    view.width = 42;
    view.planes[1].height = 42;
    Require(!d.GetHostOutput(t, &view) && !view.width && !view.plane_count &&
            !view.planes[1].samples && !view.planes[1].height && !view.ticket, "absent host output is cleared");
}
void Failure(Decoder& d, const uint8_t* p, size_t n, DecodeError expected,
             const DecodeRequest& request = Request()) {
    DecodeError e{};
    const auto t = d.QueueDecode(p, n, request, &e);
    Require(t && e == expected && d.PollDecode(t).state == DecodeState::Failed &&
            d.WaitForDecode(t).error == expected, "failed ticket: expected " + std::to_string(int(expected)) +
                                                ", got " + std::to_string(int(e)));
    NoOutput(d, t);
    Require(d.ReleaseOutput(t) && !d.ReleaseOutput(t), "failed ticket release");
}

// Public SDK AVI admission and advisory-tag controls for the CpuHost profile
// (#47/#381). Only the pinned upstream sample and the accepted control fixture
// enter; no SDK, FFmpeg or independent decoder runs.
void CheckPublicAviAdmission(const Bytes& control, const Bytes& control_golden) {
    DecoderConfig cfg;
    cfg.backend = DecodeBackend::CpuHost;
    cfg.slot_count = 1;
    Decoder decoder(cfg);
    Require(decoder.Initialize() == DecodeError::None && decoder.SlotCount() == 1,
            "public AVI control init");
    const auto set_word = [](Bytes& bytes, size_t at, uint16_t value) {
        Require(at + 2 <= bytes.size(), "field extent");
        bytes[at] = uint8_t(value >> 8);
        bytes[at + 1] = uint8_t(value);
    };
    const auto status = [](const Bytes& packet) {
        std::vector<GpuEntropyBandDescriptor> bands;
        DecodeError error{};
        const bool ok = ParseCineFormCpuHostSample(packet.data(), packet.size(), bands, &error);
        Require(ok == (error == DecodeError::None) && (!ok || bands.size() == 30),
                "parser admission status");
        return ok ? DecodeError::None : error;
    };
    // Control anchors: -71/12 at byte 32 and the sample-size word at byte 96.
    const auto variant = [&](int format, int format_value,
                             const std::vector<std::pair<int, int>>& fields) {
        Require(control.size() == 9184 && control[32] == 0xff && control[33] == 0xb9 &&
                control[34] == 0 && control[35] == 12 && control[96] == 0xde && control[97] == 0,
                "control field anchors");
        auto packet = control;
        packet.insert(packet.begin() + 96, fields.size() * 4, uint8_t(0));
        set_word(packet, 32, uint16_t(format));
        set_word(packet, 34, uint16_t(format_value));
        for (size_t i = 0; i < fields.size(); ++i) {
            set_word(packet, 96 + 4 * i, uint16_t(fields[i].first));
            set_word(packet, 96 + 4 * i + 2, uint16_t(fields[i].second));
        }
        return packet;
    };
    int admitted_count = 0;
    int refused_count = 0;
    const auto admitted = [&](const Bytes& packet) {
        Require(status(packet) == DecodeError::None, "admitted control parser");
        DecodeError error{};
        const auto ticket = decoder.QueueDecode(packet.data(), packet.size(), Request(), &error);
        Require(ticket && error == DecodeError::None, "admitted control queue");
        CheckPicture(decoder, ticket, 3, control_golden);
        Require(decoder.ReleaseOutput(ticket), "admitted control release");
        ++admitted_count;
    };
    const auto refused = [&](const Bytes& packet, DecodeError expected = DecodeError::InvalidSample) {
        Require(status(packet) == expected, "refused control parser");
        Failure(decoder, packet.data(), packet.size(), expected);
        ++refused_count;
    };
    // Positive input-format hints are accepted from the upstream threshold 100.
    admitted(variant(71, 100, {}));
    admitted(variant(71, 120, {}));
    // Optional-signed channel metadata before the channels, including the
    // public AVI shape (-93/0 alone and both fields with index below count).
    admitted(variant(-71, 12, {{-93, 0}}));
    admitted(variant(-71, 12, {{-92, 1}}));
    admitted(variant(-71, 12, {{-92, 2}}));
    admitted(variant(-71, 12, {{-92, 1}, {-93, 0}}));
    admitted(variant(-71, 12, {{-92, 2}, {-93, 0}}));
    admitted(variant(-71, 12, {{-92, 2}, {-93, 1}}));
    admitted(variant(71, 120, {{-92, 2}, {-93, 1}}));
    // Threshold and range refusals: +71 below 100 stays invalid, unsigned
    // channel tags are refused, duplicates and out-of-range values fail closed.
    refused(variant(71, 12, {}));
    refused(variant(71, 99, {}));
    refused(variant(71, 0, {}));
    refused(variant(-71, 12, {{92, 1}}));
    refused(variant(-71, 12, {{93, 0}}));
    refused(variant(-71, 12, {{-92, 1}, {-92, 1}}));
    refused(variant(-71, 12, {{-93, 0}, {-93, 0}}));
    refused(variant(-71, 12, {{-92, 0}}));
    refused(variant(-71, 12, {{-92, 3}}));
    refused(variant(-71, 12, {{-93, 2}}));
    refused(variant(-71, 12, {{-92, 1}, {-93, 1}}));
    refused(variant(-71, 12, {{-92, 2}, {-93, 2}}));

    const auto avi = Read(fixtures.parent_path().parent_path() /
                          "upstream/Example/videos/CFHDsample422.AVI", 6869096);
    Require(avi.size() == 6869096, "public AVI size");
    const auto matches = [&](size_t at, const char* four) {
        return at + 4 <= avi.size() && std::equal(four, four + 4, avi.begin() + ptrdiff_t(at));
    };
    Require(matches(4104, "movi"), "public AVI movi list");
    constexpr DecodeResolution levels[] = {DecodeResolution::Full, DecodeResolution::Half,
                                           DecodeResolution::Quarter, DecodeResolution::Eighth};
    constexpr int sides[][2] = {{1920, 1080}, {960, 540}, {480, 270}, {240, 135}};
    size_t pos = 4108;
    int frames = 0, pictures = 0;
    while (!matches(pos, "idx1")) {
        Require(frames < 24 && matches(pos, "00dc") && pos + 8 <= avi.size(), "public AVI video chunk");
        const uint32_t size = uint32_t(avi[pos + 4]) | (uint32_t(avi[pos + 5]) << 8) |
                              (uint32_t(avi[pos + 6]) << 16) | (uint32_t(avi[pos + 7]) << 24);
        Require(size >= 36 && size <= 703168 && pos + 8 + size <= avi.size(), "public AVI packet extent");
        const Bytes packet(avi.begin() + ptrdiff_t(pos + 8), avi.begin() + ptrdiff_t(pos + 8 + size));
        Require(packet.size() == size && packet[32] == 0 && packet[33] == 71 &&
                packet[34] == 0 && packet[35] == 120 && packet[96] == 0xff &&
                packet[97] == 0xa3 && packet[98] == 0 && packet[99] == 0,
                "public AVI field anchors");
        Require(status(packet) == DecodeError::None, "public AVI parser admission");
        for (size_t k = 0; k < 4; ++k) {
            auto request = Request();
            request.resolution = levels[k];
            DecodeError error{};
            const auto ticket = decoder.QueueDecode(packet.data(), packet.size(), request, &error);
            Require(ticket && error == DecodeError::None, "public AVI queue");
            Require(decoder.WaitForDecode(ticket).state == DecodeState::Ready, "public AVI ready");
            HostOutput out{};
            Require(decoder.GetHostOutput(ticket, &out) && out.width == sides[k][0] &&
                    out.height == sides[k][1] && out.resolution == levels[k] &&
                    out.precision == 10 && out.plane_count == 3, "public AVI output descriptor");
            for (int c = 0; c < 3; ++c) {
                const auto& plane = out.planes[c];
                Require(plane.samples && reinterpret_cast<uintptr_t>(plane.samples) % 16 == 0 &&
                        plane.width == (c ? sides[k][0] / 2 : sides[k][0]) &&
                        plane.height == sides[k][1] && plane.pitch_bytes >= size_t(plane.width) * 2 &&
                        plane.pitch_bytes % 16 == 0, "public AVI plane geometry");
                for (int y = 0; y < plane.height; ++y) {
                    const auto* row = plane.samples + size_t(y) * (plane.pitch_bytes / 2);
                    for (int x = 0; x < plane.width; ++x)
                        Require(row[x] <= 1023, "public AVI p10 range");
                }
            }
            Require(decoder.ReleaseOutput(ticket), "public AVI release");
            ++pictures;
        }
        ++frames;
        pos += 8 + size + (size & 1);
    }
    Require(frames == 24 && pictures == 96 && pos == 6868704 && avi.size() - pos == 392,
            "public AVI admission counts");
    std::cout << "CPU-HOST-ADMISSION: " << admitted_count
              << " accepted metadata variants pixel-exact against the SDK control; "
              << refused_count << " refusals; " << frames
              << " public AVI packets at 4 stops Ready (" << pictures << " pictures)\n";
}

// Independent flat, affine and detail packets exercise the complete parser and CPU path.
// Use literal table-17 zero bits and the 26-bit end code. Each LL word is
// one below a +4 rounding boundary. For a flat LL the three inverse
// stages give floor((word + bias) / 16) at every active sample.
using DcPacket = hypercine::standalone::AlignedVector<uint8_t>;
// Magnitude one uses table-17 bits 10 followed by sign. Keep all active
// coefficients nonzero, including the first after each run of row padding.
void DetailPayload(DcPacket& b, int width, int height, bool negative) {
    unsigned used = 0;
    const auto put = [&](unsigned value, int bits) {
        while (bits > 0) {
            if (!used) b.push_back(0);
            --bits;
            b.back() |= uint8_t(((value >> bits) & 1u) << (7 - used));
            used = (used + 1) % 8;
        }
    };
    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) put(negative ? 5 : 4, 3);
        put(0, (8 - width % 8) % 8);
    }
    put(0x03114ba3u, 26);
}
DcPacket SyntheticGeometry(int width, int height, bool ramp = false, int detail_level = 0) {
    DcPacket b;
    const auto word = [&](int v) {
        b.push_back(uint8_t(uint16_t(v) >> 8));
        b.push_back(uint8_t(v));
    };
    const auto tag = [&](int t, int v) { word(t); word(v); };
    const auto patch = [&](size_t at, size_t v) {
        Require(v <= 65535 && at + 2 <= b.size(), "test field extent");
        b[at] = uint8_t(v >> 8);
        b[at + 1] = uint8_t(v);
    };
    const auto chunk = [&](int t) {
        tag(t, 0);
        return b.size();
    };
    const auto finish = [&](size_t start) {
        Require((b.size() - start) % 4 == 0, "test chunk alignment");
        const size_t words = (b.size() - start) / 4;
        if (words > 65535 && start >= 4 && b[start - 4] == 0xde && b[start - 3] == 0x00) {
            Require(words <= 0xffffffu, "test sample extent");
            patch(start - 4, uint16_t(-int(0x2200u | (words >> 16))));
            patch(start - 2, words & 0xffffu);
        } else {
            patch(start - 2, words);
        }
    };
    tag(1, 9); tag(2, 3); // group and three channel byte counts
    const auto index = b.size();
    b.resize(index + 12);
    tag(10, 0); tag(11, 1); tag(12, 3); tag(84, 1);
    tag(13, 3); tag(14, 10); tag(15, 2); tag(16, 3);
    tag(20, width); tag(21, height); tag(70, 10); tag(83, 0x2000);
    const auto sample = chunk(-0x2200);
    tag(68, 1);
    constexpr int dc[] = {384, 670, 297}; // wire Y, Cr, Cb
    for (int c = 0; c < 3; ++c) {
        if (c) { tag(1, 3); tag(62, c); }
        const auto channel = b.size();
        int w = width / (c ? 16 : 8), h = height / 8;
        tag(25, 0); tag(26, 3); tag(27, w); tag(28, h);
        for (int t = 29; t <= 33; ++t) tag(t, 0);
        tag(34, 1); tag(35, 16);
        const auto ll = chunk(-0x2000);
        tag(4, 0x0f0f);
        for (int y = 0; y < h; ++y)
            for (int x = 0; x < w; ++x)
                word(16 * dc[c] - 5 + (ramp ? 64 * x + 128 * y : 0));
        if (w * h % 2) word(0);
        tag(4, 0x1b4b);
        finish(ll);

        for (int level = 3; level >= 1; --level, w *= 2, h *= 2) {
            tag(37, level == 1 ? 5 : 3); tag(38, level); tag(39, level);
            tag(40, 4); tag(41, w); tag(42, h);
            tag(43, 0); tag(44, 0); tag(45, 64); tag(46, 0);
            const auto stage = chunk(-0x2100);
            for (int band = 1; band <= 3; ++band) {
                tag(48, band); tag(72, 1); tag(49, w); tag(50, h);
                const bool active = level == detail_level;
                tag(51, 3 * (3 - level) + band); tag(52, 3); tag(53, active ? 8 << band : 1);
                const auto hp = chunk(-0x2000);
                tag(55, 0);
                if (active) {
                    DetailPayload(b, w, h, band == 2);
                } else {
                    b.resize(b.size() + size_t((w + 7) / 8) * h); // one zero bit per pitched position
                    word(0xc452); word(0xe8c0); // 0x03114ba3 << 6
                }
                while (b.size() % 4) b.push_back(0);
                tag(56, 0);
                finish(hp);
            }
            tag(4, 0x0c0c);
            finish(stage);
        }
        const size_t ch_bytes = b.size() - channel;
        patch(index + 4 * c, (ch_bytes >> 16) & 0xffffu);
        patch(index + 4 * c + 2, ch_bytes & 0xffffu);
    }
    tag(24, 0);
    finish(sample);
    return b;
}

size_t CheckFlatGeometry(Decoder& d, int width, int height) {
    const auto packet = SyntheticGeometry(width, height);
    DecodeError e{};
    const auto t = d.QueueDecode(packet.data(), packet.size(), Request(), &e);
    Require(t && e == DecodeError::None && d.WaitForDecode(t).state == DecodeState::Ready,
            "synthetic DC decode " + std::to_string(width) + "x" + std::to_string(height));
    const bool odd = width == 80; // 5 chroma LL words per row, versus 6 at width 96
    const int expected[] = {383, odd ? 297 : 296, odd ? 670 : 669};
    const auto check = [&]() {
        HostOutput out;
        Require(d.GetHostOutput(t, &out) && out.width == width && out.height == height &&
                out.plane_count == 3 && out.precision == 10, "synthetic DC geometry");
        for (int c = 0; c < 3; ++c) {
            const auto& p = out.planes[c];
            Require(p.samples && p.width == (c ? width / 2 : width) && p.height == height &&
                    p.pitch_bytes >= size_t(p.width) * 2 && p.pitch_bytes % 16 == 0, "DC geometry");
            for (int y = 0; y < height; ++y) {
                const auto* row = p.samples + size_t(y) * (p.pitch_bytes / 2);
                for (int x = 0; x < p.width; ++x)
                    if (row[x] != expected[c])
                        throw std::runtime_error("DC mismatch at plane " + std::to_string(c) +
                                                 " x=" + std::to_string(x) + " y=" + std::to_string(y));
            }
        }
    };
    check();
    if (odd && height == 72) {
        // One 16-bit zero fill after all 45 chroma words in each channel.
        std::vector<GpuEntropyBandDescriptor> bands;
        Require(ParseCineFormCpuHostSample(packet.data(), packet.size(), bands, &e), "odd LL parser");
        Require(bands.size() == 30, "DC band count");
        for (const int index : {10, 20}) {
            const auto& ll = bands[index];
            const size_t end = ll.payload_offset + ll.payload_bytes;
            Require(ll.payload_bytes == 90 && ll.channel_offset == 5 && end + 6 <= packet.size() &&
                    !packet[end] && !packet[end + 1], "odd LL payload boundary");
            for (const size_t offset : {end, end + 1, end + 5}) {
                auto bad = packet;
                bad[offset] ^= 1;
                Failure(d, bad.data(), bad.size(), DecodeError::InvalidSample);
                check(); // another ticket still owns these pixels
            }
        }
    }
    Require(d.ReleaseOutput(t), "DC release");
    return size_t(width) * height * 2;
}

void StructuralRejections(Decoder& d, const Bytes& gradient, const Bytes& gradient_pixels,
                          DecodeTicket retained, const Bytes& retained_pixels) {
    // Exact independent-review mutations of the committed 25604-byte gradient packet.
    const std::array<uint8_t, 12> index{0, 0, 0x30, 0xdc, 0, 0, 0x20, 0x98, 0, 0, 0x12, 0x1c};
    Require(gradient.size() == 25604 && std::equal(index.begin(), index.end(), gradient.begin() + 8) &&
            gradient[0] == 0 && gradient[1] == 1 && gradient[2] == 0 && gradient[3] == 9,
            "gradient group/index anchors");
    const auto anchor = [&](size_t offset, uint8_t tag, uint8_t value) {
        Require(gradient[offset] == 0 && gradient[offset + 1] == tag &&
                gradient[offset + 2] == 0 && gradient[offset + 3] == value, "gradient stage anchor");
    };
    anchor(672, 37, 3);
    anchor(676, 38, 3);
    anchor(684, 40, 4);
    anchor(688, 41, 16);
    const auto set_word = [](Bytes& bytes, size_t offset, uint16_t value) {
        bytes[offset] = uint8_t(value >> 8);
        bytes[offset + 1] = uint8_t(value);
    };
    std::string failures;
    const auto reject = [&](const char* name, auto mutate, DecodeError expected = DecodeError::InvalidSample) {
        auto bad = gradient;
        mutate(bad);
        Require(bad != gradient, "mutation must change packet");
        DecodeError error{};
        const auto ticket = d.QueueDecode(bad.data(), bad.size(), Request(), &error);
        try {
            Require(bool(ticket), "no ticket");
            const auto waited = d.WaitForDecode(ticket);
            Require(waited.state == DecodeState::Failed && waited.error == expected && error == expected &&
                    d.PollDecode(ticket).state == DecodeState::Failed,
                    "expected Failed ticket; got state=" + std::to_string(int(waited.state)) +
                    " error=" + std::to_string(int(waited.error)));
            NoOutput(d, ticket);
            DeviceOutput device;
            int sentinel = 0;
            device.plane_count = 3;
            device.planes[0].device_pointer = &sentinel;
            device.native_ready_event = &sentinel;
            Require(!d.GetDeviceOutput(ticket, &device) && !device.plane_count && !device.ticket &&
                    !device.planes[0].device_pointer && !device.native_ready_event, "absent device output is cleared");
        } catch (const std::exception& e) {
            failures += std::string("\n  ") + name + ": " + e.what();
        }
        Require(ticket && d.ReleaseOutput(ticket) && !d.ReleaseOutput(ticket),
                std::string(name) + ": release only once");
        CheckPicture(d, retained, 3, retained_pixels);
    };
    reject("zero channel extents", [](Bytes& bad) { std::fill_n(bad.begin() + 8, 12, 0); });
    reject("first channel extent 0xffffffff", [](Bytes& bad) { std::fill_n(bad.begin() + 8, 4, 0xff); });
    reject("swapped first two channel extents", [](Bytes& bad) {
        std::swap_ranges(bad.begin() + 8, bad.begin() + 12, bad.begin() + 12);
    });
    reject("deepest wavelet type 65535", [&](Bytes& bad) { set_word(bad, 674, 65535); });
    reject("deepest band count zero", [&](Bytes& bad) { set_word(bad, 686, 0); });
    reject("deepest wavelet number zero", [&](Bytes& bad) { set_word(bad, 678, 0); });
    reject("deepest highpass width zero", [&](Bytes& bad) { set_word(bad, 690, 0); });
    reject("optional initial group sample tag", [&](Bytes& bad) { set_word(bad, 0, 0xffff); },
           DecodeError::UnsupportedEncodingMode);
    Require(failures.empty(), "structural rejections:" + failures);
    std::cout << "CPU-HOST-PICTURE: 8/8 reviewed packet mutations failed without output; retained pixels exact\n";

    anchor(680, 39, 3);
    anchor(692, 42, 16);
    anchor(2176, 39, 2);
    anchor(704, 45, 64);
    anchor(748, 54, 32);
    // Same total indexed bytes, individually wrong last two extents.
    reject("compensating second and third extents", [&](Bytes& bad) {
        set_word(bad, 14, 8348);
        set_word(bad, 18, 4632);
    });
    reject("last channel extent too long", [&](Bytes& bad) { set_word(bad, 18, 4640); });
    reject("optional mandatory stage level", [&](Bytes& bad) { set_word(bad, 680, uint16_t(-39)); });
    reject("duplicate stage width and missing height", [&](Bytes& bad) { set_word(bad, 692, 41); });
    reject("contradictory stage height", [&](Bytes& bad) { set_word(bad, 694, 17); });
    reject("wrong middle stage level", [&](Bytes& bad) { set_word(bad, 2178, 3); });
    // Replace the required stage width by a second, syntactically valid stage
    // marker in its original slot, before any declarations have been read.
    reject("missing stage width", [&](Bytes& bad) {
        std::rotate(bad.begin() + 672, bad.begin() + 688, bad.begin() + 692);
        set_word(bad, 672, 4);
        set_word(bad, 674, 0x0d0d);
    });
    Require(failures.empty(), "additional structural rejections:" + failures);

    auto advisory = gradient;
    set_word(advisory, 706, 7); // Declared LL scale is not the prescale table.
    set_word(advisory, 750, 9); // Declared band scale is not band quantization.
    const auto advisory_ticket = d.QueueDecode(advisory.data(), advisory.size(), Request());
    CheckPicture(d, advisory_ticket, 1, gradient_pixels);
    Require(d.ReleaseOutput(advisory_ticket), "release advisory control");
    CheckPicture(d, retained, 3, retained_pixels);
    std::cout << "CPU-HOST-PICTURE: 7/7 additional structural refusals; advisory scales preserve exact pixels\n";
}
void Rejections(Decoder& d, const Bytes& good, const Bytes& flat) {
    auto r = Request();
    DecodeError e{};
    Require(!d.QueueDecode(good.data(), good.size(), {}, &e) && e == DecodeError::InvalidRequest, "device format on CPU");
    r.orientation = DecodeOrientation::BottomUp;
    Require(!d.QueueDecode(good.data(), good.size(), r, &e) && e == DecodeError::InvalidRequest, "orientation refusal");
    r = Request(); r.range = DecodeRange::ComputerGraphics;
    Require(!d.QueueDecode(good.data(), good.size(), r, &e) && e == DecodeError::InvalidRequest, "range refusal");
    Failure(d, nullptr, 0, DecodeError::InvalidSample);
    Failure(d, good.data(), 32u * 1024 * 1024 + 1, DecodeError::SampleTooLarge);
    Failure(d, good.data(), good.size() - 1, DecodeError::InvalidSample);
    const std::array<uint8_t, 4> prescale{0, 83, 0x20, 0};
    const auto tag83 = std::search(good.begin(), good.begin() + 100, prescale.begin(), prescale.end());
    Require(tag83 != good.begin() + 100, "prescale mutation anchor");
    auto bad = good;
    bad[size_t(tag83 - good.begin()) + 2] = 0;
    Failure(d, bad.data(), bad.size(), DecodeError::UnsupportedEncodingMode);
    const std::array<uint8_t, 4> flags{0, 68, 0, 1};
    const auto flag = std::search(good.begin(), good.begin() + 100, flags.begin(), flags.end());
    Require(flag != good.begin() + 100, "progressive mutation anchor");
    bad = good;
    bad[size_t(flag - good.begin()) + 3] = 0;
    Failure(d, bad.data(), bad.size(), DecodeError::UnsupportedEncodingMode);
    std::vector<GpuEntropyBandDescriptor> bands;
    Require(ParseCineFormCpuHostSample(good.data(), good.size(), bands, &e), "negative-control parser");
    bad = good;
    bad[bands[0].payload_offset + bands[0].payload_bytes + 3] ^= 1;
    Failure(d, bad.data(), bad.size(), DecodeError::InvalidSample);
    const auto header_start = good.begin() + ptrdiff_t(bands[0].payload_offset + bands[0].payload_bytes + 4);
    const auto header_end = good.begin() + ptrdiff_t(bands[1].payload_offset);
    const std::array<uint8_t, 4> coding{0, 72, 0, 1};
    const auto codebook = std::search(header_start, header_end, coding.begin(), coding.end());
    Require(codebook != header_end, "codebook mutation anchor");
    bad = good;
    bad[size_t(codebook - good.begin()) + 3] = 2;
    Failure(d, bad.data(), bad.size(), DecodeError::UnsupportedEncodingMode);
    const size_t first_hp = bands[1].payload_offset;
    const std::array<uint8_t, 4> quant{0, 53, 0, 2};
    const auto q = std::search(good.begin() + ptrdiff_t(first_hp - 40), good.begin() + ptrdiff_t(first_hp),
                               quant.begin(), quant.end());
    Require(q != good.begin() + ptrdiff_t(first_hp), "quantization mutation anchor");
    bad = good;
    bad[size_t(q - good.begin()) + 2] = bad[size_t(q - good.begin()) + 3] = 0xff;
    Require(ParseCineFormCpuHostSample(bad.data(), bad.size(), bands, &e), "overflow control must pass framing");
    Failure(d, bad.data(), bad.size(), DecodeError::InvalidSample);
    const std::array<uint8_t, 2> level_extent{0xdf, 0x00}; // optional signed tag -0x2100
    const auto level = std::search(header_start, header_end, level_extent.begin(), level_extent.end());
    Require(level != header_end, "level extent mutation anchor");
    bad = good;
    bad[size_t(level - good.begin()) + 3] ^= 1;
    Failure(d, bad.data(), bad.size(), DecodeError::InvalidSample);
    bad = good;
    const auto& last = bands.back(); // Fail in the last channel; no partial output.
    std::fill_n(bad.begin() + ptrdiff_t(last.payload_offset), last.payload_bytes, 0);
    Require(ParseCineFormCpuHostSample(bad.data(), bad.size(), bands, &e), "VLC failure must pass framing");
    Failure(d, bad.data(), bad.size(), DecodeError::InvalidSample);
    Require(ParseCineFormCpuHostSample(flat.data(), flat.size(), bands, &e), "padding-control parser");
    bad = flat;
    const auto& band = bands[1];
    const size_t end = band.payload_offset + band.payload_bytes - 1;
    Require(!(bad[end] & 1), "zero padding mutation anchor");
    bad[end] |= 1;
    Failure(d, bad.data(), bad.size(), DecodeError::InvalidSample);
}
constexpr DecodeResolution reduced_levels[] = {DecodeResolution::Half, DecodeResolution::Quarter,
                                                DecodeResolution::Eighth};
template <class Expected>
size_t CheckNativeOutput(Decoder& decoder, DecodeTicket t, DecodeResolution resolution,
                         int width, int height, Expected expected) {
    HostOutput out;
    Require(t && decoder.WaitForDecode(t).state == DecodeState::Ready && decoder.GetHostOutput(t, &out) &&
            out.plane_count == 3 && out.precision == 10 && out.width == width && out.height == height &&
            out.resolution == resolution && out.ticket.owner == t.owner && out.ticket.value == t.value,
            "native output descriptor");
    size_t count = 0;
    for (int plane = 0; plane < 3; ++plane) {
        const auto& p = out.planes[plane];
        const int active = plane == 0 ? width : width / 2;
        const size_t pitch = (size_t(active) * 2 + 15) / 16 * 16;
        Require(p.samples && reinterpret_cast<uintptr_t>(p.samples) % 16 == 0 && p.pitch_bytes == pitch &&
                p.width == active && p.height == height, "native 4:2:2 plane geometry/alignment: width=" +
                std::to_string(active) + " pitch=" + std::to_string(p.pitch_bytes) + " expected=" + std::to_string(pitch));
        for (int y = 0; y < height; ++y) {
            const auto* row = p.samples + size_t(y) * (p.pitch_bytes / 2);
            for (int x = 0; x < active; ++x) {
                if (row[x] != expected(plane, x, y))
                    throw std::runtime_error("native exact pixel mismatch: resolution=" + std::to_string(int(resolution)) +
                                             " plane=" + std::to_string(plane) + " x=" + std::to_string(x) +
                                             " y=" + std::to_string(y));
                ++count;
            }
        }
    }
    DeviceOutput device;
    Require(!decoder.GetDeviceOutput(t, &device) && device.plane_count == 0, "CPU has no device view");
    return count;
}
template <class Expected>
size_t CheckReducedOutput(Decoder& decoder, DecodeTicket t, size_t level, int coded_width, int coded_height,
                          Expected expected) {
    return CheckNativeOutput(decoder, t, reduced_levels[level], coded_width >> (level + 1),
                             coded_height >> (level + 1), expected);
}
size_t CheckReducedPixels(Decoder& decoder, DecodeTicket t, size_t level,
                          const std::array<CpuDecodePlane, 3>& oracle) {
    const int extent = int(edge) >> (level + 1);
    for (int ch = 0; ch < 3; ++ch)
        Require(oracle[ch].width == (ch ? extent / 2 : extent) && oracle[ch].height == extent, "oracle extent");
    return CheckReducedOutput(decoder, t, level, edge, edge, [&](int plane, int x, int y) {
        constexpr int packet_channel[] = {0, 2, 1};
        const auto& ref = oracle[packet_channel[plane]];
        const int raw = ref.samples[size_t(y) * ref.stride + x];
        // Clipping negative words to zero makes truncating and floor
        // division equivalent at the public p10 conversion boundary.
        return std::min(1023, std::max(raw, 0) >> (level == 2 ? 4 : 2));
    });
}
void CheckReducedTrace(const CpuDecodeTrace& trace, size_t level) {
    constexpr unsigned entropy[] = {0x7f, 0x0f, 0x01};
    constexpr unsigned inverse[] = {0b110, 0b100, 0};
    for (size_t ch = 0; ch < 3; ++ch)
        Require(trace.entropy[ch] == entropy[level] && trace.inverse[ch] == inverse[level],
                "actual reduced entropy/inverse calls per channel");
}

void CheckReducedGeometry(Decoder& decoder) {
    struct Case { int width, height; bool ramp; };
    constexpr Case cases[] = {
        {80, 64, false}, {80, 72, false}, {96, 64, false}, {96, 72, false},
        {320, 192, false}, {336, 192, false}, {336, 200, false}, {352, 192, false},
        {704, 488, false}, {720, 480, false}, {720, 488, false}, {720, 576, false},
        {336, 200, true},
    };
    std::array<size_t, 3> samples{};
    size_t refusals = 0;
    for (const Case& geometry : cases) {
        const int width = geometry.width, height = geometry.height;
        const bool ramp = geometry.ramp;
        const auto packet = SyntheticGeometry(width, height, ramp);
        std::vector<GpuEntropyBandDescriptor> bands;
        Require(ParseCineFormCpuHostSample(packet.data(), packet.size(), bands, nullptr) && bands.size() == 30,
                "synthetic reduced framing");
        for (size_t level = 0; level < std::size(reduced_levels); ++level) {
            auto r = Request();
            r.resolution = reduced_levels[level];
            CpuDecodedFrame direct;
            CpuDecodeTrace trace;
            Require(ReconstructCpuHostFrame(packet.data(), packet.size(), bands, r.resolution, direct, &trace),
                    "synthetic reduced reconstruction");
            CheckReducedTrace(trace, level);
            DecodeError e{};
            const auto t = decoder.QueueDecode(packet.data(), packet.size(), r, &e);
            Require(t && e == DecodeError::None, "synthetic reduced queue");
            const auto check = [&](DecodeTicket ticket) {
                return CheckReducedOutput(decoder, ticket, level, width, height, [&](int plane, int x, int y) {
                    constexpr int base[] = {384, 297, 670}; // public Y, Cb, Cr
                    const int even = (width / (plane ? 16 : 8)) % 2 == 0 ? 1 : 0;
                    if (!ramp) return base[plane] - even;
                    // Zero details and an affine LL. Each inverse samples a quarter
                    // step either side of the centre, also at both boundaries.
                    // Signed stops at Quarter and Half are 4B + 8x + 16y - 12 - even
                    // and 4B + 4x + 8y - 18 - 2*even, before floor division by 4.
                    if (level == 0) return base[plane] + x + 2 * y - 5;
                    if (level == 1) return base[plane] + 2 * x + 4 * y - 3 - even;
                    return base[plane] + 4 * x + 8 * y - even;
                });
            };
            samples[level] += check(t);
            if (ramp) {
                // In the last channel remove the end code from the first skipped
                // band. The next finer decode needs that body, this one must not.
                constexpr int first_omitted[] = {27, 24, 21};
                const auto& hp = bands[first_omitted[level]];
                const size_t end = hp.payload_offset + hp.payload_bytes;
                Require(hp.payload_bytes && end + 4 <= packet.size(), "skipped band extent");
                auto bad = packet;
                std::fill_n(bad.begin() + ptrdiff_t(hp.payload_offset), hp.payload_bytes, 0);
                Require(bad != packet, "missing end code control");
                auto finer = Request();
                if (level) finer.resolution = reduced_levels[level - 1];
                Failure(decoder, bad.data(), bad.size(), DecodeError::InvalidSample, finer);
                const auto skipped = decoder.QueueDecode(bad.data(), bad.size(), r, &e);
                Require(skipped && e == DecodeError::None, "skipped body isolation");
                check(skipped);
                Require(decoder.ReleaseOutput(skipped), "release skipped body control");

                // Framing remains mandatory even when the body is never read.
                bad = packet;
                bad[end + 3] ^= 1;
                Failure(decoder, bad.data(), bad.size(), DecodeError::InvalidSample, r);
                check(t);
            }
            const size_t words = size_t(width / 16) * (height / 8);
            if (!ramp && words % 2) {
                for (const int index : {10, 20}) {
                    const auto& ll = bands[index];
                    const size_t end = ll.payload_offset + ll.payload_bytes;
                    Require(ll.payload_bytes == 2 * words && ll.channel_offset == 5 && end + 6 <= packet.size() &&
                            !packet[end] && !packet[end + 1], "reduced odd LL payload boundary");
                    for (const size_t offset : {end, end + 1, end + 5}) {
                        auto bad = packet;
                        bad[offset] ^= 1;
                        Failure(decoder, bad.data(), bad.size(), DecodeError::InvalidSample, r);
                        check(t); // another ticket still owns these pixels
                        ++refusals;
                    }
                }
            }
            Require(decoder.ReleaseOutput(t), "synthetic reduced release");
            NoOutput(decoder, t);
        }
    }
    Require(samples == std::array<size_t, 3>{903552, 225888, 56472} && refusals == 54, "reduced geometry coverage");
    std::cout << "CPU-HOST-REDUCED-GEOMETRY: " << std::size(cases) << " synthetic packets, "
              << samples[0] << "/" << samples[1] << "/" << samples[2] << " exact Half/Quarter/Eighth samples, "
              << refusals << " LL framing refusals, 3 skipped body/trailer controls\n";
}
// A constant lowpass and constant signed LH, HL and HH give zero
// predictor slopes. The three detail terms alternate in x, y and both.
// Check the first resolution using those bands and its coarser neighbour.
void CheckPitchedDetails(Decoder& decoder) {
    constexpr int width = 80, height = 72;
    constexpr DecodeResolution levels[] = {DecodeResolution::Full, DecodeResolution::Half,
                                            DecodeResolution::Quarter, DecodeResolution::Eighth};
    std::array<size_t, 4> count{};
    for (int stop = 0; stop < 3; ++stop) {
        const auto packet = SyntheticGeometry(width, height, false, stop + 1);
        for (int shift : {stop, stop + 1}) {
            auto r = Request();
            r.resolution = levels[shift];
            DecodeError e{};
            const auto t = decoder.QueueDecode(packet.data(), packet.size(), r, &e);
            Require(t && e == DecodeError::None, "pitched detail queue");
            count[shift] += CheckNativeOutput(decoder, t, r.resolution, width >> shift, height >> shift,
                [&](int plane, int x, int y) {
                    // Y has even LL width 10 and bias +4. Chroma has width 5 and bias +5.
                    constexpr int dc[] = {383, 297, 670};
                    if (shift != stop) return dc[plane];
                    const int sx = (x & 1) ? -1 : 1, sy = (y & 1) ? -1 : 1;
                    const int detail = 16 * sx - 32 * sy + 64 * sx * sy;
                    return dc[plane] + detail / (stop == 2 ? 16 : 4);
                });
            Require(decoder.ReleaseOutput(t), "pitched detail release");
        }
    }
    Require(count == std::array<size_t, 4>{11520, 5760, 1440, 180}, "pitched detail coverage");
    std::cout << "CPU-HOST-PITCHED-DETAIL: 3 packets, 6 pictures, 18900 exact active samples\n";
}
// A one-word change across an Eighth rounding boundary need not survive
// even the first inverse. Compare every output to a closed-form pattern.
size_t CheckEighthPair(Decoder& decoder, int width, int channel, bool sloped) {
    constexpr int height = 72;
    const int w = width / 16, cx = w / 2;
    const bool odd = w % 2 != 0;
    const int delta = odd ? -1 : 1;
    const int target = 3 - channel; // wire Cr/Cb to public Cb/Cr
    const int dc[] = {383, odd ? 297 : 296, odd ? 670 : 669};

    auto first = SyntheticGeometry(width, height);
    std::vector<GpuEntropyBandDescriptor> bands;
    Require(ParseCineFormCpuHostSample(first.data(), first.size(), bands, nullptr) && bands.size() == 30,
            "Eighth pair framing");
    const auto& ll = bands[10 * channel];
    Require(ll.channel == channel && ll.subband == 0 && ll.width == w && ll.height == 9 &&
            ll.channel_offset == (odd ? 5 : 4) && ll.payload_bytes == size_t(w) * 9 * 2 &&
            ll.payload_offset <= first.size() && ll.payload_bytes <= first.size() - ll.payload_offset,
            "Eighth pair tight LL");
    // After bias the two centres are 16B-1 and 16B (reversed for odd
    // widths). Only the low byte of each big-endian word needs changing.
    const size_t at = ll.payload_offset + 2 * (4 * w + cx) + 1;
    const size_t above = at - 2 * w;
    Require(first[at] == first[above] && first[at] >= 6 && first[at] <= 249, "Eighth pair low byte");
    if (sloped) first[above] = uint8_t(first[above] + 6 * delta);
    auto second = first;
    second[at] = uint8_t(second[at] + delta);

    constexpr DecodeResolution levels[] = {DecodeResolution::Full, DecodeResolution::Half,
                                            DecodeResolution::Quarter, DecodeResolution::Eighth};
    size_t count = 0;
    for (int shift = 0; shift < 4; ++shift) {
        auto r = Request();
        r.resolution = levels[shift];
        const int span = 8 >> shift;
        for (bool changed : {false, true}) {
            const auto& packet = changed ? second : first;
            DecodeError e{};
            const auto t = decoder.QueueDecode(packet.data(), packet.size(), r, &e);
            Require(t && e == DecodeError::None, "Eighth pair queue");
            count += CheckNativeOutput(decoder, t, r.resolution, width >> shift, height >> shift,
                [&](int plane, int x, int y) {
                    if (plane != target || x / span != cx) return dc[plane];
                    if (span == 1) return dc[plane] + ((sloped && y == 3) || (changed && y == 4) ? delta : 0);
                    if (!sloped) return dc[plane] + (changed && y / span == 4 ? delta : 0);
                    // A slope of +/-6 predicts opposite unit offsets. After
                    // floor division by two both centres give the same pair.
                    // Quarter rows 5..8 differ from DC by one. The remaining
                    // inverses simply replicate this small step.
                    const int row = 2 * y / span;
                    return dc[plane] + (row >= 5 && row <= 8 ? delta : 0);
                });
            Require(decoder.ReleaseOutput(t), "Eighth pair release");
            NoOutput(decoder, t);
        }
    }
    return count;
}
// Independent exact-double 1D zero-detail 2-6 inverse (shares zero math with
// src/cpu/decode_cpu.cpp). Used to cross-check asymmetric H/V ramps, isolated
// chroma impulses, and active p10 clamping boundaries across all four stops.
struct RefPlane {
    int width = 0, height = 0;
    std::vector<int16_t> samples;
    int16_t At(int x, int y) const { return samples[size_t(y) * size_t(width) + size_t(x)]; }
};
RefPlane RefExpand1D(const RefPlane& low, bool horizontal, bool prescale) {
    RefPlane dst{horizontal ? 2 * low.width : low.width,
                 horizontal ? low.height : 2 * low.height, {}};
    dst.samples.resize(size_t(dst.width) * size_t(dst.height));
    const int count = horizontal ? low.width : low.height;
    for (int y = 0; y < dst.height; ++y) {
        for (int x = 0; x < dst.width; ++x) {
            const int i = horizontal ? x : y, k = i / 2, sign = (i & 1) ? -1 : 1;
            const auto at = [&](int p) -> int { return horizontal ? low.At(p, y) : low.At(x, p); };
            int delta = 0;
            if (k == 0) delta = 3 * at(0) - 4 * at(1) + at(2);
            else if (k == count - 1) delta = -3 * at(k) + 4 * at(k - 1) - at(k - 2);
            else delta = at(k - 1) - at(k + 1);
            const double pred = std::floor(at(k) + 0.5 + sign * delta / 8.0);
            const int code = int(std::floor(pred * (prescale ? 2.0 : 0.5)));
            Require(code >= -32768 && code <= 32767, "ref inverse range");
            dst.samples[size_t(y) * size_t(dst.width) + size_t(x)] = int16_t(code);
        }
    }
    return dst;
}
std::array<std::array<RefPlane, 3>, 4> BuildRefPyramid(const std::array<RefPlane, 3>& ll_wire) {
    // Public order [0]=Y, [1]=Cb(wire 2), [2]=Cr(wire 1); levels [0]=Full..[3]=Eighth.
    std::array<std::array<RefPlane, 3>, 4> pyr;
    for (int ch = 0; ch < 3; ++ch) {
        const int pub = ch == 0 ? 0 : 3 - ch;
        pyr[3][pub] = ll_wire[ch];
        for (int lvl = 2; lvl >= 0; --lvl) {
            const bool prescale = (lvl == 1);
            const auto vert = RefExpand1D(pyr[lvl + 1][pub], false, false);
            pyr[lvl][pub] = RefExpand1D(vert, true, prescale);
        }
    }
    return pyr;
}
void WriteRawLlWords(DcPacket& packet, const GpuEntropyBandDescriptor& ll,
                     const RefPlane& raw_words) {
    Require(raw_words.width == ll.width && raw_words.height == ll.height &&
            ll.payload_bytes == size_t(ll.width) * size_t(ll.height) * 2 &&
            ll.payload_offset + ll.payload_bytes <= packet.size(), "raw LL write bounds");
    for (int y = 0; y < ll.height; ++y) {
        for (int x = 0; x < ll.width; ++x) {
            const uint16_t u = static_cast<uint16_t>(raw_words.At(x, y));
            const size_t at = ll.payload_offset + 2 * (size_t(y) * size_t(ll.width) + size_t(x));
            packet[at] = uint8_t(u >> 8);
            packet[at + 1] = uint8_t(u & 0xffu);
        }
    }
}
void CheckPaddingZero(const HostOutput& out) {
    for (int p = 0; p < 3; ++p) {
        const auto& pl = out.planes[p];
        const size_t pitch_samples = pl.pitch_bytes / 2;
        for (int y = 0; y < pl.height; ++y) {
            const auto* row = pl.samples + size_t(y) * pitch_samples;
            for (size_t x = size_t(pl.width); x < pitch_samples; ++x)
                Require(row[x] == 0, "trailing row padding must be zero");
        }
    }
}
// D1: Asymmetric axis-aligned ramps (H-only Y, V-only Cr, diagonal Cb) and
// isolated single-sample Cb/Cr impulses across both odd (80x72) and even (96x72)
// chroma LL widths at all four resolutions, plus zero cross-plane leakage and
// trailing row-padding zero checks.
void CheckReducedAsymmetricRampsAndImpulses(Decoder& decoder) {
    constexpr DecodeResolution levels[] = {DecodeResolution::Full, DecodeResolution::Half,
                                            DecodeResolution::Quarter, DecodeResolution::Eighth};
    constexpr int shift_div[] = {1, 4, 4, 16};
    size_t checked_samples = 0;
    for (int width : {80, 96}) {
        constexpr int height = 72;
        auto base_pkt = SyntheticGeometry(width, height);
        std::vector<GpuEntropyBandDescriptor> bands;
        Require(ParseCineFormCpuHostSample(base_pkt.data(), base_pkt.size(), bands, nullptr) &&
                bands.size() == 30, "asym ramp parse");
        std::array<RefPlane, 3> raw_base, biased_base;
        for (int ch = 0; ch < 3; ++ch) {
            const int w = width / (ch ? 16 : 8), h = height / 8;
            const int bias = CpuHostLowpassBias(w);
            raw_base[ch] = {w, h, std::vector<int16_t>(size_t(w) * size_t(h))};
            biased_base[ch] = {w, h, std::vector<int16_t>(size_t(w) * size_t(h))};
            for (int y = 0; y < h; ++y) {
                for (int x = 0; x < w; ++x) {
                    // Distinct orientation & range per channel exposes swaps or transposes.
                    const int dc = ch == 0 ? (100 + 8 * x)             // Y: horizontal only
                                 : ch == 1 ? (700 - 16 * y)            // Cr: vertical only
                                           : (200 + 4 * x + 16 * y);   // Cb: diagonal
                    const int raw = 16 * dc - 5;
                    raw_base[ch].samples[size_t(y) * size_t(w) + size_t(x)] = int16_t(raw);
                    biased_base[ch].samples[size_t(y) * size_t(w) + size_t(x)] =
                        int16_t(std::min(32767, raw + bias));
                }
            }
            WriteRawLlWords(base_pkt, bands[size_t(ch) * 10], raw_base[ch]);
        }
        auto imp_pkt = base_pkt;
        auto biased_imp = biased_base;
        auto raw_imp = raw_base;
        // Isolated Cb (wire 2) impulse (+192) at (2, 4) and Cr (wire 1) impulse (-192) at (3, 2).
        const int cw = width / 16;
        raw_imp[2].samples[size_t(4) * size_t(cw) + 2] = int16_t(raw_imp[2].At(2, 4) + 192);
        biased_imp[2].samples[size_t(4) * size_t(cw) + 2] =
            int16_t(std::min(32767, raw_imp[2].At(2, 4) + CpuHostLowpassBias(cw)));
        raw_imp[1].samples[size_t(2) * size_t(cw) + 3] = int16_t(raw_imp[1].At(3, 2) - 192);
        biased_imp[1].samples[size_t(2) * size_t(cw) + 3] =
            int16_t(std::min(32767, raw_imp[1].At(3, 2) + CpuHostLowpassBias(cw)));
        WriteRawLlWords(imp_pkt, bands[20], raw_imp[2]);
        WriteRawLlWords(imp_pkt, bands[10], raw_imp[1]);

        const auto pyr_base = BuildRefPyramid(biased_base);
        const auto pyr_imp = BuildRefPyramid(biased_imp);
        for (int lvl = 0; lvl < 4; ++lvl) {
            auto r = Request();
            r.resolution = levels[lvl];
            std::array<std::vector<uint16_t>, 3> saved_base;
            for (bool with_imp : {false, true}) {
                const auto& pkt = with_imp ? imp_pkt : base_pkt;
                const auto& pyr = with_imp ? pyr_imp : pyr_base;
                DecodeError e{};
                const auto t = decoder.QueueDecode(pkt.data(), pkt.size(), r, &e);
                Require(t && e == DecodeError::None, "asym ramp queue");
                checked_samples += CheckNativeOutput(decoder, t, r.resolution, width >> lvl, height >> lvl,
                    [&](int plane, int x, int y) {
                        const int v = pyr[lvl][plane].At(x, y);
                        const int d = shift_div[lvl];
                        const int scaled = v <= 0 ? 0 : (v / d);
                        return std::min(1023, scaled);
                    });
                HostOutput out{};
                Require(decoder.GetHostOutput(t, &out), "asym ramp host output");
                CheckPaddingZero(out);
                if (!with_imp) {
                    for (int p = 0; p < 3; ++p)
                        saved_base[p].assign(out.planes[p].samples,
                                             out.planes[p].samples + out.planes[p].height * (out.planes[p].pitch_bytes / 2));
                } else {
                    // Zero cross-plane leakage: luma is identical; Cb and Cr actually change.
                    const auto& yp = out.planes[0];
                    Require(std::equal(saved_base[0].begin(), saved_base[0].end(), yp.samples),
                            "chroma impulse leaked into luma");
                    for (int p : {1, 2}) {
                        const auto& cp = out.planes[p];
                        Require(!std::equal(saved_base[p].begin(), saved_base[p].end(), cp.samples),
                                "chroma impulse must change its own plane");
                    }
                }
                Require(decoder.ReleaseOutput(t), "asym ramp release");
            }
        }
    }
    std::cout << "CPU-HOST-ASYM-RAMP-IMPULSE: 4 packets (80x72 & 96x72), 32 pictures, "
              << checked_samples << " exact active samples, padding=0, zero leakage\n";
}

// D1: Active 10-bit clamping boundaries (0 and 1023, negative intermediate and
// overflow clamping, odd-width unsigned 0x8000 saturation vs even-width signed
// -32768) verified at all four resolutions with non-vacuity checks.
void CheckReducedActiveP10Clamping(Decoder& decoder) {
    constexpr int width = 80, height = 72;
    auto pkt = SyntheticGeometry(width, height);
    std::vector<GpuEntropyBandDescriptor> bands;
    Require(ParseCineFormCpuHostSample(pkt.data(), pkt.size(), bands, nullptr) &&
            bands.size() == 30, "clamp parse");
    std::array<RefPlane, 3> raw_ll, biased_ll;
    for (int ch = 0; ch < 3; ++ch) {
        const int w = width / (ch ? 16 : 8), h = height / 8;
        const bool odd = (w & 1) != 0;
        const int bias = CpuHostLowpassBias(w);
        raw_ll[ch] = {w, h, std::vector<int16_t>(size_t(w) * size_t(h))};
        biased_ll[ch] = {w, h, std::vector<int16_t>(size_t(w) * size_t(h))};
        for (int y = 0; y < h; ++y) {
            for (int x = 0; x < w; ++x) {
                int raw = 0;
                if (ch == 0) {
                    // Even LL width (10): 0x8000 is signed -32768 -> clamped 0.
                    if (y == 0) raw = -32768;
                    else if (y == 1) raw = -160;
                    else if (y == 2) raw = -5;           // +4 = -1 -> clamped 0
                    else if (y == 3) raw = -4;           // +4 = 0
                    else if (y == 4) raw = 16 * 512 - 4;
                    else if (y == 5) raw = 16 * 1023 - 4;
                    else raw = 16 * 1080 - 4;            // over-1023 -> clamped 1023
                } else if (ch == 1) {
                    // Odd LL width (5): 0x8000 is unsigned 32768 -> saturated 32767 -> clamped 1023.
                    raw = y <= 2 ? 0 : y == 3 ? 16 * 1023 - 5 : y == 4 ? 16 * 1200 : -32768;
                } else {
                    raw = y <= 2 ? 0 : y == 3 ? 16 * 512 - 5 : -1; // 0xffff -> unsigned 65535 -> 32767
                }
                raw_ll[ch].samples[size_t(y) * size_t(w) + size_t(x)] = static_cast<int16_t>(uint16_t(raw));
                const int decoded = (odd || int16_t(raw) >= 0) ? int(uint16_t(raw)) : int(int16_t(raw));
                biased_ll[ch].samples[size_t(y) * size_t(w) + size_t(x)] =
                    static_cast<int16_t>(std::min(32767, decoded + bias));
            }
        }
        WriteRawLlWords(pkt, bands[size_t(ch) * 10], raw_ll[ch]);
    }
    const auto pyr = BuildRefPyramid(biased_ll);
    constexpr DecodeResolution levels[] = {DecodeResolution::Full, DecodeResolution::Half,
                                            DecodeResolution::Quarter, DecodeResolution::Eighth};
    constexpr int shift_div[] = {1, 4, 4, 16};
    size_t checked_samples = 0;
    for (int lvl = 0; lvl < 4; ++lvl) {
        auto r = Request();
        r.resolution = levels[lvl];
        DecodeError e{};
        const auto t = decoder.QueueDecode(pkt.data(), pkt.size(), r, &e);
        Require(t && e == DecodeError::None, "clamp queue");
        std::array<bool, 3> hit0{}, hit1023{};
        checked_samples += CheckNativeOutput(decoder, t, r.resolution, width >> lvl, height >> lvl,
            [&](int plane, int x, int y) {
                const int v = pyr[lvl][plane].At(x, y);
                const int scaled = v <= 0 ? 0 : (v / shift_div[lvl]);
                const int want = std::min(1023, scaled);
                if (want == 0) hit0[plane] = true;
                if (want == 1023) hit1023[plane] = true;
                return want;
            });
        for (int p = 0; p < 3; ++p)
            Require(hit0[p] && hit1023[p], "clamp non-vacuity: both 0 and 1023 must appear");
        HostOutput out{};
        Require(decoder.GetHostOutput(t, &out), "clamp host output");
        CheckPaddingZero(out);
        Require(decoder.ReleaseOutput(t), "clamp release");
    }
    std::cout << "CPU-HOST-P10-CLAMP: 80x72, 4 stops, " << checked_samples
              << " exact active samples, 0/1023 extremes hit on all planes\n";
}

// D1/D2: Maximum contract ceiling (1920x1088) acceptance & refusal guards plus
// exhaustive skipped-band isolation (ALL 9/18/27 omitted bands poisoned for the
// public API and payload_offset=SIZE_MAX for the direct worker, plus per-band
// trailer corruption failing closed even at reduced resolution).
void CheckContractBoundsAndExhaustiveSkippedBands(const Bytes& real_gradient) {
    DecoderConfig max_cfg;
    max_cfg.backend = DecodeBackend::CpuHost;
    max_cfg.maximum_width = CpuHostMaximumWidth;
    max_cfg.maximum_height = CpuHostMaximumHeight;
    max_cfg.slot_count = 1;
    Decoder max_dec(max_cfg);
    Require(max_dec.Initialize() == DecodeError::None, "max ceiling init");
    const auto base_cap = max_dec.MemoryStats().pageable_capacity_bytes;

    const auto hd1088 = SyntheticGeometry(CpuHostMaximumWidth, CpuHostMaximumHeight);
    std::vector<GpuEntropyBandDescriptor> hd_bands;
    Require(ParseCineFormCpuHostSample(hd1088.data(), hd1088.size(), hd_bands, nullptr) &&
            hd_bands.size() == 30, "1920x1088 parse");
    constexpr DecodeResolution all_levels[] = {DecodeResolution::Full, DecodeResolution::Half,
                                               DecodeResolution::Quarter, DecodeResolution::Eighth};
    for (int lvl = 0; lvl < 4; ++lvl) {
        auto r = Request();
        r.resolution = all_levels[lvl];
        auto copy = hd1088;
        DecodeError e{};
        const auto t = max_dec.QueueDecode(copy.data(), copy.size(), r, &e);
        std::fill(copy.begin(), copy.end(), uint8_t(0xAA));
        Require(t && e == DecodeError::None, "1920x1088 queue");
        CheckNativeOutput(max_dec, t, r.resolution,
                          CpuHostMaximumWidth >> lvl, CpuHostMaximumHeight >> lvl,
                          [](int plane, int, int) {
                              constexpr int dc[] = {383, 296, 669}; // 1920/16 = 120 (even)
                              return dc[plane];
                          });
        Require(max_dec.ReleaseOutput(t), "1920x1088 release");
        Require(max_dec.MemoryStats().pageable_capacity_bytes == base_cap,
                "1920x1088 capacity returned to base");
    }
    // Coded-frame height 1088 must be refused when maximum_height is 1080 even at Eighth.
    DecoderConfig short_cfg = max_cfg;
    short_cfg.maximum_height = 1080;
    Decoder short_dec(short_cfg);
    Require(short_dec.Initialize() == DecodeError::None, "short ceiling init");
    for (const auto res : reduced_levels) {
        auto r = Request();
        r.resolution = res;
        Failure(short_dec, hd1088.data(), hd1088.size(), DecodeError::InvalidSample, r);
        Failure(max_dec, hd1088.data(), 32u * 1024 * 1024 + 1, DecodeError::SampleTooLarge, r);
    }

    // Exhaustive skipped-band proof on BOTH 1920x1088 synthetic and real 128x128 gradient.
    size_t trailer_refusals = 0;
    const auto check_packet = [&](const uint8_t* data, size_t size, const char* label) {
        std::vector<GpuEntropyBandDescriptor> bands;
        Require(ParseCineFormCpuHostSample(data, size, bands, nullptr) && bands.size() == 30, label);
        constexpr int first_omitted[] = {7, 4, 1};
        for (size_t ridx = 0; ridx < 3; ++ridx) {
            auto r = Request();
            r.resolution = reduced_levels[ridx];
            CpuDecodedFrame ref_frame;
            CpuDecodeTrace trace;
            Require(ReconstructCpuHostFrame(data, size, bands, r.resolution, ref_frame, &trace), label);
            CheckReducedTrace(trace, ridx);

            // Poison ALL omitted entropy payloads simultaneously (9 / 18 / 27 bands)
            // while preserving exact chunk sizes and trailers.
            std::vector<uint8_t> poisoned(data, data + size);
            auto unreachable = bands;
            for (int ch = 0; ch < 3; ++ch) {
                for (int sb = first_omitted[ridx]; sb < 10; ++sb) {
                    const auto& b = bands[size_t(ch) * 10 + size_t(sb)];
                    std::fill_n(poisoned.begin() + ptrdiff_t(b.payload_offset),
                                b.payload_bytes, uint8_t(0xFF));
                    unreachable[size_t(ch) * 10 + size_t(sb)].payload_offset = std::numeric_limits<size_t>::max();
                    unreachable[size_t(ch) * 10 + size_t(sb)].payload_bytes = 0;
                }
            }
            CpuDecodedFrame worker_out;
            Require(ReconstructCpuHostFrame(data, size, unreachable, r.resolution, worker_out),
                    "worker must never read omitted descriptors");
            for (int p = 0; p < 3; ++p)
                Require(worker_out.planes[p].samples == ref_frame.planes[p].samples,
                        "unreachable omitted band output parity");
            auto finer = Request();
            if (ridx) finer.resolution = reduced_levels[ridx - 1];
            Require(!ReconstructCpuHostFrame(data, size, unreachable, finer.resolution, worker_out),
                    "finer stop must fail when omitted descriptors are unreachable");
            Failure(max_dec, poisoned.data(), poisoned.size(), DecodeError::InvalidSample, finer);

            DecodeError e{};
            const auto t = max_dec.QueueDecode(poisoned.data(), poisoned.size(), r, &e);
            Require(t && e == DecodeError::None && max_dec.WaitForDecode(t).state == DecodeState::Ready,
                    "public reduced decode must skip ALL omitted entropy payloads");
            HostOutput out{};
            Require(max_dec.GetHostOutput(t, &out), "poisoned reduced host view");
            for (int p = 0; p < 3; ++p) {
                const auto& dst = out.planes[p];
                const auto& ref = ref_frame.planes[p];
                Require(dst.width == ref.width && dst.height == ref.height &&
                        dst.pitch_bytes == ref.stride * 2 &&
                        std::equal(ref.samples.begin(), ref.samples.end(), dst.samples),
                        "poisoned reduced output mismatch");
            }
            Require(max_dec.ReleaseOutput(t), "poisoned reduced release");

            // Flip 1 bit in the trailer of EVERY omitted band: framing must still fail closed.
            for (int ch = 0; ch < 3; ++ch) {
                for (int sb = first_omitted[ridx]; sb < 10; ++sb) {
                    const auto& b = bands[size_t(ch) * 10 + size_t(sb)];
                    std::vector<uint8_t> bad_trailer(data, data + size);
                    bad_trailer[b.payload_offset + b.payload_bytes + 3] ^= 1;
                    Failure(max_dec, bad_trailer.data(), bad_trailer.size(), DecodeError::InvalidSample, r);
                    ++trailer_refusals;
                }
            }
        }
    };
    check_packet(hd1088.data(), hd1088.size(), "1920x1088 exhaustive skip");
    check_packet(real_gradient.data(), real_gradient.size(), "128x128 gradient exhaustive skip");
    Require(trailer_refusals == 108, "expected 2 * (9 + 18 + 27) trailer refusals");
    std::cout << "CPU-HOST-CEILING-AND-SKIP: 1920x1088 accepted at 4 stops, coded-height & 32MiB+1 enforced, "
              << "9/18/27 omitted entropy bands isolated on synthetic+gradient, "
              << trailer_refusals << " omitted-band trailer refusals\n";
}

int RunReduced() {
    DecoderConfig c;
    c.backend = DecodeBackend::CpuHost;
    c.slot_count = 2;
    Decoder decoder(c);
    Require(decoder.Initialize() == DecodeError::None && decoder.Capabilities().host_reduced_resolution &&
            !Decoder().Capabilities().host_reduced_resolution, "reduced CPU capability and setup");
    size_t primary = 0, replay = 0;
    // An independent Full p10 flat capture also pins the public code-value
    // scale: a spatially constant input must not get brighter at Eighth.
    const auto flat = Read(fixtures / "windows-oracle" / "flat.sdk-p10", edge * edge * 4);
    Require(flat.size() == edge * edge * 4, "flat full capture extent");
    CheckReducedGeometry(decoder);
    CheckPitchedDetails(decoder);
    CheckReducedAsymmetricRampsAndImpulses(decoder);
    CheckReducedActiveP10Clamping(decoder);
    CheckContractBoundsAndExhaustiveSkippedBands(Packet(1));
    size_t pair_samples = 0;
    for (int width : {80, 96})
        for (int channel : {1, 2})
            for (bool sloped : {false, true})
                pair_samples += CheckEighthPair(decoder, width, channel, sloped);
    Require(pair_samples == 269280, "Eighth pair coverage");
    std::cout << "CPU-HOST-EIGHTH: 4 Eighth-only pairs, 4 flat controls, 64 pictures, " << pair_samples
              << " exact active samples\n";
    for (size_t i = 0; i < std::size(names); ++i) {
        const auto packet = Packet(i);
        ReducedOracle oracle;
        CheckStages(packet, i, &oracle);
        std::vector<GpuEntropyBandDescriptor> bands;
        Require(ParseCineFormCpuHostSample(packet.data(), packet.size(), bands, nullptr) && bands.size() == 30,
                "reduced parser must index all 30 descriptors");
        for (size_t level = 0; level < std::size(reduced_levels); ++level) {
            auto r = Request();
            r.resolution = reduced_levels[level];
            CpuDecodedFrame direct;
            CpuDecodeTrace trace;
            Require(ReconstructCpuHostFrame(packet.data(), packet.size(), bands, r.resolution, direct, &trace),
                    "native reduced reconstruction with trace");
            CheckReducedTrace(trace, level);
            // Make omitted bands unavailable *to the worker*, leaving the
            // packet and its parsed framing unchanged. No valid skip can read
            // one of these payloads or fall back to Full reconstruction.
            auto omitted = bands;
            const size_t first_skipped[] = {7, 4, 1};
            for (size_t ch = 0; ch < 3; ++ch)
                for (size_t sb = first_skipped[level]; sb < 10; ++sb)
                    omitted[ch * 10 + sb].payload_bytes = 0;
            CpuDecodedFrame skipped;
            Require(ReconstructCpuHostFrame(packet.data(), packet.size(), omitted, r.resolution, skipped),
                    "omitted payloads must not be required by the worker");
            for (size_t plane = 0; plane < 3; ++plane)
                Require(skipped.planes[plane].samples == direct.planes[plane].samples, "omitted payload isolation");
            Require(!ReconstructCpuHostFrame(packet.data(), packet.size(), omitted, DecodeResolution::Full, skipped),
                    "omission control must distinguish full reconstruction");

            DecodeError e{};
            auto caller_buffer = packet;
            const auto t = decoder.QueueDecode(caller_buffer.data(), caller_buffer.size(), r, &e);
            Require(t && e == DecodeError::None, "reduced queue");
            std::fill(caller_buffer.begin(), caller_buffer.end(), 0);
            primary += CheckReducedPixels(decoder, t, level, oracle[level]);
            if (i == 0) {
                HostOutput view;
                Require(decoder.GetHostOutput(t, &view), "flat reduced view");
                constexpr size_t full_plane_start[] = {0, 2 * edge * edge, 3 * edge * edge};
                for (size_t plane = 0; plane < view.planes.size(); ++plane) {
                    const size_t start = full_plane_start[plane];
                    const unsigned code = flat[start] | (unsigned(flat[start + 1]) << 8);
                    const auto& p = view.planes[plane];
                    for (int y = 0; y < p.height; ++y)
                        for (int x = 0; x < p.width; ++x)
                            Require(p.samples[size_t(y) * (p.pitch_bytes / 2) + x] == code, "flat reduced DC p10 scale");
                }
            }
            Failure(decoder, packet.data(), packet.size() - 1, DecodeError::InvalidSample, r);
            const auto again = decoder.QueueDecode(packet.data(), packet.size(), r, &e);
            Require(again && e == DecodeError::None, "reduced replay queue");
            replay += CheckReducedPixels(decoder, again, level, oracle[level]);
            CheckReducedPixels(decoder, t, level, oracle[level]); // unaffected by failure and later queue
            Require(decoder.ReleaseOutput(t) && decoder.ReleaseOutput(again), "release reduced output");
            NoOutput(decoder, t);
        }
    }
    const auto gradient = Packet(1);
    DecodeError e{};
    auto r = Request();
    r.resolution = static_cast<DecodeResolution>(255);
    Require(!decoder.QueueDecode(gradient.data(), gradient.size(), r, &e) && e == DecodeError::InvalidRequest,
            "out-of-range resolution must not fall through to Full");
    c.maximum_width = 64;
    Decoder constrained(c);
    Require(constrained.Initialize() == DecodeError::None, "constrained reduced CPU init");
    r.resolution = DecodeResolution::Eighth;
    Failure(constrained, gradient.data(), gradient.size(), DecodeError::InvalidSample, r);
    Require(primary == 43008 && replay == primary, "reduced comparison coverage");
    std::cout << "CPU-HOST-REDUCED PASS: 4 packets x 3 levels; " << primary << " active primary + " << replay
              << " replay samples exact; 21/12/3 entropy calls and 6/3/0 inverse calls per packet\n";
    return 0;
}
} // namespace

int main(int argc, char** argv) try {
    if (argc == 2 && std::string(argv[1]) == "reduced") return RunReduced();
    Require(argc == 1, "expected no argument or reduced");
    DecoderConfig c;
    c.backend = DecodeBackend::CpuHost;
    c.slot_count = 2;
    Decoder d(c);
    Require(d.Capabilities().host_yuv422_p10 && !d.Capabilities().device_backend_available &&
            !Decoder().Capabilities().host_yuv422_p10, "explicit capabilities");
    Require(d.Initialize() == DecodeError::None && d.IsInitialized() && d.SlotCount() == 2, "CPU init");
    CheckHighpassRowGaps();
    CheckLowpassWords();
    size_t dc_samples = 0;
    for (int w : {80, 96})
        for (int h : {64, 72}) dc_samples += CheckFlatGeometry(d, w, h);
    std::cout << "CPU-HOST-DC: 4 synthetic pictures, " << dc_samples
              << " exact samples and 6 LL framing refusals\n";
    const auto r = Request();
    std::array<DecodeTicket, 4> tickets{};
    std::array<Bytes, 4> golden{};
    for (size_t i = 0; i < tickets.size(); ++i) {
        auto packet = Packet(i);
        golden[i] = Read(fixtures / "windows-oracle" / (std::string(names[i]) + ".sdk-p10"), edge * edge * 4);
        Require(golden[i].size() == edge * edge * 4, "golden size");
        CheckStages(packet, i);
        if (i >= 2) {
            Require(d.ReleaseOutput(tickets[i - 2]), "release earlier slot");
            NoOutput(d, tickets[i - 2]);
        }
        DecodeError e{};
        tickets[i] = d.QueueDecode(packet.data(), packet.size(), r, &e);
        Require(tickets[i] && e == DecodeError::None, std::string(names[i]) + " queue");
        std::fill(packet.begin(), packet.end(), 0); // caller storage may be reused immediately.
        CheckPicture(d, tickets[i], i, golden[i]);
        if (i) CheckPicture(d, tickets[i - 1], i - 1, golden[i - 1]);
        if (i == 1) {
            Require(!d.QueueDecode(packet.data(), packet.size(), r, &e) && e == DecodeError::Busy, "slot saturation");
            NoOutput(d, {tickets[i].owner + 1, tickets[i].value});
        }
    }
    const auto gradient = Packet(1);
    Require(d.ReleaseOutput(tickets[2]), "release canonical");
    const auto replay = d.QueueDecode(gradient.data(), gradient.size(), r);
    CheckPicture(d, replay, 1, golden[1]);
    Require(d.ReleaseOutput(replay), "release replay");
    Rejections(d, gradient, Packet(0));
    StructuralRejections(d, gradient, golden[1], tickets[3], golden[3]);
    CheckPicture(d, tickets[3], 3, golden[3]); // failed tickets never damage unrelated ready output.
    CheckPublicAviAdmission(Packet(3), golden[3]);
    d.Release();
    NoOutput(d, tickets[3]);
    Require(d.Initialize() == DecodeError::None, "reinitialize");
    NoOutput(d, tickets[3]);
    DecoderConfig constrained = c;
    constrained.maximum_width = 64;
    Decoder small(constrained);
    Require(small.Initialize() == DecodeError::None, "constrained CPU init");
    Failure(small, gradient.data(), gradient.size(), DecodeError::InvalidSample);
    std::cout << "CPU-HOST-PICTURE PASS: 120 band, 24 LL and 24 vertical pins; 131072 active primary samples exact; "
                 "padded highpass, tight LL, slot reuse, replay and fail-closed controls\n";
    return 0;
} catch (const std::exception& e) {
    std::cerr << "CPU-HOST-PICTURE FAIL: " << e.what() << '\n';
    return 1;
}
