// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #34 slice S7: measured-performance backend choice, fail-closed.
//
// Every decision must follow only from operation, precision, exact geometry,
// a sample explicitly measured on the exact candidate device, and the caller's
// capability admission. These cases pin the negative axes:
//   - a CPU sample never selects a GPU candidate and a GPU sample never
//     selects a CPU candidate;
//   - another operation, precision, size or device ordinal is not a match;
//   - an unadmitted candidate never wins even when its sample is fastest;
//   - ties, duplicate samples, non-measured samples and non-positive or
//     non-finite values refuse with typed reasons;
//   - permuting candidates and samples leaves every result unchanged.
//
// No GPU is probed: the seam is a pure function over caller-supplied records.
#include "../../src/core/measured_backend_selection.h"

#include <algorithm>
#include <cmath>
#include <iostream>
#include <limits>
#include <numeric>
#include <stdexcept>
#include <string>
#include <vector>

using namespace hypercine::standalone::detail;

namespace {

int checks = 0;

void Require(bool value, const std::string& message) {
    ++checks;
    if (!value) throw std::runtime_error(message);
}

MeasurementKey Key(MeasuredOperation operation = MeasuredOperation::WaveletPyramid,
                   MeasuredPrecision precision = MeasuredPrecision::Int16,
                   int width = 1920, int height = 1080) {
    MeasurementKey key;
    key.operation = operation;
    key.precision = precision;
    key.width = width;
    key.height = height;
    return key;
}

PerformanceSample Sample(const MeasurementKey& key, MeasuredBackendKind kind, int device,
                         double milliseconds, bool measured = true) {
    PerformanceSample sample;
    sample.key = key;
    sample.kind = kind;
    sample.device_index = device;
    sample.measured = measured;
    sample.milliseconds = milliseconds;
    return sample;
}

MeasuredDevice Device(MeasuredBackendKind kind, int device, bool admitted = true) {
    MeasuredDevice entry;
    entry.kind = kind;
    entry.device_index = device;
    entry.capability_admitted = admitted;
    return entry;
}

MeasuredSelection Select(const std::vector<MeasuredDevice>& candidates,
                         const std::vector<PerformanceSample>& samples,
                         const MeasurementKey& key = Key()) {
    MeasuredSelectionRequest request;
    request.key = key;
    request.candidates = candidates;
    request.samples = samples;
    return SelectFastestMeasuredBackend(request);
}

bool SameSelection(const MeasuredSelection& left, const MeasuredSelection& right) {
    return left.status == right.status && left.reason == right.reason &&
           left.kind == right.kind && left.device_index == right.device_index &&
           left.milliseconds == right.milliseconds;
}

void ExpectSelected(const MeasuredSelection& result, MeasuredBackendKind kind,
                    int device, double milliseconds, const std::string& label) {
    Require(result.selected() && result.reason == MeasuredSelectionReason::None &&
                result.kind == kind && result.device_index == device &&
                result.milliseconds == milliseconds,
            label + ": expected the exact measured winner");
}

void ExpectRefused(const MeasuredSelection& result, MeasuredSelectionReason reason,
                   const std::string& label) {
    Require(!result.selected() && result.status == MeasuredSelectionStatus::Refused &&
                result.reason == reason,
            label + ": expected the typed refusal");
}

void CheckFastestMeasuredWins() {
    const auto key = Key();
    auto result = Select({Device(MeasuredBackendKind::CpuScalar, 0),
                          Device(MeasuredBackendKind::Cuda, 0)},
                         {Sample(key, MeasuredBackendKind::CpuScalar, 0, 12.5),
                          Sample(key, MeasuredBackendKind::Cuda, 0, 3.25)});
    ExpectSelected(result, MeasuredBackendKind::Cuda, 0, 3.25, "fastest measured wins");
}

void CheckCpuSampleNeverSelectsGpu() {
    const auto key = Key();
    // Only the CPU sample exists. A GPU-only candidate list stays unmeasured.
    auto result = Select({Device(MeasuredBackendKind::Cuda, 0)},
                         {Sample(key, MeasuredBackendKind::CpuScalar, 0, 0.001)});
    ExpectRefused(result, MeasuredSelectionReason::NoMeasuredSample,
                  "cpu sample cannot select cuda");

    // With both admitted and only the CPU measured, the result is the CPU.
    result = Select({Device(MeasuredBackendKind::CpuScalar, 0),
                     Device(MeasuredBackendKind::Cuda, 0)},
                    {Sample(key, MeasuredBackendKind::CpuScalar, 0, 12.0)});
    ExpectSelected(result, MeasuredBackendKind::CpuScalar, 0, 12.0,
                   "cpu-only measurement selects cpu");

    // A GPU sample cannot stand in for a CPU candidate either.
    result = Select({Device(MeasuredBackendKind::CpuScalar, 0)},
                    {Sample(key, MeasuredBackendKind::Cuda, 0, 0.25)});
    ExpectRefused(result, MeasuredSelectionReason::NoMeasuredSample,
                  "cuda sample cannot select cpu");
}

void CheckExactKeyAndDeviceIdentity() {
    const auto base = Key(MeasuredOperation::WaveletPyramid, MeasuredPrecision::Int16, 1920, 1080);
    const std::vector<MeasuredDevice> cuda_only{Device(MeasuredBackendKind::Cuda, 0)};
    const std::vector<PerformanceSample> measured_base{
        Sample(base, MeasuredBackendKind::Cuda, 0, 2.0)};

    ExpectRefused(Select(cuda_only, measured_base,
                         Key(MeasuredOperation::WaveletPyramid, MeasuredPrecision::Int16, 1280, 720)),
                  MeasuredSelectionReason::NoMeasuredSample, "different width is not a match");
    ExpectRefused(Select(cuda_only, measured_base,
                         Key(MeasuredOperation::WaveletPyramid, MeasuredPrecision::Int16, 1920, 1081)),
                  MeasuredSelectionReason::NoMeasuredSample, "different height is not a match");
    ExpectSelected(Select(cuda_only, measured_base, base), MeasuredBackendKind::Cuda, 0, 2.0,
                   "exact key and device match");
}

void CheckOperationPrecisionSizeAxes() {
    const auto small = Key(MeasuredOperation::WaveletPyramid, MeasuredPrecision::Int16, 128, 24);
    const auto full = Key(MeasuredOperation::WaveletPyramid, MeasuredPrecision::Int16, 1920, 1080);
    const auto color = Key(MeasuredOperation::ColorConvert, MeasuredPrecision::Bgra8, 1920, 1080);
    const auto int8 = Key(MeasuredOperation::WaveletPyramid, MeasuredPrecision::Int8, 1920, 1080);
    const std::vector<MeasuredDevice> candidates{Device(MeasuredBackendKind::CpuScalar, 0),
                                                Device(MeasuredBackendKind::Cuda, 0)};
    const std::vector<PerformanceSample> samples{
        Sample(small, MeasuredBackendKind::CpuScalar, 0, 0.4),
        Sample(small, MeasuredBackendKind::Cuda, 0, 1.9),
        Sample(full, MeasuredBackendKind::CpuScalar, 0, 18.0),
        Sample(full, MeasuredBackendKind::Cuda, 0, 2.4),
        Sample(color, MeasuredBackendKind::CpuScalar, 0, 0.8),
        Sample(color, MeasuredBackendKind::Cuda, 0, 4.6),
        Sample(int8, MeasuredBackendKind::CpuScalar, 0, 6.0),
        Sample(int8, MeasuredBackendKind::Cuda, 0, 1.1)};

    ExpectSelected(Select(candidates, samples, small), MeasuredBackendKind::CpuScalar, 0, 0.4,
                   "small int16 pyramid picks the faster measured CPU");
    ExpectSelected(Select(candidates, samples, full), MeasuredBackendKind::Cuda, 0, 2.4,
                   "1080p int16 pyramid picks the faster measured CUDA");
    ExpectSelected(Select(candidates, samples, color), MeasuredBackendKind::CpuScalar, 0, 0.8,
                   "color conversion picks the faster measured CPU");
    ExpectSelected(Select(candidates, samples, int8), MeasuredBackendKind::Cuda, 0, 1.1,
                   "int8 pyramid picks the faster measured CUDA");

    // A key differing in exactly one axis never reuses another key's sample.
    std::vector<MeasuredDevice> both{Device(MeasuredBackendKind::Cuda, 0)};
    ExpectRefused(Select(both, {Sample(full, MeasuredBackendKind::Cuda, 0, 2.4)},
                         Key(MeasuredOperation::ColorConvert, MeasuredPrecision::Int16, 1920, 1080)),
                  MeasuredSelectionReason::NoMeasuredSample, "operation is part of the key");
    ExpectRefused(Select(both, {Sample(full, MeasuredBackendKind::Cuda, 0, 2.4)},
                         Key(MeasuredOperation::WaveletPyramid, MeasuredPrecision::Int8, 1920, 1080)),
                  MeasuredSelectionReason::NoMeasuredSample, "precision is part of the key");
    ExpectRefused(Select(both, {Sample(full, MeasuredBackendKind::Cuda, 0, 2.4)},
                         Key(MeasuredOperation::WaveletPyramid, MeasuredPrecision::Int16, 1920, 1079)),
                  MeasuredSelectionReason::NoMeasuredSample, "height is part of the key");

    // Device ordinal is part of the identity: device 0's sample never answers
    // for device 1.
    ExpectRefused(Select({Device(MeasuredBackendKind::Cuda, 1)},
                         {Sample(full, MeasuredBackendKind::Cuda, 0, 2.4)}),
                  MeasuredSelectionReason::NoMeasuredSample, "device ordinal is part of identity");
    ExpectSelected(Select({Device(MeasuredBackendKind::Cuda, 0), Device(MeasuredBackendKind::Cuda, 1)},
                          {Sample(full, MeasuredBackendKind::Cuda, 1, 2.4),
                           Sample(full, MeasuredBackendKind::Cuda, 0, 9.0)}),
                   MeasuredBackendKind::Cuda, 1, 2.4, "faster measured ordinal wins");
    // A sample for another key on the same device is not a duplicate.
    ExpectSelected(Select({Device(MeasuredBackendKind::Cuda, 0)},
                          {Sample(full, MeasuredBackendKind::Cuda, 0, 2.4),
                           Sample(small, MeasuredBackendKind::Cuda, 0, 2.4)}),
                   MeasuredBackendKind::Cuda, 0, 2.4, "other-key sample is ignored");
}

void CheckAdmissionIsBinding() {
    const auto key = Key();
    // Faster unadmitted GPU never wins; the slower admitted CPU does.
    auto result = Select({Device(MeasuredBackendKind::CpuScalar, 0, true),
                          Device(MeasuredBackendKind::Cuda, 0, false)},
                         {Sample(key, MeasuredBackendKind::CpuScalar, 0, 10.0),
                          Sample(key, MeasuredBackendKind::Cuda, 0, 1.0)});
    ExpectSelected(result, MeasuredBackendKind::CpuScalar, 0, 10.0,
                   "unadmitted faster device cannot win");

    result = Select({Device(MeasuredBackendKind::Cuda, 0, false)},
                    {Sample(key, MeasuredBackendKind::Cuda, 0, 1.0)});
    ExpectRefused(result, MeasuredSelectionReason::NoAdmittedCandidate,
                  "only unadmitted candidates refuse");
}

void CheckFailClosedInputs() {
    const auto key = Key();
    const std::vector<MeasuredDevice> cpu{Device(MeasuredBackendKind::CpuScalar, 0)};
    const std::vector<MeasuredDevice> both{Device(MeasuredBackendKind::CpuScalar, 0),
                                           Device(MeasuredBackendKind::Cuda, 0)};

    // Not measured (derived/estimated) poisons the request, never a silent skip.
    ExpectRefused(Select(both, {Sample(key, MeasuredBackendKind::CpuScalar, 0, 5.0),
                                Sample(key, MeasuredBackendKind::Cuda, 0, 1.0, false)}),
                  MeasuredSelectionReason::InvalidMeasurement,
                  "non-measured sample is refused");
    ExpectRefused(Select(cpu, {Sample(key, MeasuredBackendKind::CpuScalar, 0, 1.0, false)}),
                  MeasuredSelectionReason::InvalidMeasurement,
                  "only non-measured sample is refused");

    for (double bad : {0.0, -1.0, std::numeric_limits<double>::quiet_NaN(),
                       std::numeric_limits<double>::infinity(),
                       -std::numeric_limits<double>::infinity()}) {
        ExpectRefused(Select(cpu, {Sample(key, MeasuredBackendKind::CpuScalar, 0, bad)}),
                      MeasuredSelectionReason::InvalidMeasurement,
                      "non-positive or non-finite measurement is refused");
    }

    ExpectRefused(Select(cpu, {Sample(key, MeasuredBackendKind::CpuScalar, 0, 1.0),
                               Sample(key, MeasuredBackendKind::CpuScalar, 0, 2.0)}),
                  MeasuredSelectionReason::DuplicateMeasurement,
                  "duplicate sample for one device refuses");

    ExpectRefused(Select(both, {Sample(key, MeasuredBackendKind::CpuScalar, 0, 2.5),
                                Sample(key, MeasuredBackendKind::Cuda, 0, 2.5)}),
                  MeasuredSelectionReason::AmbiguousTie,
                  "cross-backend tie refuses");
    ExpectRefused(Select({Device(MeasuredBackendKind::Cuda, 0), Device(MeasuredBackendKind::Cuda, 1)},
                         {Sample(key, MeasuredBackendKind::Cuda, 0, 2.5),
                          Sample(key, MeasuredBackendKind::Cuda, 1, 2.5)}),
                  MeasuredSelectionReason::AmbiguousTie,
                  "same-backend tie refuses");

    ExpectRefused(Select({}, {Sample(key, MeasuredBackendKind::CpuScalar, 0, 1.0)}),
                  MeasuredSelectionReason::NoCandidates, "empty candidate list refuses");
    ExpectRefused(Select(both, {}), MeasuredSelectionReason::NoMeasuredSample,
                  "no samples refuse");

    ExpectRefused(Select(cpu, {Sample(key, MeasuredBackendKind::CpuScalar, 0, 1.0)},
                         Key(MeasuredOperation::WaveletPyramid, MeasuredPrecision::Int16, 0, 1080)),
                  MeasuredSelectionReason::InvalidRequest, "zero width is invalid");
    ExpectRefused(Select(cpu, {Sample(key, MeasuredBackendKind::CpuScalar, 0, 1.0)},
                         Key(MeasuredOperation::WaveletPyramid, MeasuredPrecision::Int16, 1920, -1)),
                  MeasuredSelectionReason::InvalidRequest, "negative height is invalid");
    MeasuredSelectionRequest unknown = {};
    unknown.key = key;
    unknown.candidates = {Device(static_cast<MeasuredBackendKind>(99), 0)};
    unknown.samples = {Sample(key, static_cast<MeasuredBackendKind>(99), 0, 1.0)};
    ExpectRefused(SelectFastestMeasuredBackend(unknown), MeasuredSelectionReason::InvalidRequest,
                  "unknown backend kind is invalid");
    ExpectRefused(Select({Device(MeasuredBackendKind::Cuda, -1)},
                         {Sample(key, MeasuredBackendKind::Cuda, -1, 1.0)}),
                  MeasuredSelectionReason::InvalidRequest, "negative device index is invalid");
    ExpectRefused(Select({Device(MeasuredBackendKind::CpuScalar, 0, true),
                          Device(MeasuredBackendKind::CpuScalar, 0, false)},
                         {Sample(key, MeasuredBackendKind::CpuScalar, 0, 1.0)}),
                  MeasuredSelectionReason::InvalidRequest,
                  "duplicate candidate identity is ambiguous");
}

void CheckOrderIndependence() {
    const auto key = Key();
    std::vector<MeasuredDevice> candidates{Device(MeasuredBackendKind::CpuScalar, 0),
                                           Device(MeasuredBackendKind::Cuda, 0),
                                           Device(MeasuredBackendKind::Cuda, 1, false)};
    std::vector<PerformanceSample> samples{Sample(key, MeasuredBackendKind::CpuScalar, 0, 9.0),
                                           Sample(key, MeasuredBackendKind::Cuda, 0, 4.0),
                                           Sample(key, MeasuredBackendKind::Cuda, 1, 0.5)};
    const MeasuredSelection reference = Select(candidates, samples, key);
    ExpectSelected(reference, MeasuredBackendKind::Cuda, 0, 4.0,
                   "canonical order selects the fastest admitted measured device");

    std::vector<int> candidate_order{0, 1, 2};
    std::sort(candidate_order.begin(), candidate_order.end());
    int permutations = 0;
    do {
        std::vector<MeasuredDevice> reordered_candidates;
        for (int index : candidate_order) reordered_candidates.push_back(candidates[index]);
        std::vector<int> sample_order{0, 1, 2};
        std::sort(sample_order.begin(), sample_order.end());
        do {
            std::vector<PerformanceSample> reordered_samples;
            for (int index : sample_order) reordered_samples.push_back(samples[index]);
            const MeasuredSelection current = Select(reordered_candidates, reordered_samples, key);
            Require(SameSelection(current, reference),
                    "permuting candidates or samples changed the result");
            ++permutations;
        } while (std::next_permutation(sample_order.begin(), sample_order.end()));
    } while (std::next_permutation(candidate_order.begin(), candidate_order.end()));
    Require(permutations == 36, "all 6x6 orderings must have been compared");
}

}  // namespace

int main() {
    try {
        CheckFastestMeasuredWins();
        CheckCpuSampleNeverSelectsGpu();
        CheckExactKeyAndDeviceIdentity();
        CheckOperationPrecisionSizeAxes();
        CheckAdmissionIsBinding();
        CheckFailClosedInputs();
        CheckOrderIndependence();
        std::cout << "MEDIA-MEASUREMENT-SELECTION checks=" << checks << "\n";
        std::cout << "MEDIA-MEASUREMENT-SELECTION PASS\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "MEDIA-MEASUREMENT-SELECTION FAIL: " << error.what() << '\n';
        return 1;
    }
}
