// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Wave 2 Q1/Q2/Q3 (#383): Windows 50-generation CUDA-vs-CPU Scalar exactness
// and drift probe. Compares E_CUDA(x[n]) vs E_CPU(x[n]) and decoded CpuHost
// Full output in native 10-bit {Y, Cr, Cb} domain at every generation.
// No external deps; zero edits to production headers or codec paths.
#include "hypercine/decoder.h"
#include "hypercine/filmscan3.h"
#include "../src/core/filmscan3_backend.h"
#include "../src/cuda/filmscan3_cuda_stats.h"

#include <algorithm>
#include <array>
#include <charconv>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace {
namespace hc = hypercine::standalone;
using namespace HyperCine;
using Raw = std::vector<uint16_t>; // Tight top-down Y, Cb, Cr (native 10-bit words).

constexpr uint32_t kSeed = 0x1337BEEFu;
constexpr int kCheckpoints[] = {1, 2, 5, 10, 25, 50};

void Require(bool ok, const std::string& msg) {
    if (!ok) throw std::runtime_error(msg);
}

int ParseInt(std::string_view text, int lo, int hi) {
    int v = 0;
    const auto* end = text.data() + text.size();
    const auto r = std::from_chars(text.data(), end, v);
    Require(r.ec == std::errc{} && r.ptr == end && v >= lo && v <= hi,
            "invalid integer argument: " + std::string(text));
    return v;
}

uint64_t Fnv64(const void* data, size_t bytes, uint64_t basis = 0xcbf29ce484222325ULL) {
    const auto* p = static_cast<const uint8_t*>(data);
    uint64_t h = basis;
    for (size_t i = 0; i < bytes; ++i) h = (h ^ p[i]) * 0x100000001b3ULL;
    return h;
}

struct Lcg {
    uint32_t s = kSeed;
    uint32_t Next() {
        s = s * 1664525u + 1013904223u;
        return s;
    }
};

// Public plane layout helpers: tight Y(W*H), Cb((W/2)*H), Cr((W/2)*H).
size_t PlaneOffset(int w, int h, int p) {
    const size_t y_n = size_t(w) * size_t(h);
    const size_t c_n = size_t(w / 2) * size_t(h);
    return p == 0 ? 0 : (p == 1 ? y_n : y_n + c_n);
}
size_t PlaneCount(int w, int h, int p) {
    return size_t(p == 0 ? w : w / 2) * size_t(h);
}
size_t FrameWords(int w, int h) { return size_t(w) * size_t(h) * 2; }

Raw MakePattern(int w, int h, std::string_view name, uint32_t seed_offset = 0) {
    Raw out(FrameWords(w, h), 0);
    Lcg rng{kSeed ^ seed_offset};
    for (int p = 0; p < 3; ++p) {
        const int pw = p == 0 ? w : w / 2;
        const size_t off = PlaneOffset(w, h, p);
        for (int y = 0; y < h; ++y) {
            for (int x = 0; x < pw; ++x) {
                int v = 512;
                if (name == "flat") {
                    v = p == 0 ? 500 : (p == 1 ? 440 : 580);
                } else if (name == "ramp") {
                    v = p == 0 ? (64 + (x * 876) / std::max(1, pw - 1))
                      : p == 1 ? (128 + (y * 768) / std::max(1, h - 1))
                               : (896 - (x * 640) / std::max(1, pw - 1));
                } else if (name == "edges") {
                    const int base = p == 0 ? (x < pw / 2 ? 120 : 880)
                                   : p == 1 ? (y < h / 2 ? 220 : 780)
                                            : (x < pw / 2 ? 740 : 260);
                    const int imp = ((x == pw / 4 && y == h / 4) ? 140
                                  : (x == 3 * pw / 4 && y == 3 * h / 4) ? -140 : 0);
                    v = base + imp;
                } else if (name == "checker") {
                    const bool hi = (((x / 8) + (y / 8)) & 1) != 0;
                    v = p == 0 ? (hi ? 940 : 64)
                      : p == 1 ? (hi ? 960 : 64)
                               : (hi ? 64 : 960);
                } else if (name == "noise") {
                    v = 384 + int(rng.Next() >> 24);
                } else if (name == "adaptive_diag") {
                    const int edge = (((x * 7) / pw + (y * 5) / h + p) & 1) ? 31 : -23;
                    const int ramp = p == 0 ? (110 + x * 520 / pw + y * 190 / h)
                                   : p == 1 ? (200 + y * 480 / h + x * 120 / pw)
                                            : (760 - x * 360 / pw - y * 140 / h);
                    v = ramp + edge + ((x == pw / 3 && y == h / 3) ? 120 : 0);
                } else {
                    throw std::runtime_error("unknown pattern: " + std::string(name));
                }
                out[off + size_t(y) * size_t(pw) + size_t(x)] =
                    static_cast<uint16_t>(std::clamp(v, 0, 1023));
            }
        }
    }
    return out;
}

// Public order {Y, Cb, Cr} -> wire order {Y, Cr, Cb}.
hc::Planes ToEncoderPlanes(const Raw& raw, int w, int h, bool swap_chroma) {
    hc::Planes planes{hc::Plane(w, h), hc::Plane(w / 2, h), hc::Plane(w / 2, h)};
    // pub 0 -> wire 0 (Y); pub 1 (Cb) -> wire 2; pub 2 (Cr) -> wire 1.
    const int map_normal[3] = {0, 2, 1};
    const int map_swap[3]   = {0, 1, 2};
    const int* mapping = swap_chroma ? map_swap : map_normal;
    for (int pub = 0; pub < 3; ++pub) {
        const int wire = mapping[pub];
        auto& dst = planes[wire];
        const int pw = dst.width;
        const size_t off = PlaneOffset(w, h, pub);
        for (int y = 0; y < h; ++y) {
            const uint16_t* srow = raw.data() + off + size_t(y) * size_t(pw);
            int16_t* drow = dst.pixels.data() + size_t(y) * size_t(dst.stride);
            for (int x = 0; x < pw; ++x) drow[x] = int16_t(srow[x]);
        }
    }
    return planes;
}

Raw DecodeFull(Decoder& decoder, const uint8_t* data, size_t size, int w, int h) {
    DecodeRequest req;
    req.format = DecodePixelFormat::HostYUV422P10;
    req.orientation = DecodeOrientation::TopDown;
    req.matrix = DecodeMatrix::BT709;
    req.range = DecodeRange::VideoSystems;
    req.resolution = DecodeResolution::Full;
    DecodeError err{};
    const auto ticket = decoder.QueueDecode(data, size, req, &err);
    Require(ticket && err == DecodeError::None &&
            decoder.WaitForDecode(ticket).state == DecodeState::Ready, "CpuHost decode failed");
    const auto stats = decoder.MemoryStats();
    Require(stats.slot_count == 1 && !stats.device_bytes && !stats.pinned_host_bytes &&
            !stats.cuda_allocation_calls, "unexpected decoder device storage");
    HostOutput out{};
    Require(decoder.GetHostOutput(ticket, &out) && out.width == w && out.height == h &&
            out.precision == 10 && out.plane_count == 3, "unexpected host output");
    Raw raw(FrameWords(w, h));
    for (int p = 0; p < 3; ++p) {
        const auto& pl = out.planes[p];
        const int pw = p == 0 ? w : w / 2;
        Require(pl.samples && uintptr_t(pl.samples) % 16 == 0 &&
                pl.width == pw && pl.height == h && pl.pitch_bytes % 16 == 0, "plane layout");
        const size_t pitch_w = pl.pitch_bytes / 2;
        const size_t off = PlaneOffset(w, h, p);
        for (int y = 0; y < h; ++y) {
            const uint16_t* row = pl.samples + size_t(y) * pitch_w;
            for (int x = 0; x < pw; ++x) {
                Require(row[x] <= 1023, "decoded sample out of p10 range");
                raw[off + size_t(y) * size_t(pw) + size_t(x)] = row[x];
            }
        }
    }
    Require(decoder.ReleaseOutput(ticket), "release failed");
    return raw;
}

struct PlaneMetrics {
    uint64_t changed = 0;
    int64_t sum_signed = 0;
    double sum_sq = 0.0;
    int max_abs = 0;
    uint64_t newly_zero = 0;
    uint64_t newly_1023 = 0;
};

std::array<PlaneMetrics, 3> CompareRaw(const Raw& cur, const Raw& ref, int w, int h) {
    std::array<PlaneMetrics, 3> out{};
    for (int p = 0; p < 3; ++p) {
        const size_t off = PlaneOffset(w, h, p);
        const size_t n = PlaneCount(w, h, p);
        auto& m = out[p];
        for (size_t i = 0; i < n; ++i) {
            const int c = cur[off + i];
            const int r = ref[off + i];
            const int d = c - r;
            if (d != 0) {
                ++m.changed;
                if (c == 0 && r != 0) ++m.newly_zero;
                if (c == 1023 && r != 1023) ++m.newly_1023;
            }
            const int a = d < 0 ? -d : d;
            if (a > m.max_abs) m.max_abs = a;
            m.sum_signed += d;
            m.sum_sq += double(d) * double(d);
        }
    }
    return out;
}

bool SameState(const hc::FilmScan3State& a, const hc::FilmScan3State& b) {
    return a.frame_index == b.frame_index &&
           a.fs_rate_limiter == b.fs_rate_limiter &&
           a.previous_sample_bytes == b.previous_sample_bytes &&
           a.fs_overbitrate == b.fs_overbitrate;
}

void PrintMetricsJson(const std::array<PlaneMetrics, 3>& ms, int w, int h) {
    std::cout << '[';
    for (int p = 0; p < 3; ++p) {
        if (p) std::cout << ',';
        const double n = double(PlaneCount(w, h, p));
        const double bias = double(ms[p].sum_signed) / n;
        const double mse = ms[p].sum_sq / n;
        const double psnr = mse == 0.0 ? -1.0 : 10.0 * std::log10((1023.0 * 1023.0) / mse);
        std::cout << "{\"chg\":" << ms[p].changed
                  << ",\"bias\":" << bias
                  << ",\"max\":" << ms[p].max_abs
                  << ",\"psnr\":" << psnr
                  << ",\"z\":" << ms[p].newly_zero
                  << ",\"hi\":" << ms[p].newly_1023 << '}';
    }
    std::cout << ']';
}

struct Options {
    std::string series = "fixed";
    std::string pattern = "edges";
    int width = 128;
    int height = 64;
    int quality = 6;
    int gens = 50;
    bool fault_reuse_x0 = false;
    int fault_drift_at = 0;
    bool fault_swap_chroma = false;
};

Options ParseArgs(int argc, char** argv) {
    Options o;
    for (int i = 1; i < argc; ++i) {
        const std::string_view a(argv[i]);
        auto next = [&]() -> std::string_view {
            Require(i + 1 < argc, "missing value for " + std::string(a));
            return argv[++i];
        };
        if (a == "--series") o.series = std::string(next());
        else if (a == "--pattern") o.pattern = std::string(next());
        else if (a == "--width") o.width = ParseInt(next(), 64, 1920);
        else if (a == "--height") o.height = ParseInt(next(), 64, 1088);
        else if (a == "--quality") o.quality = ParseInt(next(), 1, 6);
        else if (a == "--gens") o.gens = ParseInt(next(), 1, 50);
        else if (a == "--fault-reuse-x0") o.fault_reuse_x0 = true;
        else if (a == "--fault-drift-at") o.fault_drift_at = ParseInt(next(), 1, 50);
        else if (a == "--fault-swap-chroma") o.fault_swap_chroma = true;
        else throw std::runtime_error("unknown flag: " + std::string(a));
    }
    Require(o.series == "fixed" || o.series == "adaptive", "invalid series");
    return o;
}
} // namespace

int main(int argc, char** argv) try {
    const auto opt = ParseArgs(argc, argv);
    const int frames_per_gen = (opt.series == "adaptive") ? 2 : 1;
    const hc::FilmScan3Geometry geom{opt.width, opt.height};
    const auto quality = static_cast<hypercine::EncodingQuality>(opt.quality);

    // Build initial generation-0 inputs.
    std::vector<Raw> x0;
    if (opt.series == "fixed") {
        x0.push_back(MakePattern(opt.width, opt.height, opt.pattern, 0));
    } else {
        x0.push_back(MakePattern(opt.width, opt.height, "noise", uint32_t(opt.quality * 97)));
        x0.push_back(MakePattern(opt.width, opt.height, "adaptive_diag", 0x55AAu));
    }

    DecoderConfig dcfg;
    dcfg.backend = DecodeBackend::CpuHost;
    dcfg.maximum_width = opt.width;
    dcfg.maximum_height = opt.height;
    dcfg.slot_count = 1;
    dcfg.host_worker_count = 1;
    Decoder decoder(dcfg);
    Require(decoder.Initialize() == DecodeError::None && decoder.Capabilities().host_yuv422_p10,
            "CpuHost unavailable");

    // Shared CUDA frontend verifying physical GPU execution (6 dispatches/frame).
    auto cuda_fe = hc::detail::CudaSessionFrontend(geom);
    Require(cuda_fe && cuda_fe->Backend() == hc::detail::FrontendBackend::Cuda,
            "CUDA frontend unavailable");
    const uint64_t cuda_start_disp = hc::detail::CudaSpatialDispatchCount(*cuda_fe);
    uint64_t expected_disp = cuda_start_disp;
    const std::string gpu_name = cuda_fe->DeviceName();

    std::vector<Raw> cur_cpu = x0;
    std::vector<Raw> cur_gpu = x0;
    std::vector<Raw> x1(frames_per_gen);
    std::vector<std::vector<Raw>> history;
    history.push_back(x0);

    // Adaptive series uses persistent sessions across all frames & generations.
    hc::FilmScan3Encoder adap_cpu(geom, hc::WaveletIsa::Scalar);
    hc::FilmScan3Encoder adap_gpu(geom, hc::WaveletIsa::Scalar);
    if (opt.series == "adaptive") {
        adap_cpu.SetSessionQuality(quality);
        adap_gpu.SetSessionQuality(quality);
        hc::detail::FrontendAccess::Use(adap_gpu, cuda_fe);
    }

    uint64_t cpu_gpu_mismatches = 0;
    uint64_t packet_mismatches = 0;
    uint64_t coeff_mismatches = 0;
    uint64_t state_mismatches = 0;
    uint64_t total_frames = 0;
    uint64_t min_bytes = std::numeric_limits<uint64_t>::max(), max_bytes = 0;
    double min_fs3_psnr = std::numeric_limits<double>::infinity();
    int first_repeat_at = -1, repeat_from = -1;
    std::string first_mismatch;
    uint64_t chain_hash = 0xcbf29ce484222325ULL;
    std::cout.precision(6);
    std::cout << std::fixed;
    std::cout << "{\"series\":\"" << opt.series << "\",\"pattern\":\"" << opt.pattern
              << "\",\"width\":" << opt.width << ",\"height\":" << opt.height
              << ",\"quality\":" << opt.quality << ",\"gens\":" << opt.gens
              << ",\"gpu\":\"" << gpu_name << "\",\"checkpoints\":[";
    bool first_cp = true;

    for (int g = 1; g <= opt.gens; ++g) {
        std::vector<Raw> next_cpu(frames_per_gen);
        std::vector<Raw> next_gpu(frames_per_gen);
        const bool is_cp = std::find(std::begin(kCheckpoints), std::end(kCheckpoints), g) != std::end(kCheckpoints);
        std::vector<std::array<PlaneMetrics, 3>> cp_src(frames_per_gen), cp_fst(frames_per_gen), cp_prv(frames_per_gen);

        for (int f = 0; f < frames_per_gen; ++f) {
            const Raw& in_cpu = (opt.fault_reuse_x0 && g >= 2) ? x0[f] : cur_cpu[f];
            const Raw& in_gpu = (opt.fault_reuse_x0 && g >= 2) ? x0[f] : cur_gpu[f];
            const auto enc_in_cpu = ToEncoderPlanes(in_cpu, opt.width, opt.height, false);
            const auto enc_in_gpu = ToEncoderPlanes(in_gpu, opt.width, opt.height, opt.fault_swap_chroma);

            hc::FilmScan3Frame fc, fg;
            hc::FilmScan3State sc_after, sg_after;
            if (opt.series == "fixed") {
                hc::FilmScan3Encoder ec(geom, hc::WaveletIsa::Scalar);
                hc::FilmScan3Encoder eg(geom, hc::WaveletIsa::Scalar);
                ec.SetSessionQuality(quality);
                eg.SetSessionQuality(quality);
                hc::detail::FrontendAccess::Use(eg, cuda_fe);
                fc = ec.Encode(enc_in_cpu);
                fg = eg.Encode(enc_in_gpu);
                sc_after = ec.state();
                sg_after = eg.state();
            } else {
                fc = adap_cpu.Encode(enc_in_cpu);
                fg = adap_gpu.Encode(enc_in_gpu);
                sc_after = adap_cpu.state();
                sg_after = adap_gpu.state();
            }

            expected_disp += 6;
            const uint64_t actual_disp = hc::detail::CudaSpatialDispatchCount(*cuda_fe);
            Require(actual_disp == expected_disp,
                    "CUDA dispatch count mismatch (CPU fallback?)");
            ++total_frames;

            const uint64_t sz = fc.sample.size();
            min_bytes = std::min(min_bytes, sz);
            max_bytes = std::max(max_bytes, sz);
            if (fc.sample != fg.sample) ++packet_mismatches;
            if (fc.coefficient_fnv64 != fg.coefficient_fnv64) ++coeff_mismatches;
            if (!SameState(fc.state, fg.state) || !SameState(sc_after, sg_after)) ++state_mismatches;

            Raw dc = DecodeFull(decoder, fc.sample.data(), fc.sample.size(), opt.width, opt.height);
            Raw dg = DecodeFull(decoder, fg.sample.data(), fg.sample.size(), opt.width, opt.height);
            if (opt.fault_drift_at == g && f == 0) {
                const size_t at = PlaneOffset(opt.width, opt.height, 1) + 4u * size_t(opt.width / 2) + 4u;
                dg[at] = uint16_t((dg[at] + 1) & 1023u);
            }
            if (dc != dg) {
                ++cpu_gpu_mismatches;
                if (first_mismatch.empty()) {
                    for (int p = 0; p < 3 && first_mismatch.empty(); ++p) {
                        const size_t off = PlaneOffset(opt.width, opt.height, p);
                        const int pw = p == 0 ? opt.width : opt.width / 2;
                        for (int y = 0; y < opt.height && first_mismatch.empty(); ++y) {
                            for (int x = 0; x < pw; ++x) {
                                const size_t i = off + size_t(y) * size_t(pw) + size_t(x);
                                if (dc[i] != dg[i]) {
                                    first_mismatch = "g=" + std::to_string(g) + " f=" + std::to_string(f) +
                                                     " p=" + std::to_string(p) + " x=" + std::to_string(x) +
                                                     " y=" + std::to_string(y) + " cpu=" + std::to_string(dc[i]) +
                                                     " gpu=" + std::to_string(dg[i]);
                                    break;
                                }
                            }
                        }
                    }
                }
            }
            chain_hash = Fnv64(fc.sample.data(), fc.sample.size(), chain_hash);
            chain_hash = Fnv64(dg.data(), dg.size() * 2, chain_hash);

            if (g == 1) x1[f] = dc;
            if (is_cp || opt.quality == 6) {
                const auto ms = CompareRaw(dg, x0[f], opt.width, opt.height);
                if (opt.quality == 6) {
                    for (int p = 0; p < 3; ++p) {
                        const double n = double(PlaneCount(opt.width, opt.height, p));
                        const double mse = ms[p].sum_sq / n;
                        if (mse > 0.0) min_fs3_psnr = std::min(min_fs3_psnr, 10.0 * std::log10((1023.0 * 1023.0) / mse));
                    }
                }
                if (is_cp) {
                    cp_src[f] = ms;
                    cp_fst[f] = CompareRaw(dg, x1[f], opt.width, opt.height);
                    cp_prv[f] = CompareRaw(dg, cur_gpu[f], opt.width, opt.height);
                }
            }
            next_cpu[f] = std::move(dc);
            next_gpu[f] = std::move(dg);
        }

        if (first_repeat_at < 0) {
            for (size_t prev = 0; prev < history.size(); ++prev) {
                bool eq = true;
                for (int f = 0; f < frames_per_gen; ++f) {
                    if (history[prev][f] != next_gpu[f]) { eq = false; break; }
                }
                if (eq) { first_repeat_at = g; repeat_from = int(prev); break; }
            }
        }
        history.push_back(next_gpu);
        cur_cpu = std::move(next_cpu);
        cur_gpu = std::move(next_gpu);

        if (is_cp) {
            if (!first_cp) std::cout << ',';
            first_cp = false;
            std::cout << "{\"g\":" << g << ",\"frames\":[";
            for (int f = 0; f < frames_per_gen; ++f) {
                if (f) std::cout << ',';
                std::cout << "{\"src\":"; PrintMetricsJson(cp_src[f], opt.width, opt.height);
                std::cout << ",\"fst\":"; PrintMetricsJson(cp_fst[f], opt.width, opt.height);
                std::cout << ",\"prv\":"; PrintMetricsJson(cp_prv[f], opt.width, opt.height);
                std::cout << '}';
            }
            std::cout << "]}";
        }
    }

    const int period = first_repeat_at >= 0 ? (first_repeat_at - repeat_from) : 0;
    const uint64_t total_disp = expected_disp - cuda_start_disp;
    std::cout << "],\"total_frames\":" << total_frames
              << ",\"cuda_dispatches\":" << total_disp
              << ",\"min_bytes\":" << min_bytes
              << ",\"max_bytes\":" << max_bytes
              << ",\"cpu_gpu_mismatches\":" << cpu_gpu_mismatches
              << ",\"packet_mismatches\":" << packet_mismatches
              << ",\"coeff_mismatches\":" << coeff_mismatches
              << ",\"state_mismatches\":" << state_mismatches
              << ",\"first_repeat_from\":" << repeat_from
              << ",\"first_repeat_at\":" << first_repeat_at
              << ",\"period\":" << period
              << ",\"min_fs3_psnr\":" << (std::isinf(min_fs3_psnr) ? -1.0 : min_fs3_psnr)
              << ",\"chain_fnv64\":\"" << std::hex << chain_hash << std::dec << '"'
              << ",\"first_mismatch\":\"" << first_mismatch << "\"}\n";
    if (cpu_gpu_mismatches || packet_mismatches || coeff_mismatches || state_mismatches)
        return 3;
    return 0;
} catch (const std::exception& e) {
    std::cerr << "FAIL: " << e.what() << '\n';
    return 1;
}
