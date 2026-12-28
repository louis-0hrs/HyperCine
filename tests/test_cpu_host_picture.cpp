// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "../src/core/decode_cpu.h"
#include <algorithm>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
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
size_t CheckReducedPixels(Decoder& decoder, DecodeTicket t, size_t level,
                          const std::array<CpuDecodePlane, 3>& oracle) {
    const int extent = int(edge) >> (level + 1);
    HostOutput out;
    Require(t && decoder.WaitForDecode(t).state == DecodeState::Ready && decoder.GetHostOutput(t, &out) &&
            out.plane_count == 3 && out.precision == 10 && out.width == extent && out.height == extent &&
            out.resolution == reduced_levels[level] && out.ticket.owner == t.owner && out.ticket.value == t.value,
            "reduced output descriptor");
    constexpr int packet_channel[] = {0, 2, 1};
    size_t count = 0;
    for (int plane = 0; plane < 3; ++plane) {
        const auto& p = out.planes[plane];
        const auto& ref = oracle[packet_channel[plane]];
        const int width = plane == 0 ? extent : extent / 2;
        Require(p.samples && reinterpret_cast<uintptr_t>(p.samples) % 16 == 0 && p.pitch_bytes == size_t(width) * 2 &&
                p.width == width && p.height == extent && ref.width == width && ref.height == extent,
                "reduced 4:2:2 plane geometry/alignment");
        for (int y = 0; y < extent; ++y) {
            for (int x = 0; x < width; ++x) {
                const int raw = ref.samples[size_t(y) * ref.stride + x];
                // Clipping negative words to zero makes truncating and floor
                // division equivalent at the public p10 conversion boundary.
                const int expected = std::min(1023, std::max(raw, 0) >> (level == 2 ? 4 : 2));
                if (p.samples[size_t(y) * (p.pitch_bytes / 2) + x] != expected)
                    throw std::runtime_error("reduced exact pixel mismatch: level=" + std::to_string(level) +
                                             " plane=" + std::to_string(plane) + " x=" + std::to_string(x) +
                                             " y=" + std::to_string(y));
                ++count;
            }
        }
    }
    DeviceOutput device;
    Require(!decoder.GetDeviceOutput(t, &device) && device.plane_count == 0, "reduced CPU has no device view");
    return count;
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
    constexpr unsigned entropy[] = {0x7f, 0x0f, 0x01};
    constexpr unsigned inverse[] = {0b110, 0b100, 0};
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
            for (size_t ch = 0; ch < 3; ++ch) {
                Require(trace.entropy[ch] == entropy[level] && trace.inverse[ch] == inverse[level],
                        "actual reduced entropy/inverse calls per channel");
            }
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
                 "slot reuse, replay and fail-closed controls\n";
    return 0;
} catch (const std::exception& e) {
    std::cerr << "CPU-HOST-PICTURE FAIL: " << e.what() << '\n';
    return 1;
}
