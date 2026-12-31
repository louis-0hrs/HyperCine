// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <vector>

namespace hypercine::pack_cost {

// HostTiming reports elapsed spans, not accumulated worker CPU time.
// The host remainder is measured by subtraction in the encoder.
struct Trial {
    double wall_ms;
    double packing_ms;
    double quant_ms;
    double hash_ms;
    double remainder_ms;

    double HostMs() const {
        return quant_ms + hash_ms + packing_ms + remainder_ms;
    }

    void Validate() const {
        const double host = HostMs();
        if (!std::isfinite(wall_ms) || wall_ms <= 0 ||
            !std::isfinite(packing_ms) || packing_ms <= 0 ||
            !std::isfinite(hash_ms) || hash_ms <= 0 ||
            !std::isfinite(quant_ms) || quant_ms < 0 ||
            !std::isfinite(remainder_ms) || remainder_ms < 0 ||
            !std::isfinite(host) ||
            host - wall_ms > 8 * std::numeric_limits<double>::epsilon() * wall_ms)
            throw std::runtime_error("invalid packing interval or host timing");
    }
};

struct Summary {
    double wall_ms, packing_ms, quant_ms, hash_ms, remainder_ms, host_ms;
    double packing_wall_percent, packing_host_percent;
};

// Reduce totals and ratios within each frame before taking medians. A
// median frame for one span need not be the median frame for another.
inline Summary Summarize(const std::vector<Trial>& frames) {
    if (frames.empty()) throw std::runtime_error("no packing trials");
    for (const auto& frame : frames) frame.Validate();

    std::vector<double> values;
    values.reserve(frames.size());
    auto median = [&](auto select) {
        values.clear();
        for (const auto& frame : frames) values.push_back(select(frame));
        std::sort(values.begin(), values.end());
        const auto mid = values.size() / 2;
        if (values.size() % 2) return values[mid];
        return values[mid - 1] + (values[mid] - values[mid - 1]) / 2;
    };
    return {
        median([](const Trial& t) { return t.wall_ms; }),
        median([](const Trial& t) { return t.packing_ms; }),
        median([](const Trial& t) { return t.quant_ms; }),
        median([](const Trial& t) { return t.hash_ms; }),
        median([](const Trial& t) { return t.remainder_ms; }),
        median([](const Trial& t) { return t.HostMs(); }),
        median([](const Trial& t) { return (t.packing_ms / t.wall_ms) * 100; }),
        median([](const Trial& t) { return (t.packing_ms / t.HostMs()) * 100; })
    };
}

}  // namespace hypercine::pack_cost
