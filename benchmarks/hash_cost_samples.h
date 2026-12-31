// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include "hypercine/filmscan3.h"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <ostream>
#include <string>
#include <vector>

namespace hypercine::hash_cost {

struct Sample {
    double total_ms = 0;
    double coefficient_hash_ms = 0;
    double quant_ms = 0;
    double entropy_ms = 0;
    double framing_ms = 0;

    bool Valid() const noexcept {
        return std::isfinite(total_ms) && total_ms > 0 &&
               std::isfinite(coefficient_hash_ms) && coefficient_hash_ms >= 0 &&
               std::isfinite(quant_ms) && quant_ms >= 0 &&
               std::isfinite(entropy_ms) && entropy_ms >= 0 &&
               std::isfinite(framing_ms) && framing_ms >= 0;
    }
};

// A cell is paired by repetition. Never sort the two arms independently
// before computing the per-pair wall delta. A failed trial invalidates the
// whole cell, even if the remaining trials have plausible medians.
class Measurements {
    struct Pair { Sample full, off; };
    std::vector<Pair> pairs_;
    std::size_t sample_bytes_ = 0;
    bool packet_equal_ = true;
    bool observed_ = false;
    std::string failure_;

    template<class Select> double Median(Select select) const {
        std::vector<double> values;
        values.reserve(pairs_.size());
        for (const auto& pair : pairs_) values.push_back(select(pair));
        std::sort(values.begin(), values.end());
        const auto mid = values.size() / 2;
        if (values.size() % 2) return values[mid];
        const double a = values[mid - 1], b = values[mid];
        // Nonnegative durations can overflow a+b. Signed deltas that
        // straddle zero can instead overflow b-a.
        return a < 0 && b > 0 ? (a + b) / 2 : a + (b - a) / 2;
    }

    void WriteArm(std::ostream& out, Sample Pair::*arm) const {
        auto median = [&](double Sample::*field) {
            return Median([&](const Pair& p) { return (p.*arm).*field; });
        };
        out << "{\"total_ms\":" << median(&Sample::total_ms)
            << ",\"coefficient_hash_ms\":" << median(&Sample::coefficient_hash_ms)
            << ",\"quant_ms\":" << median(&Sample::quant_ms)
            << ",\"entropy_ms\":" << median(&Sample::entropy_ms)
            << ",\"framing_ms\":" << median(&Sample::framing_ms) << '}';
    }

public:
    void Add(const standalone::FilmScan3Frame& full, const standalone::FilmScan3Frame& off,
             const Sample& a, const Sample& b, bool default_on) {
        const bool present = !full.sample.empty() && !off.sample.empty();
        const bool equal = present && full.sample == off.sample;
        observed_ = true;
        packet_equal_ = packet_equal_ && equal;
        if (!failure_.empty()) return;
        if (!present) failure_ = "empty packet";
        else if (!equal) {
            failure_ = "packet mismatch: full_bytes=" + std::to_string(full.sample.size()) +
                       " off_bytes=" + std::to_string(off.sample.size());
        } else if (!default_on) failure_ = "coefficient hashing disabled by default";
        else if (full.coefficient_hash != standalone::FilmScan3CoefficientHash::Full)
            failure_ = "full arm did not stamp Full";
        else if (off.coefficient_hash != standalone::FilmScan3CoefficientHash::DiagnosticOff)
            failure_ = "off arm did not stamp DiagnosticOff";
        else if (!a.Valid() || !b.Valid()) failure_ = "invalid duration";
        else if (a.coefficient_hash_ms <= 0) failure_ = "missing dedicated full hash timing";
        else if (b.coefficient_hash_ms != 0) failure_ = "unexpected dedicated off hash timing";
        else {
            pairs_.push_back({a, b});
            sample_bytes_ = full.sample.size();
        }
    }

    bool Complete(std::size_t expected) const noexcept {
        return failure_.empty() && expected != 0 && pairs_.size() == expected;
    }
    const std::string& Failure() const noexcept { return failure_; }

    void WriteFields(std::ostream& out, std::size_t expected) const {
        const bool complete = Complete(expected);
        out << ",\"sample_bytes\":" << (complete ? std::to_string(sample_bytes_) : "null")
            << ",\"packet_equal\":" << (observed_ && packet_equal_ ? "true" : "false");
        if (!complete) {
            out << ",\"full\":null,\"off\":null,\"paired_wall_delta_ms\":null,\"wall_pairs_ms\":null";
            return;
        }
        out << ",\"full\":";
        WriteArm(out, &Pair::full);
        out << ",\"off\":";
        WriteArm(out, &Pair::off);
        out << ",\"paired_wall_delta_ms\":" << Median([](const Pair& p) {
            return p.full.total_ms - p.off.total_ms;
        });
        out << ",\"wall_pairs_ms\":[";
        for (std::size_t i = 0; i < pairs_.size(); ++i) {
            if (i) out << ',';
            out << '[' << pairs_[i].full.total_ms << ',' << pairs_[i].off.total_ms << ']';
        }
        out << ']';
    }
};

}  // namespace hypercine::hash_cost
