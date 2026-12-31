// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Manual macOS and Windows probe for #782. One HD packet and one resolution
// per process. No file I/O, hashing or observation in the decode interval.
#include "../src/core/decode_cpu.h"
#if defined(_WIN32)
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <bcrypt.h>
#include <psapi.h>
#include <memory>
#else
#include <CommonCrypto/CommonDigest.h>
#include <sys/resource.h>
#endif

#include <array>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <stdexcept>
#include <vector>

namespace {
using namespace HyperCine;
using Bytes = hypercine::standalone::AlignedVector<std::uint8_t>;
using Clock = std::chrono::steady_clock;
using Digest = std::array<unsigned char, 32>;
using Times = std::array<long long, 16>; // First call, three warmups, twelve warm calls.

struct Mode {
    const char* name;
    DecodeResolution resolution;
    int width, height;
    unsigned entropy, inverse; // Per-channel masks from the independent expected schedule.
};
constexpr Mode modes[] = {
    {"full",    DecodeResolution::Full,    1920, 1080, 0x3ff, 7},
    {"half",    DecodeResolution::Half,     960,  540, 0x07f, 6},
    {"quarter", DecodeResolution::Quarter,  480,  270, 0x00f, 4},
    {"eighth",  DecodeResolution::Eighth,   240,  135, 0x001, 0}
};

void Require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

Bytes Read(const char* path) {
    std::ifstream file(path, std::ios::binary | std::ios::ate);
    const std::streamoff n = file.tellg();
    Require(file && n > 0 && n <= 32 * 1024 * 1024, "packet size or open");
    Bytes packet(static_cast<std::size_t>(n));
    file.seekg(0);
    file.read(reinterpret_cast<char*>(packet.data()), n);
    Require(file && file.peek() == std::char_traits<char>::eof() && !file.bad(), "packet read");
    return packet;
}

// Lifetime process high-water marks sampled at the same three points.
// Windows reports peak working set and macOS reports peak resident bytes.
std::size_t PeakBytes() {
#if defined(_WIN32)
    PROCESS_MEMORY_COUNTERS usage{};
    Require(GetProcessMemoryInfo(GetCurrentProcess(), &usage, sizeof(usage)) &&
            usage.PeakWorkingSetSize > 0, "Windows peak working set");
    return usage.PeakWorkingSetSize;
#else
    rusage usage{};
    Require(getrusage(RUSAGE_SELF, &usage) == 0 && usage.ru_maxrss > 0, "macOS peak RSS");
    return static_cast<std::size_t>(usage.ru_maxrss);
#endif
}

// Feed the three planes in order, without allocating a contiguous copy.
class Sha256 {
#if defined(_WIN32)
    std::unique_ptr<void, decltype(&BCryptDestroyHash)> handle_{nullptr, BCryptDestroyHash};
#else
    CC_SHA256_CTX state_{};
    static_assert(CC_SHA256_DIGEST_LENGTH == Digest{}.size(), "digest size");
#endif

public:
    Sha256() {
#if defined(_WIN32)
        BCRYPT_HASH_HANDLE handle = nullptr;
        Require(BCryptCreateHash(BCRYPT_SHA256_ALG_HANDLE, &handle, nullptr, 0,
                                 nullptr, 0, 0) == 0, "digest init");
        handle_.reset(handle);
#else
        Require(CC_SHA256_Init(&state_) == 1, "digest init");
#endif
    }

    void Add(const void* data, std::size_t bytes) {
        Require(bytes <= UINT32_MAX, "digest extent");
#if defined(_WIN32)
        auto* p = const_cast<PUCHAR>(static_cast<const unsigned char*>(data));
        Require(BCryptHashData(handle_.get(), p, static_cast<ULONG>(bytes), 0) == 0, "digest update");
#else
        Require(CC_SHA256_Update(&state_, data, static_cast<CC_LONG>(bytes)) == 1, "digest update");
#endif
    }

    Digest Finish() {
        Digest result{};
#if defined(_WIN32)
        Require(BCryptFinishHash(handle_.get(), result.data(), static_cast<ULONG>(result.size()), 0)
                    == 0, "digest final");
#else
        Require(CC_SHA256_Final(result.data(), &state_) == 1, "digest final");
#endif
        return result;
    }
};

Digest PacketDigest(const Bytes& packet) {
    Sha256 hash;
    hash.Add(packet.data(), packet.size());
    return hash.Finish();
}

long long Elapsed(Clock::time_point start, Clock::time_point end) {
    const auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count();
    Require(ns > 0, "clock resolution");
    return ns;
}

std::size_t Capacity(Decoder& decoder) {
    const auto s = decoder.MemoryStats();
    Require(s.slot_count == 1 && !s.device_bytes && !s.pinned_host_bytes &&
            !s.immutable_device_bytes && !s.cuda_allocation_calls, "unexpected resources");
    return s.pageable_capacity_bytes;
}

Digest Inspect(const HostOutput& out, DecodeTicket t, const Mode& mode) {
    Require(out.ticket.owner == t.owner && out.ticket.value == t.value &&
            out.resolution == mode.resolution && out.width == mode.width && out.height == mode.height &&
            out.precision == 10 && out.plane_count == 3, "output descriptor");
    Sha256 hash;
    for (int c = 0; c < 3; ++c) {
        const auto& p = out.planes[c];
        const int width = mode.width / (c == 0 ? 1 : 2);
        // All four HD levels have tight, 16-byte aligned pitches in every plane.
        Require(p.samples && std::uintptr_t(p.samples) % 16 == 0 && p.width == width &&
                p.height == mode.height && p.pitch_bytes == std::size_t(width) * 2, "plane layout");
        const auto words = std::size_t(width) * mode.height;
        for (std::size_t j = 0; j < words; ++j)
            Require(p.samples[j] <= 1023, "p10 sample");
        hash.Add(p.samples, words * 2);
    }
    return hash.Finish();
}

// This is an extra, untimed call to the existing internal worker. It checks
// its real band and inverse masks and a final public replay after all timed releases.
void Witness(const Bytes& packet, const Mode& mode, const HostOutput& out) {
    std::vector<GpuEntropyBandDescriptor> bands;
    DecodeError err{};
    Require(ParseCineFormCpuHostSample(packet.data(), packet.size(), bands, &err) &&
            bands.size() == 30, "packet descriptors");
    CpuDecodedFrame frame;
    CpuDecodeTrace trace;
    Require(ReconstructCpuHostFrame(packet.data(), packet.size(), bands, mode.resolution,
                                     frame, &trace), "worker reconstruction");
    for (int i = 0; i < 3; ++i) {
        Require(trace.entropy[i] == mode.entropy && trace.inverse[i] == mode.inverse, "worker mask");
        const auto& p = frame.planes[i];
        const auto& h = out.planes[i];
        Require(p.width == h.width && p.height == h.height && p.stride * 2 == h.pitch_bytes &&
                p.samples.size() == p.stride * p.height &&
                std::memcmp(p.samples.data(), h.samples, p.samples.size() * 2) == 0, "worker pixels");
    }
}

void Print(const Digest& digest) {
    for (auto v : digest) std::printf("%02x", unsigned(v));
}

void Print(const Times& values) {
    for (std::size_t i = 0; i < values.size(); ++i)
        std::printf("%s%lld", i ? "," : "", values[i]);
}

void Measure(const Bytes& packet, const Mode& mode) {
    const auto input = PacketDigest(packet);
    const auto rss_input = PeakBytes();
    DecoderConfig cfg;
    cfg.backend = DecodeBackend::CpuHost;
    cfg.slot_count = cfg.host_worker_count = 1;
    cfg.maximum_width = 1920;
    cfg.maximum_height = 1080;
    DecodeRequest req;
    req.format = DecodePixelFormat::HostYUV422P10;
    req.orientation = DecodeOrientation::TopDown;
    req.matrix = DecodeMatrix::BT709;
    req.range = DecodeRange::VideoSystems;
    req.resolution = mode.resolution;
    const auto start = Clock::now();
    Decoder decoder(cfg);
    const auto init = decoder.Initialize();
    const auto init_ns = Elapsed(start, Clock::now());
    const auto caps = decoder.Capabilities();
    Require(init == DecodeError::None && caps.host_yuv422_p10 && caps.host_reduced_resolution &&
            !caps.device_backend_available && decoder.SlotCount() == 1, "CPU initialization");
    const auto base = Capacity(decoder);
    const std::size_t retained = std::size_t(mode.width) * mode.height * 4;
    std::size_t rss_cold = 0, rss_warm = 0;
    Digest active{};
    Times view{}, release{};
    for (std::size_t i = 0; i <= view.size(); ++i) {
        const bool witness = i == view.size();
        DecodeError err{};
        HostOutput out{};
        const auto begin = Clock::now();
        const auto ticket = decoder.QueueDecode(packet.data(), packet.size(), req, &err);
        const auto status = decoder.WaitForDecode(ticket);
        const bool ready = decoder.GetHostOutput(ticket, &out);
        const auto end = Clock::now();
        Require(ticket && err == DecodeError::None && status.state == DecodeState::Ready &&
                status.error == DecodeError::None && ready, "decode");
        if (i == 0) rss_cold = PeakBytes();
        if (!witness) view[i] = Elapsed(begin, end);
        Require(Capacity(decoder) == base + retained, "retained capacity");
        const auto digest = Inspect(out, ticket, mode);
        if (i == 0) active = digest;
        Require(active == digest, "changed active samples");
        if (witness) Witness(packet, mode, out);
        const auto before = Clock::now();
        const bool released = decoder.ReleaseOutput(ticket);
        const auto after = Clock::now();
        if (!witness) release[i] = Elapsed(before, after);
        Require(released && !decoder.GetHostOutput(ticket, &out) && Capacity(decoder) == base,
                "ticket release");
        if (i + 1 == view.size()) rss_warm = PeakBytes();
    }
    Require(rss_input <= rss_cold && rss_cold <= rss_warm, "RSS observations");
    std::printf(R"({"level":"%s","width":%d,"height":%d,"y_pitch":%d,"c_pitch":%d,)",
                mode.name, mode.width, mode.height, mode.width * 2, mode.width);
    std::printf(R"("packet_bytes":%zu,"packet_sha256":")", packet.size());
    Print(input);
    std::printf(R"(","active_sha256":")");
    Print(active);
    std::printf(R"(","entropy_mask":%u,"inverse_mask":%u,"base_bytes":%zu,"retained_bytes":%zu,)",
                mode.entropy, mode.inverse, base, retained);
    std::printf(R"("rss_input":%zu,"rss_cold":%zu,"rss_warm":%zu,"init_ns":%lld,"view_ns":[)",
                rss_input, rss_cold, rss_warm, init_ns);
    Print(view);
    std::printf(R"(],"release_ns":[)");
    Print(release);
    std::puts("]}");
    Require(std::fflush(stdout) == 0 && !std::ferror(stdout), "report");
}
} // namespace

int main(int argc, char** argv) try {
    if (argc == 3) {
        for (const auto& mode : modes) {
            if (std::strcmp(argv[1], mode.name) == 0) {
                Measure(Read(argv[2]), mode);
                return 0;
            }
        }
    }
    std::fputs("Expected full, half, quarter or eighth followed by an HD packet file\n", stderr);
    return 2;
} catch (const std::exception&) {
    std::fputs("CPU measurement failed\n", stderr);
    return 1;
}
