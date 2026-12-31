// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// Manual #383 measurement. The Apple device pair and the synthetic CPU
// experiment share one binary protocol. No output file or GPU fallback.
#include "hypercine/decoder.h"
#include "../src/core/filmscan3_backend.h"
#ifdef _WIN32
#define NOMINMAX
#include <windows.h>
#include <bcrypt.h>
#include <psapi.h>
#include <cstdio>
#include <fcntl.h>
#include <io.h>
#else
#include "../src/opencl/filmscan3_opencl.h"
#include <CommonCrypto/CommonDigest.h>
#include <sys/resource.h>
#endif
#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>

namespace {
namespace hc = hypercine::standalone;
#ifndef _WIN32
namespace cl = hypercine::opencl;
#endif
using namespace HyperCine;
using Bytes = hc::AlignedVector<uint8_t>;
using Image = hc::AlignedVector<uint16_t>; // active Y, Cb, Cr
using Order = std::array<Image, 4>;
using Clock = std::chrono::steady_clock;
constexpr int width = 1920, height = 1080;
constexpr hc::FilmScan3Geometry geometry{width, height};
constexpr size_t pixels = width * height, length = pixels * 4;
constexpr size_t limit = hc::FilmScan3SampleCapacity(pixels);
constexpr unsigned generations = 50;

void Check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

void Read(void* dst, size_t n) {
    Check(bool(std::cin.read(static_cast<char*>(dst), n)), "short input");
}

void End() {
    Check(std::cin.peek() == std::char_traits<char>::eof() && !std::cin.bad(), "trailing input");
}

void Write(const void* data, size_t n) {
    Check(bool(std::cout.write(static_cast<const char*>(data), n).flush()), "output");
}

std::string Sha(const void* data, size_t n) {
#ifdef _WIN32
    unsigned char hash[32];
    Check(n && n <= UINT32_MAX &&
          BCryptHash(BCRYPT_SHA256_ALG_HANDLE, nullptr, 0,
                     const_cast<PUCHAR>(static_cast<const unsigned char*>(data)),
                     static_cast<ULONG>(n), hash, sizeof(hash)) == 0, "SHA");
#else
    unsigned char hash[CC_SHA256_DIGEST_LENGTH];
    Check(n && n <= UINT32_MAX && CC_SHA256(data, CC_LONG(n), hash), "SHA");
#endif
    std::ostringstream s;
    s << std::hex << std::setfill('0');
    for (auto v : hash) s << std::setw(2) << unsigned(v);
    Check(s.good(), "digest");
    return s.str();
}

template<class T> void Array(const T& a) {
    std::cout << '[';
    bool first = true;
    for (auto x : a) {
        if (!first) std::cout << ',';
        first = false;
        std::cout << x;
    }
    std::cout << ']';
}

using State = std::array<uint64_t, 4>;

State Rate(const hc::FilmScan3State& s) {
    Check(s.fs_rate_limiter >= 0 && s.fs_overbitrate >= 0, "negative state");
    return {s.frame_index, unsigned(s.fs_rate_limiter), s.previous_sample_bytes, unsigned(s.fs_overbitrate)};
}

Image Submitted(const hc::Planes& planes) {
    Image result;
    result.reserve(2 * pixels);
    for (int c : {0, 2, 1}) {
        const auto& p = planes[c];
        Check(p.width == (c ? width / 2 : width) && p.height == height && p.stride == p.width &&
              p.pixels.size() == size_t(p.width) * height, "input layout");
        result.insert(result.end(), p.pixels.begin(), p.pixels.end());
    }
    Check(*std::max_element(result.begin(), result.end()) <= 1023, "input precision");
    return result;
}

hc::Planes Planes(const Image& input) {
    Check(input.size() == 2 * pixels && *std::max_element(input.begin(), input.end()) <= 1023, "p10");
    hc::Planes p{hc::Plane(width, height), hc::Plane(width / 2, height), hc::Plane(width / 2, height)};
    auto next = input.begin();
    for (int c : {0, 2, 1}) {
        auto& dst = p[c];
        Check(dst.stride == dst.width && dst.pixels.size() == size_t(dst.width) * height, "stride");
        std::copy_n(next, dst.pixels.size(), dst.pixels.begin());
        next += dst.pixels.size();
    }
    return p;
}

DecoderConfig Config() {
    DecoderConfig cfg;
    cfg.backend = DecodeBackend::CpuHost;
    cfg.maximum_width = width;
    cfg.maximum_height = height;
    cfg.slot_count = cfg.host_worker_count = 1;
    return cfg;
}

Image Decode(Decoder& decoder, const Bytes& packet, size_t& capacity) {
    DecodeRequest req;
    req.format = DecodePixelFormat::HostYUV422P10;
    req.range = DecodeRange::VideoSystems;
    req.orientation = DecodeOrientation::TopDown;
    req.matrix = DecodeMatrix::BT709;
    req.resolution = DecodeResolution::Full;
    DecodeError err{};
    const auto ticket = decoder.QueueDecode(packet.data(), packet.size(), req, &err);
    Check(ticket && err == DecodeError::None, "packet refused");
    const auto status = decoder.WaitForDecode(ticket);
    HostOutput out{};
    Check(status.state == DecodeState::Ready && status.error == DecodeError::None &&
          decoder.GetHostOutput(ticket, &out) && out.ticket.owner == ticket.owner &&
          out.ticket.value == ticket.value && out.width == width && out.height == height &&
          out.resolution == req.resolution && out.precision == 10 && out.plane_count == 3, "host output");
    const auto stats = decoder.MemoryStats();
    Check(stats.slot_count == 1 && !stats.device_bytes && !stats.pinned_host_bytes &&
          !stats.cuda_allocation_calls && stats.pageable_capacity_bytes >= length, "decoder storage");
    capacity = stats.pageable_capacity_bytes;
    Image image;
    image.reserve(2 * pixels);
    for (int c = 0; c < 3; ++c) {
        const auto& p = out.planes[c];
        Check(p.samples && uintptr_t(p.samples) % 16 == 0 && p.width == (c ? width / 2 : width) &&
              p.height == height && p.pitch_bytes == size_t(p.width) * 2, "decoded layout");
        image.insert(image.end(), p.samples, p.samples + p.width * p.height);
    }
    Check(decoder.ReleaseOutput(ticket), "release ticket");
    Check(*std::max_element(image.begin(), image.end()) <= 1023, "output precision");
    return image;
}

std::array<int64_t, 6> Difference(const uint16_t* a, const uint16_t* b, size_t count) {
    int64_t changed = 0, sum = 0, square = 0, low = 0, high = 0;
    int peak = 0;
    for (size_t i = 0; i < count; ++i) {
        const int d = int(a[i]) - int(b[i]);
        changed += d != 0;
        sum += d;
        square += d * d;
        peak = std::max(peak, std::abs(d));
        low += d && a[i] == 0;
        high += d && a[i] == 1023;
    }
    return {changed, sum, square, peak, low, high};
}

void Errors(const Image& image, const Image& reference) {
    std::cout << '[';
    size_t i = 0;
    for (const auto count : {pixels, pixels / 2, pixels / 2}) {
        if (i) std::cout << ',';
        Array(Difference(image.data() + i, reference.data() + i, count));
        i += count;
    }
    std::cout << ']';
}

long long Ns(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start).count();
}

uint64_t PeakResidentBytes() {
#ifdef _WIN32
    PROCESS_MEMORY_COUNTERS usage{};
    Check(GetProcessMemoryInfo(GetCurrentProcess(), &usage, sizeof(usage)) &&
          usage.PeakWorkingSetSize > 0, "working set");
    return usage.PeakWorkingSetSize;
#else
    rusage usage{};
    Check(getrusage(RUSAGE_SELF, &usage) == 0 && usage.ru_maxrss > 0, "RSS");
    return static_cast<uint64_t>(usage.ru_maxrss);
#endif
}

#ifndef _WIN32
void Equal(const hc::FilmScan3Frame& a, const hc::FilmScan3Frame& b) {
    Check(a.sample == b.sample && a.tables.quant == b.tables.quant && a.tables.scale == b.tables.scale &&
          Rate(a.state) == Rate(b.state) && hc::FilmScan3FullCoefficientHashesEqual(a, b), "encoder parity");
}

struct Devices {
    std::shared_ptr<hc::detail::Frontend> metal;
    std::shared_ptr<cl::FilmScanFrontend> opencl;

    void Open() {
        metal = hc::detail::MetalNativePlaneFrontend(geometry);
        opencl = std::make_shared<cl::FilmScanFrontend>(geometry, cl::DevicePolicy::GpuOnly);
        Check(metal && metal->Backend() == hc::detail::FrontendBackend::Metal &&
              opencl->stages().info().is_gpu, "GPU required");
    }

    void Report(unsigned n) const {
        const auto m = hc::detail::ReadMetalTiming(*metal);
        const auto c = opencl->stages().resources();
        Check(m.command_buffers == n && m.waits == n && m.wavelet_dispatches == 27 * n &&
              !m.color_dispatches && m.upload_copies == 3 * n && m.uploaded_bytes == length * n &&
              !m.overlapped_upload_copies && !m.readback_copies && !m.readback_bytes &&
              m.workspace_generation == 1 && m.buffer_allocations == 41, "Metal counters");
        Check(!opencl->stages().poisoned() && c.dispatches == 27 * n && c.reads == 54 * n &&
              c.buffers_created == 81 * n && !c.buffers_live && !c.bytes_live, "OpenCL counters");
        std::cout << ",\"metal\":[" << m.command_buffers << ',' << m.wavelet_dispatches << ','
                  << m.uploaded_bytes << ',' << m.peak_buffer_bytes << "],\"opencl\":["
                  << c.dispatches << ',' << c.reads << ',' << c.buffers_created << ',' << c.peak_bytes << ']';
    }
};
#endif

void Run(Decoder& decoder, hypercine::EncodingQuality quality, bool gpu) {
#ifdef _WIN32
    Check(!gpu, "Apple GPU mode unavailable");
#endif
    Order source, first;
    for (auto& f : source) {
        f.resize(2 * pixels);
        Read(f.data(), length);
    }
    Order previous = source;
#ifndef _WIN32
    Devices devices;
    if (gpu) devices.Open();
#endif
    for (unsigned n = 1; n <= generations; ++n) {
        // Recreate rate state once for each *complete* order. The devices
        // retain their allocations. Every encode and decode is synchronous.
        hc::FilmScan3Encoder cpu(geometry, hc::WaveletIsa::Scalar);
#ifndef _WIN32
        hc::FilmScan3Encoder metal, opencl;
#endif
        cpu.SetSessionQuality(quality);
        Check(cpu.wavelet_isa() == hc::WaveletIsa::Scalar, "CPU wavelet");
#ifndef _WIN32
        if (gpu) {
            hc::detail::FrontendAccess::Use(metal, devices.metal);
            hc::detail::FrontendAccess::Use(opencl, devices.opencl);
            metal.SetSessionQuality(quality);
            opencl.SetSessionQuality(quality);
        }
#endif
        Order next;
        for (unsigned i = 0; i < previous.size(); ++i) {
            const auto planes = Planes(previous[i]);
            const auto before = Rate(cpu.state());
            auto start = Clock::now();
            const auto frame = cpu.Encode(planes);
            const auto cpuNs = Ns(start);
            const auto after = Rate(cpu.state());
            Check(frame.coefficient_hash == hc::FilmScan3CoefficientHash::Full && !frame.sample.empty() &&
                  frame.sample.size() <= limit && Submitted(planes) == previous[i], "CPU encode");
            long long metalNs = 0, openclNs = 0;
#ifndef _WIN32
            if (gpu) {
                Check(Rate(metal.state()) == before && Rate(opencl.state()) == before, "initial state");
                start = Clock::now();
                const auto a = metal.Encode(planes);
                metalNs = Ns(start);
                Equal(frame, a);
                Check(Submitted(planes) == previous[i], "Metal input changed");
                start = Clock::now();
                const auto b = opencl.Encode(planes);
                openclNs = Ns(start);
                Equal(frame, b);
                Check(Rate(metal.state()) == after && Rate(opencl.state()) == after &&
                      Submitted(planes) == previous[i], "GPU state or input");
            }
#endif
            // All enabled encoders emitted this same complete packet. Decode
            // it twice here and compare a new process before accepting pixels.
            const Bytes packet(frame.sample.begin(), frame.sample.end());
            size_t capacity = 0, again = 0;
            start = Clock::now();
            auto cur = Decode(decoder, packet, capacity);
            const auto decodeNs = Ns(start);
            Check(Decode(decoder, packet, again) == cur && capacity == again &&
                  std::equal(packet.begin(), packet.end(), frame.sample.begin()), "persistent decoder");
            if (n == 1) first[i] = cur;
            const auto peakBytes = PeakResidentBytes();
            std::cout << "{\"n\":" << n << ",\"position\":" << i << ",\"quality\":" << int(cpu.session_quality())
                      << ",\"size\":" << packet.size() << ",\"capacity\":" << capacity
                      << ",\"rss\":" << peakBytes << ",\"ns\":[" << cpuNs << ',' << decodeNs << ','
                      << metalNs << ',' << openclNs << "],\"input\":\"" << Sha(previous[i].data(), length)
                      << "\",\"output\":\"" << Sha(cur.data(), length) << "\",\"before\":";
            Array(before);
            std::cout << ",\"used\":";
            Array(Rate(frame.state));
            std::cout << ",\"after\":";
            Array(after);
            std::cout << ",\"quant\":";
            Array(frame.tables.quant);
            std::cout << ",\"scale\":";
            Array(frame.tables.scale);
            std::cout << ",\"fnv64\":";
            Array(frame.coefficient_fnv64);
            std::cout << ",\"source\":";
            Errors(cur, source[i]);
            std::cout << ",\"first\":";
            Errors(cur, first[i]);
            std::cout << ",\"previous\":";
            Errors(cur, previous[i]);
#ifndef _WIN32
            if (gpu) devices.Report(4 * (n - 1) + i + 1);
#endif
            std::cout << "}\n";
            Write(packet.data(), packet.size());
            Image fresh(2 * pixels);
            Read(fresh.data(), length);
            Check(fresh == cur, "fresh decoder");
            next[i] = std::move(cur);
        }
        previous.swap(next);
    }
    End();
}
} // namespace

int main(int argc, char** argv) try {
#ifdef _WIN32
    // Do not translate CR/LF pairs or stop on 0x1a in a picture or packet.
    Check(_setmode(_fileno(stdin), _O_BINARY) != -1 &&
          _setmode(_fileno(stdout), _O_BINARY) != -1 &&
          _setmode(_fileno(stderr), _O_BINARY) != -1, "binary stdio");
#endif
    Check(argc >= 2, "mode");
    const std::string mode(argv[1]);
    if (mode == "controls" && argc == 2) {
        End();
        const uint16_t x[] = {101, 600, 0, 1023}, y[] = {100, 600, 3, 1023};
        Array(Difference(x, y, 4));
        std::cout << '\n';
        return std::cout ? 0 : 1;
    }
    if (mode == "prepare" && argc == 2) {
        Bytes bgra(4 * length);
        Read(bgra.data(), bgra.size());
        End();
        for (unsigned i = 0; i < 4; ++i) {
            const auto image = Submitted(hc::ConvertFilmScan3Bgra(
                bgra.data() + length * i, length, width, height, 4 * width));
            Write(image.data(), length);
        }
        return 0;
    }
    Decoder decoder(Config());
    Check(decoder.Initialize() == DecodeError::None && decoder.Capabilities().host_yuv422_p10, "CpuHost");
    if (mode == "repeat" && argc == 2) {
        uint32_t size = 0;
        Read(&size, sizeof(size));
        Check(size > 96 && size <= limit, "packet size");
        Bytes packet(size);
        Read(packet.data(), size);
        End();
        size_t capacity = 0;
        const auto image = Decode(decoder, packet, capacity);
        Write(image.data(), length);
        return 0;
    }
    Check(argc == 3 && (mode == "cpu" || mode == "apple"), "arguments");
    const std::string quality(argv[2]);
    Check(quality.size() == 1 && quality[0] >= '1' && quality[0] <= '6', "quality");
    Run(decoder, static_cast<hypercine::EncodingQuality>(quality[0] - '0'), mode == "apple");
    return 0;
} catch (const std::exception& e) {
    std::cerr << "FAIL " << e.what() << '\n';
    return 1;
}
