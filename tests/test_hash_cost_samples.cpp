// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// Synthetic samples exercise the benchmark's admission rules without a timing threshold.
#include "../benchmarks/hash_cost_samples.h"
#include <iostream>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>

using hypercine::hash_cost::Measurements;
using hypercine::hash_cost::Sample;
using hypercine::standalone::FilmScan3CoefficientHash;
using hypercine::standalone::FilmScan3Frame;

namespace {
void Require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

struct Trial {
    FilmScan3Frame full{}, off{};
    Sample a{10, 1, 0, 7, 1}, b{9, 0, 0, 6, 1};
    bool default_on = true;

    Trial() {
        full.sample = off.sample = {0, 1, 2};
        full.coefficient_hash = FilmScan3CoefficientHash::Full;
        off.coefficient_hash = FilmScan3CoefficientHash::DiagnosticOff;
    }
    void AddTo(Measurements& data) const { data.Add(full, off, a, b, default_on); }
};

std::string Fields(const Measurements& data, std::size_t count) {
    std::ostringstream out;
    out.precision(std::numeric_limits<double>::max_digits10);
    data.WriteFields(out, count);
    return out.str();
}

template<class Mutate> void Refuse(Mutate change, const char* reason, bool equal = true) {
    Trial altered;
    change(altered);
    Measurements data;
    Trial{}.AddTo(data);
    altered.AddTo(data);
    Trial{}.AddTo(data);
    Require(!data.Complete(3) && !data.Complete(2), "bad repetition hidden by valid trials");
    Require(data.Failure().find(reason) != std::string::npos, reason);
    const auto text = Fields(data, 3);
    Require(text.find(equal ? "\"packet_equal\":true" : "\"packet_equal\":false") !=
                std::string::npos, "packet equality lost");
    Require(text.find("\"full\":null,\"off\":null,\"paired_wall_delta_ms\":null,"
                      "\"wall_pairs_ms\":null") != std::string::npos, "invalid timings leaked");
}
}  // namespace

int main() try {
    Measurements data;
    Require(!data.Complete(0), "empty cell accepted");
    Trial good;
    good.AddTo(data);
    Require(data.Complete(1) && !data.Complete(2), "valid fused quantization rejected");
    good.a.total_ms = 25;
    good.b.total_ms = 30;
    good.AddTo(data);
    Require(Fields(data, 2).find("\"paired_wall_delta_ms\":-2,") != std::string::npos,
            "even wall delta");
    good.a.total_ms = 40;
    good.b.total_ms = 20;
    good.AddTo(data);
    const auto summary = Fields(data, 3);
    Require(data.Complete(3) &&
            summary.find("\"paired_wall_delta_ms\":1,\"wall_pairs_ms\":[[10,9],[25,30],[40,20]]")
                != std::string::npos, "lost pairing or subtracted the marginal medians");

    Refuse([](Trial& t) { t.a.coefficient_hash_ms = 0; }, "missing dedicated");
    Refuse([](Trial& t) { t.b.coefficient_hash_ms = 1; }, "unexpected dedicated");
    Refuse([](Trial& t) { t.a = t.b = {}; }, "invalid duration");
    Refuse([](Trial& t) { t.a.total_ms = 0; }, "invalid duration");
    Refuse([](Trial& t) { t.b.total_ms = 0; }, "invalid duration");
    Refuse([](Trial& t) { t.default_on = false; }, "disabled by default");
    Refuse([](Trial& t) { t.full.coefficient_hash = FilmScan3CoefficientHash::Absent; },
           "full arm");
    Refuse([](Trial& t) { t.off.coefficient_hash = FilmScan3CoefficientHash::Full; },
           "off arm");
    Refuse([](Trial& t) { t.off.sample[0] ^= 1; }, "packet mismatch", false);
    Refuse([](Trial& t) { t.full.sample.clear(); }, "empty packet", false);
    Refuse([](Trial& t) { t.off.sample.clear(); }, "empty packet", false);
    Refuse([](Trial& t) { t.full.sample.clear(); t.off.sample.clear(); }, "empty packet", false);

    for (auto arm : {&Trial::a, &Trial::b})
        for (auto field : {&Sample::total_ms, &Sample::coefficient_hash_ms, &Sample::quant_ms,
                           &Sample::entropy_ms, &Sample::framing_ms})
            for (double bad : {-1.0, std::numeric_limits<double>::infinity(),
                               std::numeric_limits<double>::quiet_NaN()})
                Refuse([&](Trial& t) { (t.*arm).*field = bad; }, "invalid duration");

    std::cout << "PASS: paired hash-cost samples and invalid measurement refusals\n";
    return 0;
} catch (const std::exception& e) {
    std::cerr << "FAIL: " << e.what() << '\n';
    return 1;
}
