// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// Experimental internal chain. Not a public decoder, not a public API, and not
// a second inverse kernel. It calls the existing one-level entries only.
// A prescale-0 stage returns to its input when the lowpass sum still fits in
// int16. Prescale 2 does not, and a saturated lowpass does not either. The
// picture compared here is the CPU reconstruction, not the source frame.

#include "metal_inverse.h"
#include "metal_inverse_experimental.h"
#include "hypercine/filmscan3.h"
#include "hypercine/standalone.h"
#include "hypercine/wavelet.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {
using hypercine::standalone::ConvertFilmScan3Bgra;
using hypercine::standalone::ForwardLevel;
using hypercine::standalone::Plane;
using hypercine::standalone::WaveletIsa;
using hypercine::standalone::WaveletLevel;
using hypercine::detail::MetalInverseDevicePresent;
using hypercine::detail::MetalInverseSpatial2D;

void Fail(const std::string& message) { throw std::runtime_error(message); }

int Term(int pixel, int coeff) {
    const long long product = static_cast<long long>(pixel) * coeff;
    if (product >= 0) return static_cast<int>(product / 512);
    return static_cast<int>(-(((-product) + 511) / 512));
}

int Code(int r, int g, int b, int c0, int c1, int c2, int offset) {
    const int value = Term(r, c0) + Term(g, c1) + Term(b, c2);
    const int scaled = 4 * value + offset;
    return scaled >= 0 ? scaled / 16 : -(((-scaled) + 15) / 16);
}

int Luma(int r, int g, int b) { return Code(r, g, b, 1499, 5029, 507, 1024); }
int CrOf(int r, int g, int b) { return Code(r, g, b, 3596, -3268, -327, 8192); }
int CbOf(int r, int g, int b) { return Code(r, g, b, -827, -2768, 3596, 8192); }

struct Rgb { int r = 0, g = 0, b = 0; bool exact = false; };

std::array<std::vector<int>, 400> BluesForLumaNeed() {
    std::array<std::vector<int>, 400> table;
    for (int b = 0; b < 256; ++b) {
        const int need = Term(b, 507);
        if (need < 0 || need >= static_cast<int>(table.size())) Fail("luma term left the table");
        table[static_cast<std::size_t>(need)].push_back(b);
    }
    return table;
}

Rgb InvertCode(int y, int cr, int cb, const std::array<std::vector<int>, 400>& blues) {
    // (4*v + 1024) / 16 collapses four consecutive luma sums onto one code.
    int hits = 0;
    Rgb found;
    for (int extra = 0; extra < 4; ++extra) {
        const int value = 4 * (y - 64) + extra;
        for (int r = 0; r < 256; ++r) {
            const int red = Term(r, 1499);
            for (int g = 0; g < 256; ++g) {
                const int need = value - red - Term(g, 5029);
                if (need < 0 || need >= static_cast<int>(blues.size())) continue;
                for (int b : blues[static_cast<std::size_t>(need)]) {
                    if (CrOf(r, g, b) != cr || CbOf(r, g, b) != cb || Luma(r, g, b) != y) continue;
                    ++hits;
                    found = Rgb{r, g, b, true};
                    if (hits > 1) return Rgb{};
                }
            }
        }
    }
    return hits == 1 ? found : Rgb{};
}

std::size_t Differ(const Plane& a, const Plane& b) {
    if (a.width != b.width || a.height != b.height) Fail("plane shape diverged");
    std::size_t n = 0;
    for (int y = 0; y < a.height; ++y)
        for (int x = 0; x < a.width; ++x)
            if (a.pixels[static_cast<std::size_t>(y) * a.stride + x] !=
                b.pixels[static_cast<std::size_t>(y) * b.stride + x]) ++n;
    return n;
}

bool HitsRail(const Plane& plane) {
    for (int y = 0; y < plane.height; ++y)
        for (int x = 0; x < plane.width; ++x) {
            const int sample = plane.pixels[static_cast<std::size_t>(y) * plane.stride + x];
            if (sample == 32767 || sample == -32768) return true;
        }
    return false;
}

Plane InverseLevel(const Plane& ll, const Plane& lh, const Plane& hl, const Plane& hh, bool metal) {
    if (ll.width != lh.width || ll.width != hl.width || ll.width != hh.width ||
        ll.height != lh.height || ll.height != hl.height || ll.height != hh.height)
        Fail("band shape diverged");
    Plane dst(ll.width * 2, ll.height * 2);
    const auto status = metal
        ? MetalInverseSpatial2D(ll.pixels.data(), ll.stride, lh.pixels.data(), lh.stride,
                                hl.pixels.data(), hl.stride, hh.pixels.data(), hh.stride,
                                ll.width, ll.height, dst.pixels.data(), dst.stride)
        : HyperCine_InverseSpatial2D_CPU(ll.pixels.data(), ll.stride, lh.pixels.data(), lh.stride,
                                         hl.pixels.data(), hl.stride, hh.pixels.data(), hh.stride,
                                         ll.width, ll.height, dst.pixels.data(), dst.stride);
    if (status != HYPERCINE_STATUS_SUCCESS) Fail(metal ? "Metal inverse failed" : "CPU inverse failed");
    return dst;
}

void RequireSame(const std::string& stage, const Plane& cpu, const Plane& metal) {
    const auto n = Differ(cpu, metal);
    if (n) Fail(stage + " Metal diverged from CPU at " + std::to_string(n) + " samples");
}

WaveletLevel Forward(const Plane& plane, int prescale) {
    return ForwardLevel(plane, prescale, WaveletIsa::Scalar);
}

struct Picture {
    std::vector<uint8_t> bgra;
    std::size_t unresolved = 0;
};

Picture ToBgra(const Plane& y, const Plane& cr, const Plane& cb, const std::array<std::vector<int>, 400>& blues) {
    if (cr.width * 2 != y.width || cb.width != cr.width || cr.height != y.height || cb.height != y.height)
        Fail("reconstructed color planes are not 4:2:2");
    Picture out;
    out.bgra.assign(static_cast<std::size_t>(y.width) * y.height * 4u, 0);
    for (int row = 0; row < y.height; ++row) {
        const int image_row = y.height - 1 - row;
        for (int x = 0; x < y.width; ++x) {
            const int chroma_x = x / 2;
            const Rgb rgb = InvertCode(
                y.pixels[static_cast<std::size_t>(row) * y.stride + x],
                cr.pixels[static_cast<std::size_t>(row) * cr.stride + chroma_x],
                cb.pixels[static_cast<std::size_t>(row) * cb.stride + chroma_x], blues);
            auto* pixel = out.bgra.data() + (static_cast<std::size_t>(image_row) * y.width + x) * 4u;
            if (!rgb.exact) { ++out.unresolved; continue; }
            pixel[0] = static_cast<uint8_t>(rgb.b);
            pixel[1] = static_cast<uint8_t>(rgb.g);
            pixel[2] = static_cast<uint8_t>(rgb.r);
            pixel[3] = 255;
        }
    }
    return out;
}

std::size_t ImageDiffer(const std::vector<uint8_t>& a, const std::vector<uint8_t>& b) {
    if (a.size() != b.size()) Fail("image size diverged");
    std::size_t n = 0;
    for (std::size_t i = 0; i < a.size(); i += 4)
        if (a[i] != b[i] || a[i + 1] != b[i + 1] || a[i + 2] != b[i + 2] || a[i + 3] != b[i + 3]) ++n;
    return n;
}


void CheckResident(const std::string& name, const WaveletLevel* const* waves, const Plane* const* expect, int count) {
    Plane snaps[3] = {Plane(1, 1), Plane(1, 1), Plane(1, 1)};
    hypercine::detail::MetalInverseChainLevel levels[3] = {};
    for (int i = 0; i < count; ++i) {
        snaps[i] = Plane(expect[i]->width, expect[i]->height);
        auto& level = levels[i];
        level = {};
        if (i == 0) {
            level.ll = waves[i]->bands[0].pixels.data();
            level.ll_stride = waves[i]->bands[0].stride;
        }
        level.lh = waves[i]->bands[1].pixels.data();
        level.lh_stride = waves[i]->bands[1].stride;
        level.hl = waves[i]->bands[2].pixels.data();
        level.hl_stride = waves[i]->bands[2].stride;
        level.hh = waves[i]->bands[3].pixels.data();
        level.hh_stride = waves[i]->bands[3].stride;
        level.width = waves[i]->bands[0].width;
        level.height = waves[i]->bands[0].height;
        level.snapshot = snaps[i].pixels.data();
        level.snapshot_stride = snaps[i].stride;
    }
    if (hypercine::detail::MetalInverseExperimentalChain(levels, count) != HYPERCINE_STATUS_SUCCESS)
        Fail(name + " resident chain failed");
    for (int i = 0; i < count; ++i)
        if (Differ(snaps[i], *expect[i]))
            Fail(name + " resident stage " + std::to_string(i) + " diverged from CPU");
}

double Median(double* values, int count) {
    std::sort(values, values + count);
    return values[count / 2];
}

void BenchResident(int width, int height) {
    Plane source(width, height);
    for (int y = 0; y < height; ++y)
        for (int x = 0; x < width; ++x)
            source.pixels[static_cast<std::size_t>(y) * source.stride + x] =
                static_cast<int16_t>(((x * 17 + y * 3) & 4095) - 1500);
    const WaveletLevel fine = Forward(source, 0);
    const WaveletLevel middle = Forward(fine.bands[0], 0);
    const WaveletLevel coarse = Forward(middle.bands[0], 0);
    Plane host_low(coarse.bands[0].width * 2, coarse.bands[0].height * 2);
    Plane host_mid(middle.bands[0].width * 2, middle.bands[0].height * 2);
    Plane host_color(width, height);
    auto host_once = [&]() {
        auto run = [](const Plane& ll, const Plane& lh, const Plane& hl, const Plane& hh, Plane& dst) {
            if (hypercine::detail::MetalInverseSpatial2D(
                    ll.pixels.data(), ll.stride, lh.pixels.data(), lh.stride, hl.pixels.data(), hl.stride,
                    hh.pixels.data(), hh.stride, ll.width, ll.height, dst.pixels.data(), dst.stride) !=
                HYPERCINE_STATUS_SUCCESS)
                Fail("host bench inverse failed");
        };
        run(coarse.bands[0], coarse.bands[1], coarse.bands[2], coarse.bands[3], host_low);
        run(host_low, middle.bands[1], middle.bands[2], middle.bands[3], host_mid);
        run(host_mid, fine.bands[1], fine.bands[2], fine.bands[3], host_color);
    };
    auto resident_once = [&](Plane& low, Plane& mid, Plane& color) {
        const WaveletLevel* waves[] = {&coarse, &middle, &fine};
        hypercine::detail::MetalInverseChainLevel levels[3] = {};
        Plane* snaps[] = {&low, &mid, &color};
        for (int i = 0; i < 3; ++i) {
            auto& level = levels[i];
            level = {};
            if (i == 0) {
                level.ll = waves[i]->bands[0].pixels.data();
                level.ll_stride = waves[i]->bands[0].stride;
            }
            level.lh = waves[i]->bands[1].pixels.data();
            level.lh_stride = waves[i]->bands[1].stride;
            level.hl = waves[i]->bands[2].pixels.data();
            level.hl_stride = waves[i]->bands[2].stride;
            level.hh = waves[i]->bands[3].pixels.data();
            level.hh_stride = waves[i]->bands[3].stride;
            level.width = waves[i]->bands[0].width;
            level.height = waves[i]->bands[0].height;
            level.snapshot = snaps[i]->pixels.data();
            level.snapshot_stride = snaps[i]->stride;
        }
        if (hypercine::detail::MetalInverseExperimentalChain(levels, 3) != HYPERCINE_STATUS_SUCCESS)
            Fail("resident bench failed");
    };
    host_once();
    Plane low(coarse.bands[0].width * 2, coarse.bands[0].height * 2);
    Plane mid(middle.bands[0].width * 2, middle.bands[0].height * 2);
    Plane color(width, height);
    const auto cold_began = std::chrono::steady_clock::now();
    resident_once(low, mid, color);
    const double cold_ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - cold_began).count();
    if (Differ(host_low, low) || Differ(host_mid, mid) || Differ(host_color, color))
        Fail("cold resident stages diverged");
    constexpr int kIters = 7;
    double host_ms[kIters] = {};
    double resident_ms[kIters] = {};
    for (int i = 0; i < kIters; ++i) {
        const auto t0 = std::chrono::steady_clock::now();
        host_once();
        host_ms[i] = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
        const auto t1 = std::chrono::steady_clock::now();
        resident_once(low, mid, color);
        resident_ms[i] = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t1).count();
        if (i == 0 && (Differ(host_low, low) || Differ(host_mid, mid) || Differ(host_color, color)))
            Fail("reused resident stages diverged");
    }
    std::cout << "resident bench " << width << "x" << height
              << " cold_ms=" << cold_ms
              << " host_median_ms=" << Median(host_ms, kIters)
              << " resident_median_ms=" << Median(resident_ms, kIters)
              << " iters=" << kIters << '\n';
}

}  // namespace

int main() {
    try {
        if (!MetalInverseDevicePresent()) {
            std::cerr << "SKIP: no Metal device\n";
            return 77;
        }
        if (hypercine::detail::MetalInverseExperimentalChain(nullptr, 1) != HYPERCINE_STATUS_INVALID_ARGUMENT)
            Fail("chain accepted a null level list");
        {
            Plane band(8, 8);
            Plane marker(16, 16);
            for (int16_t& sample : marker.pixels) sample = 0x1111;
            hypercine::detail::MetalInverseChainLevel bad[2] = {};
            bad[0].ll = band.pixels.data();
            bad[0].ll_stride = band.stride;
            bad[0].lh = band.pixels.data();
            bad[0].lh_stride = band.stride;
            bad[0].hl = band.pixels.data();
            bad[0].hl_stride = band.stride;
            bad[0].hh = band.pixels.data();
            bad[0].hh_stride = band.stride;
            bad[0].width = 8;
            bad[0].height = 8;
            bad[0].snapshot = marker.pixels.data();
            bad[0].snapshot_stride = marker.stride;
            bad[1] = bad[0];
            bad[1].ll = nullptr;
            bad[1].width = 8;
            if (hypercine::detail::MetalInverseExperimentalChain(bad, 2) != HYPERCINE_STATUS_INVALID_ARGUMENT)
                Fail("chain accepted a level that does not double");
            for (int16_t sample : marker.pixels)
                if (sample != 0x1111) Fail("rejected chain wrote a snapshot");
        }

        const auto blues = BluesForLumaNeed();
        for (int r = 0; r < 256; r += 17)
            for (int g = 0; g < 256; g += 19)
                for (int b = 0; b < 256; b += 23) {
                    const Rgb back = InvertCode(Luma(r, g, b), CrOf(r, g, b), CbOf(r, g, b), blues);
                    if (!back.exact || back.r != r || back.g != g || back.b != b)
                        Fail("CG709 inverse missed a source triple");
                }

        constexpr int kWidth = 128;
        constexpr int kHeight = 48;
        const std::size_t stride = static_cast<std::size_t>(kWidth) * 4u;
        std::vector<uint8_t> source(stride * kHeight);
        for (int y = 0; y < kHeight; ++y)
            for (int x = 0; x < kWidth; ++x) {
                auto* p = source.data() + static_cast<std::size_t>(y) * stride + static_cast<std::size_t>(x) * 4u;
                p[0] = static_cast<uint8_t>(x * 3 + y);
                p[1] = static_cast<uint8_t>(40 + x + y * 2);
                p[2] = static_cast<uint8_t>(200 - x + y);
                p[3] = 255;
            }
        const auto planes = ConvertFilmScan3Bgra(source.data(), source.size(), kWidth, kHeight, stride);
        for (int y = 0; y < kHeight; ++y)
            for (int x = 0; x < kWidth; x += 2) {
                const auto* p = source.data() + static_cast<std::size_t>(kHeight - 1 - y) * stride + static_cast<std::size_t>(x) * 4u;
                if (planes[0].pixels[static_cast<std::size_t>(y) * planes[0].stride + x] != Luma(p[2], p[1], p[0]) ||
                    planes[1].pixels[static_cast<std::size_t>(y) * planes[1].stride + x / 2] != CrOf(p[2], p[1], p[0]) ||
                    planes[2].pixels[static_cast<std::size_t>(y) * planes[2].stride + x / 2] != CbOf(p[2], p[1], p[0]))
                    Fail("color formula diverged from ConvertFilmScan3Bgra");
            }

        Plane exact_cpu[3] = {Plane(1, 1), Plane(1, 1), Plane(1, 1)};
        Plane exact_metal[3] = {Plane(1, 1), Plane(1, 1), Plane(1, 1)};
        Plane lossy_cpu[3] = {Plane(1, 1), Plane(1, 1), Plane(1, 1)};
        Plane lossy_metal[3] = {Plane(1, 1), Plane(1, 1), Plane(1, 1)};
        const char* names[] = {"Y", "Cr", "Cb"};
        for (int c = 0; c < 3; ++c) {
            const WaveletLevel fine = Forward(planes[c], 0);
            const WaveletLevel middle = Forward(fine.bands[0], 0);
            const Plane cpu_mid = InverseLevel(middle.bands[0], middle.bands[1], middle.bands[2], middle.bands[3], false);
            const Plane metal_mid = InverseLevel(middle.bands[0], middle.bands[1], middle.bands[2], middle.bands[3], true);
            RequireSame(std::string(names[c]) + " two-level lowpass", cpu_mid, metal_mid);
            if (Differ(cpu_mid, fine.bands[0])) Fail(std::string(names[c]) + " two-level lowpass did not return");
            exact_cpu[c] = InverseLevel(cpu_mid, fine.bands[1], fine.bands[2], fine.bands[3], false);
            exact_metal[c] = InverseLevel(metal_mid, fine.bands[1], fine.bands[2], fine.bands[3], true);
            RequireSame(std::string(names[c]) + " two-level color", exact_cpu[c], exact_metal[c]);
            if (Differ(exact_cpu[c], planes[c])) Fail(std::string(names[c]) + " two-level color plane did not return");

            // FilmScan shape: prescale 0, then 2, then 0. The third lowpass is a
            // sum of sums and can hit int16. That stage is not invertible.
            const WaveletLevel film_fine = Forward(planes[c], 0);
            const WaveletLevel film_middle = Forward(film_fine.bands[0], 2);
            const WaveletLevel film_coarse = Forward(film_middle.bands[0], 0);
            const Plane cpu_coarse = InverseLevel(film_coarse.bands[0], film_coarse.bands[1], film_coarse.bands[2], film_coarse.bands[3], false);
            const Plane metal_coarse = InverseLevel(film_coarse.bands[0], film_coarse.bands[1], film_coarse.bands[2], film_coarse.bands[3], true);
            RequireSame(std::string(names[c]) + " coarse", cpu_coarse, metal_coarse);
            const auto coarse_gap = Differ(cpu_coarse, film_middle.bands[0]);
            const bool saturated = HitsRail(film_coarse.bands[0]) || HitsRail(film_coarse.bands[1]) ||
                                   HitsRail(film_coarse.bands[2]) || HitsRail(film_coarse.bands[3]);
            if (coarse_gap && !saturated)
                Fail(std::string(names[c]) + " coarse stage missed its input without saturation");
            const Plane cpu_prescale = InverseLevel(film_middle.bands[0], film_middle.bands[1], film_middle.bands[2], film_middle.bands[3], false);
            const Plane metal_prescale = InverseLevel(film_middle.bands[0], film_middle.bands[1], film_middle.bands[2], film_middle.bands[3], true);
            RequireSame(std::string(names[c]) + " prescale", cpu_prescale, metal_prescale);
            if (!Differ(cpu_prescale, film_fine.bands[0]))
                Fail(std::string(names[c]) + " prescale-2 stage matched its source plane");
            const Plane cpu_from_recon = InverseLevel(cpu_coarse, film_middle.bands[1], film_middle.bands[2], film_middle.bands[3], false);
            const Plane metal_from_recon = InverseLevel(metal_coarse, film_middle.bands[1], film_middle.bands[2], film_middle.bands[3], true);
            RequireSame(std::string(names[c]) + " chained middle", cpu_from_recon, metal_from_recon);
            lossy_cpu[c] = InverseLevel(cpu_from_recon, film_fine.bands[1], film_fine.bands[2], film_fine.bands[3], false);
            lossy_metal[c] = InverseLevel(metal_from_recon, film_fine.bands[1], film_fine.bands[2], film_fine.bands[3], true);
            RequireSame(std::string(names[c]) + " chained color", lossy_cpu[c], lossy_metal[c]);
            const WaveletLevel* exact_waves[] = {&middle, &fine};
            const Plane* exact_expect[] = {&cpu_mid, &exact_cpu[c]};
            CheckResident(std::string(names[c]) + " prescale0", exact_waves, exact_expect, 2);
            const WaveletLevel* film_waves[] = {&film_coarse, &film_middle, &film_fine};
            const Plane* film_expect[] = {&cpu_coarse, &cpu_from_recon, &lossy_cpu[c]};
            CheckResident(std::string(names[c]) + " prescale2", film_waves, film_expect, 3);
        }

        const auto exact_picture = ToBgra(exact_cpu[0], exact_cpu[1], exact_cpu[2], blues);
        const auto exact_metal_picture = ToBgra(exact_metal[0], exact_metal[1], exact_metal[2], blues);
        if (ImageDiffer(exact_picture.bgra, exact_metal_picture.bgra)) Fail("exact reference image diverged");
        std::size_t even_miss = 0, odd_miss = 0;
        for (int y = 0; y < kHeight; ++y)
            for (int x = 0; x < kWidth; ++x) {
                const auto at = (static_cast<std::size_t>(y) * kWidth + x) * 4u;
                const bool miss = exact_picture.bgra[at] != source[at] || exact_picture.bgra[at + 1] != source[at + 1] ||
                                  exact_picture.bgra[at + 2] != source[at + 2];
                if (miss) (x & 1 ? odd_miss : even_miss) += 1;
            }
        if (even_miss)
            Fail("prescale-0 even pixels did not return: " + std::to_string(even_miss));
        if (!exact_picture.unresolved)
            Fail("4:2:2 odd pixels were all resolved, which the stored chroma cannot do");

        const auto lossy_picture = ToBgra(lossy_cpu[0], lossy_cpu[1], lossy_cpu[2], blues);
        const auto lossy_metal_picture = ToBgra(lossy_metal[0], lossy_metal[1], lossy_metal[2], blues);
        if (ImageDiffer(lossy_picture.bgra, lossy_metal_picture.bgra)) Fail("prescale reference image diverged");
        const auto source_gap = ImageDiffer(lossy_picture.bgra, source);
        if (!source_gap) Fail("prescale-2 picture unexpectedly matched the source");
        if (std::getenv("HYPERCINE_CHAIN_BENCH")) {
            try {
                BenchResident(1920, 1080);
                BenchResident(3840, 2160);
            } catch (const std::exception& ex) {
                Fail(std::string("resident bench ") + ex.what());
            }
        }
        std::cout << "PASS experimental reconstruct"
                  << " prescale0_even_exact=1"
                  << " prescale0_odd_mismatch=" << odd_miss
                  << " prescale2_source_pixels=" << source_gap
                  << " prescale2_unresolved=" << lossy_picture.unresolved << '\n';
        std::cout << "Not a source reconstruction. 4:2:2 drops odd-pixel chroma (" << odd_miss
                  << " odd pixels). Prescale 2 differs from the source at " << source_gap
                  << " pixels. No GoPro claim.\n";
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << "FAIL: " << ex.what() << '\n';
        return 1;
    }
}
