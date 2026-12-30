// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// P7.A only. check_native_boundary.py supplies the bound fixture and control.
#include "../../src/core/decoder_backend.h"
#include "hypercine/standalone.h"
#include <cstdint>
#ifdef _WIN32
#include <cstdio>
#include <fcntl.h>
#include <io.h>
#endif
#include <fstream>
#include <iostream>
#include <stdexcept>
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

// Use the same single slot immediately after each failure. A decoder which
// rejects every input or retains an old picture cannot satisfy this check.
size_t Recover(Decoder& d, const Bytes& packet, const Bytes& golden, DecodeTicket old) {
    DecodeError err{};
    const auto t = d.QueueDecode(packet.data(), packet.size(), Request(DecodeResolution::Full), &err);
    Require(t && t.owner == old.owner && t.value != old.value && err == DecodeError::None);
    NoOutput(d, old);
    HostOutput out{};
    Require(d.WaitForDecode(t).state == DecodeState::Ready && d.GetHostOutput(t, &out));
    Require(out.ticket.owner == t.owner && out.ticket.value == t.value && out.width == 128 &&
            out.height == 128 && out.precision == 10 && out.plane_count == 3 &&
            out.resolution == DecodeResolution::Full);
    size_t i = 0;
    for (int c = 0; c < 3; ++c) {
        const auto& p = out.planes[c];
        Require(p.samples && uintptr_t(p.samples) % 16 == 0 && p.width == (c ? 64 : 128) &&
                p.height == 128 && p.pitch_bytes == size_t(p.width) * 2);
        for (int j = 0; j < p.width * p.height; ++j, i += 2) {
            const unsigned v = golden[i] + 256u * golden[i + 1];
            Require(v <= 1023 && p.samples[j] == v);
        }
    }
    Require(i == golden.size() && d.ReleaseOutput(t));
    NoOutput(d, t);
    return i / 2;
}

DecodeTicket Refusal(Decoder& d, const Bytes& packet, DecodeResolution level) {
    DecodeError err{};
    const auto req = Request(level);
    const auto t = d.QueueDecode(packet.data(), packet.size(), req, &err);
    Require(t && err == DecodeError::InvalidSample);
    for (const auto status : {d.PollDecode(t), d.WaitForDecode(t)})
        Require(status.state == DecodeState::Failed && status.error == DecodeError::InvalidSample);
    NoOutput(d, t);
    Require(!d.QueueDecode(packet.data(), packet.size(), req, &err) && err == DecodeError::Busy);
    Require(d.ReleaseOutput(t) && !d.ReleaseOutput(t));
    NoOutput(d, t);
    return t;
}
} // namespace

int main(int argc, char** argv) try {
    Require(argc == 2);
#ifdef _WIN32
    // The audit checks the two LF-terminated lines byte for byte.
    Require(_setmode(_fileno(stdout), _O_BINARY) != -1);
#endif
    std::ifstream input(argv[1], std::ios::binary);
    const auto control = Read(input, 9184);
    const auto golden = Read(input, 65536);
    DecoderConfig cfg;
    cfg.backend = DecodeBackend::CpuHost;
    cfg.slot_count = cfg.host_worker_count = 1;
    Decoder decoder(cfg);
    Require(decoder.Initialize() == DecodeError::None && decoder.Capabilities().host_yuv422_p10 &&
            decoder.Capabilities().host_reduced_resolution && decoder.SlotCount() == 1);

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
