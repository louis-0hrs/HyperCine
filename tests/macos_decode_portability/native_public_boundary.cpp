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

Bytes Picture(Decoder& d, const Bytes& packet, DecodeResolution level, int side, DecodeTicket old = {}) {
    DecodeError err{};
    const auto t = d.QueueDecode(packet.data(), packet.size(), Request(level), &err);
    Require(t && err == DecodeError::None);
    if (old) {
        Require(t.owner == old.owner && t.value != old.value);
        NoOutput(d, old);
    }
    HostOutput out{};
    Require(d.WaitForDecode(t).state == DecodeState::Ready && d.GetHostOutput(t, &out));
    Require(out.ticket.owner == t.owner && out.ticket.value == t.value && out.width == side &&
            out.height == side && out.precision == 10 && out.plane_count == 3 && out.resolution == level);
    Bytes pixels;
    pixels.reserve(size_t(side) * side * 4);
    for (int c = 0; c < 3; ++c) {
        const auto& p = out.planes[c];
        Require(p.samples && uintptr_t(p.samples) % 16 == 0 && p.width == (c ? side / 2 : side) &&
                p.height == side && p.pitch_bytes == size_t(p.width) * 2);
        for (int j = 0; j < p.width * p.height; ++j) {
            const auto v = p.samples[j];
            Require(v <= 1023);
            pixels.push_back(uint8_t(v));
            pixels.push_back(uint8_t(v >> 8));
        }
    }
    Require(pixels.size() == size_t(side) * side * 4 && d.ReleaseOutput(t));
    NoOutput(d, t);
    return pixels;
}

// Use the same single slot immediately after each failure. A decoder which
// rejects every input or retains an old picture cannot satisfy this check.
size_t Recover(Decoder& d, const Bytes& packet, const Bytes& golden, DecodeTicket old) {
    Require(Picture(d, packet, DecodeResolution::Full, 128, old) == golden);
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
        expected[i] = Picture(d, control, levels[i], 128 >> i);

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
            // Do not decode a newly admitted combination without review.
            Require(ok == (format.tag < 0 && (extra.empty() || extra.front().tag == -80)));
            report << ' ' << packet.size() << ' ' << (ok ? "Ready" :
                      status == DecodeError::InvalidSample ? "InvalidSample" : "UnsupportedEncodingMode") << '\n';
            for (size_t i = 0; i < expected.size(); ++i) {
                if (ok) {
                    Require(Picture(d, packet, levels[i], 128 >> i) == expected[i]);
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
    CheckCpuProfile(control, true);
    auto changed = control;
    Require(changed[32] == 0xff && changed[33] == 0xb9 && changed[34] == 0 && changed[35] == 12);
    changed[32] = 0;
    changed[33] = 71;
    CheckCpuProfile(changed, false);
    const auto first = Refusal(decoder, changed, DecodeResolution::Full);
    size_t values = Recover(decoder, control, golden, first);
    int parsed = 0, failed = 0;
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
        CheckCpuProfile(packet, false);
        ++parsed;
        for (auto level : {DecodeResolution::Full, DecodeResolution::Half,
                           DecodeResolution::Quarter, DecodeResolution::Eighth}) {
            const auto t = Refusal(decoder, packet, level);
            values += Recover(decoder, control, golden, t);
            ++failed;
        }
    }
    Require(input.peek() == std::char_traits<char>::eof() && !input.bad());
    const auto stats = decoder.MemoryStats();
    Require(stats.slot_count == 1 && !stats.device_bytes && !stats.pinned_host_bytes && !stats.cuda_allocation_calls);
    std::cout << "AVI parsed=" << parsed << " pictures=0 failed=" << failed
              << "\nControl tag_refusals=1 recoveries=" << failed + 1 << " exact_values=" << values << '\n';
    return std::cout.flush() ? 0 : 1;
} catch (const std::exception&) {
    return 1;
}
