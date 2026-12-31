// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// P7.A only. check_native_boundary.py supplies the bound fixture and control.
#include "../../src/core/decoder_backend.h"
#include "hypercine/standalone.h"
#include <array>
#include <cstdint>
#ifdef _WIN32
#include <cstdio>
#include <fcntl.h>
#include <io.h>
#endif
#include <cstring>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using namespace HyperCine;
using Bytes = hypercine::standalone::AlignedVector<uint8_t>;

void Require(bool ok) {
    if (!ok) throw std::runtime_error("P7.A observation changed");
}

// Minimal SHA-256 so the manual audit has no external dependency.
struct Sha256 {
    uint32_t h[8];
    uint64_t len;
    uint8_t buf[64];
    size_t buflen;

    Sha256() { reset(); }

    void reset() {
        static const uint32_t iv[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372,
                                       0xa54ff53a, 0x510e527f, 0x9b05688c,
                                       0x1f83d9ab, 0x5be0cd19};
        std::memcpy(h, iv, sizeof(h));
        len = 0;
        buflen = 0;
    }

    static uint32_t rot(uint32_t x, int n) { return (x >> n) | (x << (32 - n)); }

    void block(const uint8_t* p) {
        static const uint32_t k[64] = {
            0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b,
            0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01,
            0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7,
            0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc,
            0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152,
            0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
            0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc,
            0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
            0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819,
            0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116, 0x1e376c08,
            0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f,
            0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
            0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};

        uint32_t w[64];
        for (int i = 0; i < 16; ++i)
            w[i] = (uint32_t)p[i * 4] << 24 | (uint32_t)p[i * 4 + 1] << 16 |
                   (uint32_t)p[i * 4 + 2] << 8 | (uint32_t)p[i * 4 + 3];
        for (int i = 16; i < 64; ++i) {
            uint32_t s0 = rot(w[i - 15], 7) ^ rot(w[i - 15], 18) ^ (w[i - 15] >> 3);
            uint32_t s1 = rot(w[i - 2], 17) ^ rot(w[i - 2], 19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16] + s0 + w[i - 7] + s1;
        }

        uint32_t a = h[0], b = h[1], c = h[2], d = h[3];
        uint32_t e = h[4], f = h[5], g = h[6], hh = h[7];
        for (int i = 0; i < 64; ++i) {
            uint32_t s1 = rot(e, 6) ^ rot(e, 11) ^ rot(e, 25);
            uint32_t ch = (e & f) ^ ((~e) & g);
            uint32_t t1 = hh + s1 + ch + k[i] + w[i];
            uint32_t s0 = rot(a, 2) ^ rot(a, 13) ^ rot(a, 22);
            uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
            uint32_t t2 = s0 + maj;
            hh = g; g = f; f = e; e = d + t1;
            d = c; c = b; b = a; a = t1 + t2;
        }
        h[0] += a; h[1] += b; h[2] += c; h[3] += d;
        h[4] += e; h[5] += f; h[6] += g; h[7] += hh;
    }

    void update(const void* data, size_t n) {
        const uint8_t* p = static_cast<const uint8_t*>(data);
        len += n;
        while (n) {
            size_t take = 64 - buflen;
            if (take > n) take = n;
            std::memcpy(buf + buflen, p, take);
            buflen += take;
            p += take;
            n -= take;
            if (buflen == 64) { block(buf); buflen = 0; }
        }
    }

    std::array<uint8_t, 32> digest() {
        const uint64_t bits = len * 8;
        const uint8_t pad = 0x80, zero = 0;
        update(&pad, 1);
        while (buflen != 56) update(&zero, 1);
        uint8_t lb[8];
        for (int i = 0; i < 8; ++i) lb[i] = uint8_t(bits >> (56 - 8 * i));
        update(lb, 8);
        std::array<uint8_t, 32> out{};
        for (int i = 0; i < 8; ++i)
            for (int j = 0; j < 4; ++j) out[i * 4 + j] = uint8_t(h[i] >> (24 - 8 * j));
        return out;
    }

    std::string hex() {
        const auto raw = digest();
        static const char digits[] = "0123456789abcdef";
        std::string out(64, '0');
        for (size_t i = 0; i < raw.size(); ++i) {
            out[2 * i] = digits[raw[i] >> 4];
            out[2 * i + 1] = digits[raw[i] & 15];
        }
        return out;
    }
};

// Concatenated picture bytes and the ordered per-picture digest list.
struct PictureDigests {
    Sha256 active;
    Sha256 ordered;

    void Add(const Bytes& picture) {
        active.update(picture.data(), picture.size());
        Sha256 single;
        single.update(picture.data(), picture.size());
        const auto digest = single.digest();
        ordered.update(digest.data(), digest.size());
    }
};

Bytes Read(std::ifstream& in, size_t count) {
    Bytes bytes(count);
    Require(bool(in.read(reinterpret_cast<char*>(bytes.data()), std::streamsize(count))));
    return bytes;
}

DecodeRequest Request(DecodeResolution level) {
    DecodeRequest req;
    req.format = DecodePixelFormat::HostYUV422P10;
    req.matrix = DecodeMatrix::BT709;
    req.range = DecodeRange::VideoSystems;
    req.orientation = DecodeOrientation::TopDown;
    req.resolution = level;
    return req;
}

void CheckCpuProfile(const Bytes& packet, bool expected) {
    std::vector<GpuEntropyBandDescriptor> bands;
    DecodeError err{};
    Require(ParseCineFormCpuHostSample(packet.data(), packet.size(), bands, &err) == expected);
    Require(err == (expected ? DecodeError::None : DecodeError::InvalidSample));
    if (expected) Require(bands.size() == 30);
}

void NoOutput(Decoder& d, DecodeTicket t) {
    // Both getters must replace every field, including the inactive planes.
    // These aligned local addresses are sentinels, never CUDA resources.
    alignas(16) uint16_t storage[3][32]{};
    HostOutput host;
    DeviceOutput device;
    Require(bool(t));
    host.ticket = device.ticket = t;
    host.plane_count = device.plane_count = 3;
    host.width = device.width = 16;
    host.height = device.height = 2;
    host.precision = device.precision = 10;
    host.resolution = DecodeResolution::Quarter;
    device.cuda_device = 1;
    device.format = DecodePixelFormat::PlanarYUV422Signed16;
    device.orientation = DecodeOrientation::TopDown;
    device.matrix = DecodeMatrix::BT601;
    device.range = DecodeRange::VideoSystems;
    device.native_ready_event = storage;
    for (int c = 0; c < 3; ++c) {
        host.planes[c] = {storage[c], 32, c ? 8 : 16, 2};
        device.planes[c] = {storage[c], 32, c ? 8 : 16, 2};
    }

    Require(!d.GetHostOutput(t, &host) && !host.ticket.owner && !host.ticket.value &&
            !host.plane_count && !host.width && !host.height && !host.precision &&
            host.resolution == DecodeResolution::Full);
    for (const auto& p : host.planes)
        Require(!p.samples && !p.pitch_bytes && !p.width && !p.height);
    Require(!d.GetDeviceOutput(t, &device) && !device.ticket.owner && !device.ticket.value &&
            !device.plane_count && !device.width && !device.height && !device.precision &&
            !device.cuda_device && !device.native_ready_event &&
            device.format == DecodePixelFormat::DeviceBGRA8 &&
            device.orientation == DecodeOrientation::BottomUp &&
            device.matrix == DecodeMatrix::BT709 && device.range == DecodeRange::ComputerGraphics);
    for (const auto& p : device.planes)
        Require(!p.device_pointer && !p.pitch_bytes && !p.width && !p.height);
}

Bytes Picture(Decoder& d, const Bytes& packet, DecodeResolution level, int width, int height,
              DecodeTicket old = {}) {
    DecodeError err{};
    const auto t = d.QueueDecode(packet.data(), packet.size(), Request(level), &err);
    Require(t && err == DecodeError::None);
    if (old) {
        Require(t.owner == old.owner && t.value != old.value);
        NoOutput(d, old);
    }
    HostOutput out{};
    Require(d.WaitForDecode(t).state == DecodeState::Ready && d.GetHostOutput(t, &out));
    Require(out.ticket.owner == t.owner && out.ticket.value == t.value && out.width == width &&
            out.height == height && out.precision == 10 && out.plane_count == 3 && out.resolution == level);
    Bytes pixels;
    pixels.reserve(size_t(width) * height * 4);
    for (int c = 0; c < 3; ++c) {
        const auto& p = out.planes[c];
        Require(p.samples && uintptr_t(p.samples) % 16 == 0 && p.width == (c ? width / 2 : width) &&
                p.height == height && p.pitch_bytes == size_t(p.width) * 2);
        for (int j = 0; j < p.width * p.height; ++j) {
            const auto v = p.samples[j];
            Require(v <= 1023);
            pixels.push_back(uint8_t(v));
            pixels.push_back(uint8_t(v >> 8));
        }
    }
    Require(pixels.size() == size_t(width) * height * 4 && d.ReleaseOutput(t));
    NoOutput(d, t);
    return pixels;
}

// Use the same single slot immediately after each failure. A decoder which
// rejects every input or retains an old picture cannot satisfy this check.
size_t Recover(Decoder& d, const Bytes& packet, const Bytes& golden, DecodeTicket old) {
    Require(Picture(d, packet, DecodeResolution::Full, 128, 128, old) == golden);
    return golden.size() / 2;
}

DecodeTicket Refusal(Decoder& d, const Bytes& packet, DecodeResolution level,
                     DecodeError expected = DecodeError::InvalidSample) {
    DecodeError err{};
    const auto req = Request(level);
    const auto t = d.QueueDecode(packet.data(), packet.size(), req, &err);
    Require(t && err == expected);
    for (const auto status : {d.PollDecode(t), d.WaitForDecode(t)})
        Require(status.state == DecodeState::Failed && status.error == expected);
    NoOutput(d, t);
    Require(!d.QueueDecode(packet.data(), packet.size(), req, &err) && err == DecodeError::Busy);
    Require(d.ReleaseOutput(t) && !d.ReleaseOutput(t));
    NoOutput(d, t);
    return t;
}

// Separate from the AVI. Only this fixed 128x128 control has these offsets.
struct Field { int tag, value; };

// Upstream writer threshold above which the input-format tag is positive.
constexpr int kInputFormatTagRequired = 100;

void PutField(Bytes& bytes, size_t pos, Field field) {
    const auto tag = uint16_t(field.tag);
    bytes.at(pos) = uint8_t(tag >> 8);
    bytes.at(pos + 1) = uint8_t(tag);
    bytes.at(pos + 2) = uint8_t(field.value >> 8);
    bytes.at(pos + 3) = uint8_t(field.value);
}

void Describe(std::ostream& out, const Bytes& bytes, size_t pos) {
    const int tag = 256 * bytes.at(pos) + bytes.at(pos + 1);
    const int value = 256 * bytes.at(pos + 2) + bytes.at(pos + 3);
    out << (tag >= 32768 ? tag - 65536 : tag) << '/' << value;
}

std::string ControlFields(Decoder& d, const Bytes& control, const Bytes& golden) {
    constexpr size_t extent = 96;
    Require(control[32] == 0xff && control[33] == 0xb9 && !control[34] && control[35] == 12);
    Require(!control[36] && control[37] == 84 && !control[38] && control[39] == 1);
    Require(control[extent] == 0xde && !control[extent + 1] &&
            (size_t(control[extent + 2]) * 256 + control[extent + 3]) * 4 == control.size() - extent - 4);
    constexpr DecodeResolution levels[] = {DecodeResolution::Full, DecodeResolution::Half,
                                           DecodeResolution::Quarter, DecodeResolution::Eighth};
    // Only Full has an SDK reference. The other three stops compare against
    // the same decoder on the original control.
    std::array<Bytes, 4> expected;
    expected[0] = golden;
    for (size_t i = 1; i < expected.size(); ++i)
        expected[i] = Picture(d, control, levels[i], 128 >> i, 128 >> i);

    constexpr Field formats[] = {{-71, 12}, {-71, 120}, {71, 12}, {71, 120}};
    const std::vector<Field> extras[] = {
        {}, {{-80, 0}}, {{-80, 0}, {-80, 0}}, // Same lengths without channel metadata.
        {{-93, 0}}, {{-93, 1}}, {{-92, 1}}, {{-92, 2}},
        {{-92, 1}, {-93, 0}}, {{-92, 2}, {-93, 0}}, {{-92, 2}, {-93, 1}}
    };
    std::ostringstream report;
    size_t accepted = 0, invalid = 0, unsupported = 0, recovered = 0, values = 0;
    for (const auto format : formats) {
        for (const auto& extra : extras) {
            auto packet = control;
            PutField(packet, 32, format);
            // Insert before the size word. Its counted suffix is unchanged.
            packet.insert(packet.begin() + extent, extra.size() * 4, uint8_t(0));
            Describe(report, packet, 32);
            report << ' ';
            if (extra.empty()) report << "none";
            for (size_t i = 0; i < extra.size(); ++i) {
                if (i) report << ',';
                PutField(packet, extent + 4 * i, extra[i]);
                Describe(report, packet, extent + 4 * i);
            }
            const auto original = packet;
            std::vector<GpuEntropyBandDescriptor> bands;
            DecodeError status{};
            const bool ok = ParseCineFormCpuHostSample(packet.data(), packet.size(), bands, &status);
            Require(ok == (status == DecodeError::None) && bands.size() == (ok ? 30u : 0u));
            Require(status == DecodeError::None || status == DecodeError::InvalidSample ||
                    status == DecodeError::UnsupportedEncodingMode);
            // The profile admits the signed advisory form and the positive
            // input format at or above the upstream threshold only.
            Require(ok == (format.tag < 0 || format.value >= kInputFormatTagRequired));
            report << ' ' << packet.size() << ' ' << (ok ? "Ready" :
                      status == DecodeError::InvalidSample ? "InvalidSample" : "UnsupportedEncodingMode") << '\n';
            for (size_t i = 0; i < expected.size(); ++i) {
                if (ok) {
                    Require(Picture(d, packet, levels[i], 128 >> i, 128 >> i) == expected[i]);
                    ++accepted;
                } else {
                    const auto ticket = Refusal(d, packet, levels[i], status);
                    if (status == DecodeError::InvalidSample) ++invalid;
                    else ++unsupported;
                    values += Recover(d, control, golden, ticket);
                    ++recovered;
                }
                Require(packet == original);
            }
        }
    }
    report << "requests=" << (accepted + invalid + unsupported) << " accepted=" << accepted
           << " invalid=" << invalid << " unsupported=" << unsupported << " recoveries=" << recovered
           << " exact_values=" << values << '\n';
    return report.str();
}
} // namespace

int main(int argc, char** argv) try {
    const bool fields = argc == 3 && std::string(argv[1]) == "--control-fields";
    Require(argc == 2 || fields);
#ifdef _WIN32
    // The audit checks the two LF-terminated lines byte for byte.
    Require(_setmode(_fileno(stdout), _O_BINARY) != -1);
#endif
    std::ifstream input(argv[fields ? 2 : 1], std::ios::binary);
    const auto control = Read(input, 9184);
    const auto golden = Read(input, 65536);
    DecoderConfig cfg;
    cfg.backend = DecodeBackend::CpuHost;
    cfg.slot_count = cfg.host_worker_count = 1;
    Decoder decoder(cfg);
    Require(decoder.Initialize() == DecodeError::None && decoder.Capabilities().host_yuv422_p10 &&
            decoder.Capabilities().host_reduced_resolution && decoder.SlotCount() == 1);

    if (fields) {
        Require(input.peek() == std::char_traits<char>::eof() && !input.bad());
        std::cout << ControlFields(decoder, control, golden);
        return std::cout.flush() ? 0 : 1;
    }

    // Flip the tag sign only in a copy of the independent, accepted control.
    // The positive form still carries value 12, below the upstream threshold.
    CheckCpuProfile(control, true);
    auto changed = control;
    Require(changed[32] == 0xff && changed[33] == 0xb9 && changed[34] == 0 && changed[35] == 12);
    changed[32] = 0;
    changed[33] = 71;
    CheckCpuProfile(changed, false);
    const auto first = Refusal(decoder, changed, DecodeResolution::Full);
    size_t values = Recover(decoder, control, golden, first);
    // Published active and ordered digests of the 24 pictures per stop:
    // concatenated tight Y, Cb, Cr p10LE bytes, then 24 ordered frame digests.
    // Only Full has an external Windows observation; the other three are
    // regression values from the separate internal reconstruction.
    constexpr struct { const char* name; const char* active; const char* ordered; } published[] = {
        {"Full", "cb5f9387c161b042a430c0c14c05b60d63889366da54777579a14e3742590f7b",
                 "04ca94759696141a07b6639e755a9dbced8a7677bb54a87e476eee87df910571"},
        {"Half", "2a944b5a0d9022ff81f512c34e487297fe9e8bc8ea1aa39ccb8759c6ca316add",
                 "397936cbafb7c6959920d99d1694cf39f938f5fea18d96046e1f0a2c6e93475f"},
        {"Quarter", "ff597283e507f1bf5627d2907df22a8a8bed9d7367689bef714a1eb7bfd010c5",
                    "27163229af399a74a47ecfe37d85d8fb8b54b07f22246de8ef08055cdb29a871"},
        {"Eighth", "0e3586bb5b3da4e9a99bc123d3133e4bd530ed629b931721334b96345055fa76",
                   "4856db8543d2f28dad02583bfebe771d076bba93f6512e5b3351241c16fb0d45"}};
    constexpr struct { DecodeResolution level; int width, height; } stops[] = {
        {DecodeResolution::Full, 1920, 1080}, {DecodeResolution::Half, 960, 540},
        {DecodeResolution::Quarter, 480, 270}, {DecodeResolution::Eighth, 240, 135}};
    std::array<PictureDigests, 4> digests;
    int parsed = 0, pictures = 0;
    for (int n = 0; n < 24; ++n) {
        const auto size = Read(input, 4);
        const uint32_t length = size[0] | (uint32_t(size[1]) << 8) | (uint32_t(size[2]) << 16) |
                                (uint32_t(size[3]) << 24);
        Require(length >= 36 && length <= 703168);
        const auto packet = Read(input, length);
        Require(packet[32] == 0 && packet[33] == 71 && packet[34] == 0 && packet[35] == 120);
        std::vector<GpuEntropyBandDescriptor> bands;
        DecodeError err{};
        Require(ParseCineFormSampleValidated(packet.data(), packet.size(), 24, bands, nullptr, &err) &&
                err == DecodeError::None && bands.size() == 30);
        CheckCpuProfile(packet, true);
        ++parsed;
        for (size_t k = 0; k < digests.size(); ++k) {
            digests[k].Add(Picture(decoder, packet, stops[k].level, stops[k].width, stops[k].height));
            ++pictures;
        }
    }
    Require(input.peek() == std::char_traits<char>::eof() && !input.bad());
    const auto stats = decoder.MemoryStats();
    Require(stats.slot_count == 1 && !stats.device_bytes && !stats.pinned_host_bytes && !stats.cuda_allocation_calls);
    size_t matched = 0;
    for (size_t k = 0; k < digests.size(); ++k) {
        if (digests[k].active.hex() == published[k].active) ++matched;
        if (digests[k].ordered.hex() == published[k].ordered) ++matched;
    }
    Require(matched == 8);
    const int failed = parsed * 4 - pictures;
    std::cout << "AVI parsed=" << parsed << " pictures=" << pictures << " failed=" << failed
              << " digests=" << matched
              << "\nControl tag_refusals=1 recoveries=" << failed + 1 << " exact_values=" << values << '\n';
    return std::cout.flush() ? 0 : 1;
} catch (const std::exception&) {
    return 1;
}
