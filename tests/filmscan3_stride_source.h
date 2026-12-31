// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include "hypercine/filmscan3.h"
#include "reference_frame_generator.h"

#include <algorithm>
#include <string_view>

namespace stride_test {
using namespace hypercine::standalone;

// Every successful pull overwrites the same allocation. Report exactly the
// active extent: all padded row starts, but no padding after the last row.
struct Source {
    FilmScan3Geometry geometry;
    std::string_view pitches;
    int first_frame;
    std::size_t next = 0;
    AlignedVector<uint8_t> input;

    Source(FilmScan3Geometry g, std::string_view p, int first = 0)
        : geometry(g), pitches(p), first_frame(first), input(Extent(RowBytes() + 16)) {}

    std::size_t RowBytes() const { return static_cast<std::size_t>(geometry.width) * 4; }
    std::size_t Extent(std::size_t stride) const { return stride * (geometry.height - 1) + RowBytes(); }

    static bool Pull(void* context, const uint8_t*& ptr, std::size_t& bytes, std::size_t& stride) {
        auto& self = *static_cast<Source*>(context);
        if (self.next == self.pitches.size()) return false;
        stride = self.RowBytes() + (self.pitches[self.next] == 'B' ? 16 : 0);
        bytes = self.Extent(stride);
        std::fill(self.input.begin(), self.input.end(), static_cast<uint8_t>(0xe0 + self.next));
        reference_fixture::GeneratePhase3AFrame(
            self.geometry.width, self.geometry.height, self.first_frame + static_cast<int>(self.next),
            reference_fixture::Phase3APattern::DeterministicNoise, self.input.data(),
            static_cast<int>(stride), 0x1337beefu);
        ++self.next;
        ptr = self.input.data();
        return true;
    }
};
} // namespace stride_test
