// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Manual regression probe for #65. See docs/validation/PLANE_RANGE_20261230.md.
#include "hypercine/filmscan3.h"

#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <stdexcept>
#if defined(__APPLE__)
#include <sys/resource.h>
#endif

namespace {
using namespace hypercine::standalone;

Planes MakePlanes(FilmScan3Geometry geometry, int padding) {
    const int width = geometry.width;
    const int height = geometry.height;
    Planes planes{Plane(width, height), Plane(width / 2, height), Plane(width / 2, height)};
    for (int c = 0; c < 3; ++c) {
        auto& plane = planes[c];
        // UHD luma already fills the storage budget. Poison row and end padding.
        if (width != 3840 || c != 0) plane.stride += padding * (c + 1);
        plane.pixels.assign(static_cast<std::size_t>(plane.stride) * height + 8, -32768);
        for (int y = 0; y < height; ++y) {
            auto* row = plane.pixels.data() + static_cast<std::size_t>(y) * plane.stride;
            for (int x = 0; x < plane.width; ++x)
                row[x] = static_cast<std::int16_t>((31 * x + 127 * y + 71 * c) % 1025);
        }
    }
    return planes;
}

void CheckDomain() {
    constexpr FilmScan3Geometry geometry{128, 24};
    auto planes = MakePlanes(geometry, 8);
    const auto original = planes;
    ValidateFilmScan3Planes(planes, geometry);
    unsigned accepted = 0;
    for (int value = -32768; value <= 32767; ++value) {
        const int index = value + 32768;
        auto& plane = planes[index % 3];
        const int row = (index / 3) % geometry.height;
        const int column = (index / (3 * geometry.height) + index) % plane.width;
        auto& sample = plane.pixels[static_cast<std::size_t>(row) * plane.stride + column];
        const auto saved = sample;
        sample = static_cast<std::int16_t>(value);
        bool valid = true;
        try {
            ValidateFilmScan3Planes(planes, geometry);
        } catch (const std::invalid_argument& error) {
            if (std::strcmp(error.what(),
                            "FilmScan3 plane sample is outside the 10-bit code range [0,1024]") != 0)
                throw;
            valid = false;
        }
        if (valid != (value >= 0 && value <= 1024) || sample != value)
            throw std::runtime_error("incorrect validation result");
        sample = saved;
        accepted += valid;
    }
    for (int c = 0; c < 3; ++c)
        if (planes[c].pixels != original[c].pixels)
            throw std::runtime_error("modified input");
    std::printf("domain,65536,%u,%u\n", accepted, 65536u - accepted);
}

void Measure(FilmScan3Geometry geometry, int padding) {
    using Clock = std::chrono::steady_clock;
    auto planes = MakePlanes(geometry, padding);
    ValidateFilmScan3Planes(planes, geometry);
    for (int frame = -8; frame < 96; ++frame) {
        planes[2].pixels[0] = static_cast<std::int16_t>((frame + 8) * 9);
        const auto start = Clock::now();
        ValidateFilmScan3Planes(planes, geometry);
        const auto stop = Clock::now();
        const auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(stop - start).count();
        if (ns <= 0) throw std::runtime_error("insufficient clock resolution");
        if (frame >= 0)
            std::printf("time,%d,%d,%d,%d,%lld\n", geometry.width, geometry.height,
                        padding, frame, static_cast<long long>(ns));
    }
}
} // namespace

int main(int argc, char** argv) try {
    if (argc == 2 && std::strcmp(argv[1], "exhaustive") == 0) {
        CheckDomain();
    } else if (argc == 2 && std::strcmp(argv[1], "time") == 0) {
        constexpr hypercine::standalone::FilmScan3Geometry sizes[]{{128,24}, {1920,1080}, {3840,2160}};
        for (auto geometry : sizes) {
            Measure(geometry, 0);
            Measure(geometry, 8);
        }
    } else {
        std::fputs("Expected exactly one argument, exhaustive or time\n", stderr);
        return 2;
    }
#if defined(__APPLE__)
    struct rusage usage{};
    if (getrusage(RUSAGE_SELF, &usage) != 0) return 1;
    std::printf("rss,%ld\n", usage.ru_maxrss);
#endif
    return (std::fflush(stdout) != 0 || std::ferror(stdout)) ? 1 : 0;
} catch (...) {
    std::fputs("Plane validation probe failed\n", stderr);
    return 1;
}
