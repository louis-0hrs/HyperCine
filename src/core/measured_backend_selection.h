// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include <vector>

namespace hypercine { namespace standalone { namespace detail {

// Issue #34 slice S7: performance-based backend choice.
//
// Selection is a pure function of the request:
//   - the operation, precision and exact pixel geometry (no scaling, bucketing
//     or nearest-size substitution);
//   - a sample explicitly classified as measured on the exact candidate device;
//   - the candidate's capability admission, which the caller supplies from the
//     existing capability query (S1/S2); this seam never re-derives it.
//
// Device names, vendors, driver strings and candidate order are not inputs at
// all: no field carries them, so no ranking can depend on them. A CPU sample
// can never stand in for a GPU candidate, and a GPU sample can never stand in
// for a CPU candidate. Ties and every malformed or missing input fail closed
// with a typed reason instead of being resolved by an arbitrary preference.

enum class MeasuredOperation { ColorConvert, WaveletPyramid };
enum class MeasuredPrecision { Bgra8, Int16, Int8 };
enum class MeasuredBackendKind { CpuScalar, Cuda, Metal, Vulkan };

struct MeasurementKey {
    MeasuredOperation operation = MeasuredOperation::WaveletPyramid;
    MeasuredPrecision precision = MeasuredPrecision::Int16;
    int width = 0;
    int height = 0;
};

struct MeasuredDevice {
    MeasuredBackendKind kind = MeasuredBackendKind::CpuScalar;
    int device_index = 0;
    bool capability_admitted = false;
};

struct PerformanceSample {
    MeasurementKey key{};
    MeasuredBackendKind kind = MeasuredBackendKind::CpuScalar;
    int device_index = 0;
    bool measured = false;
    double milliseconds = 0.0;
};

enum class MeasuredSelectionStatus { Selected, Refused };

enum class MeasuredSelectionReason {
    None,
    InvalidRequest,
    NoCandidates,
    NoAdmittedCandidate,
    DuplicateMeasurement,
    InvalidMeasurement,
    NoMeasuredSample,
    AmbiguousTie
};

struct MeasuredSelectionRequest {
    MeasurementKey key{};
    std::vector<MeasuredDevice> candidates;
    std::vector<PerformanceSample> samples;
};

struct MeasuredSelection {
    MeasuredSelectionStatus status = MeasuredSelectionStatus::Refused;
    MeasuredSelectionReason reason = MeasuredSelectionReason::NoCandidates;
    MeasuredBackendKind kind = MeasuredBackendKind::CpuScalar;
    int device_index = 0;
    double milliseconds = 0.0;
    bool selected() const noexcept { return status == MeasuredSelectionStatus::Selected; }
};

// Result precedence is independent of candidate and sample order:
//   InvalidRequest -> NoCandidates -> NoAdmittedCandidate ->
//   DuplicateMeasurement -> InvalidMeasurement -> NoMeasuredSample ->
//   AmbiguousTie -> Selected.
// An admitted candidate with an invalid or non-measured sample for the exact
// key refuses the whole request; it is never silently skipped. Samples for
// other keys or for identities outside the candidate list are ignored.
MeasuredSelection SelectFastestMeasuredBackend(const MeasuredSelectionRequest& request);

}}}
