// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#include "measured_backend_selection.h"

#include <cmath>

namespace hypercine { namespace standalone { namespace detail {

namespace {

bool IsKnownOperation(MeasuredOperation operation) {
    switch (operation) {
        case MeasuredOperation::ColorConvert:
        case MeasuredOperation::WaveletPyramid:
            return true;
    }
    return false;
}

bool IsKnownPrecision(MeasuredPrecision precision) {
    switch (precision) {
        case MeasuredPrecision::Bgra8:
        case MeasuredPrecision::Int16:
        case MeasuredPrecision::Int8:
            return true;
    }
    return false;
}

bool IsKnownBackend(MeasuredBackendKind kind) {
    switch (kind) {
        case MeasuredBackendKind::CpuScalar:
        case MeasuredBackendKind::Cuda:
        case MeasuredBackendKind::Metal:
        case MeasuredBackendKind::Vulkan:
            return true;
    }
    return false;
}

bool SameIdentity(MeasuredBackendKind left_kind, int left_index,
                  MeasuredBackendKind right_kind, int right_index) {
    return left_kind == right_kind && left_index == right_index;
}

bool SameKey(const MeasurementKey& left, const MeasurementKey& right) {
    return left.operation == right.operation && left.precision == right.precision &&
           left.width == right.width && left.height == right.height;
}

MeasuredSelection Refuse(MeasuredSelectionReason reason) {
    MeasuredSelection result;
    result.status = MeasuredSelectionStatus::Refused;
    result.reason = reason;
    return result;
}

}  // namespace

MeasuredSelection SelectFastestMeasuredBackend(const MeasuredSelectionRequest& request) {
    if (!IsKnownOperation(request.key.operation) ||
        !IsKnownPrecision(request.key.precision) ||
        request.key.width <= 0 || request.key.height <= 0) {
        return Refuse(MeasuredSelectionReason::InvalidRequest);
    }
    if (request.candidates.empty()) {
        return Refuse(MeasuredSelectionReason::NoCandidates);
    }
    for (const MeasuredDevice& candidate : request.candidates) {
        if (!IsKnownBackend(candidate.kind) || candidate.device_index < 0) {
            return Refuse(MeasuredSelectionReason::InvalidRequest);
        }
    }
    // A repeated identity is ambiguous input: which admission flag applies?
    for (size_t i = 0; i < request.candidates.size(); ++i) {
        for (size_t j = i + 1; j < request.candidates.size(); ++j) {
            if (SameIdentity(request.candidates[i].kind, request.candidates[i].device_index,
                             request.candidates[j].kind, request.candidates[j].device_index)) {
                return Refuse(MeasuredSelectionReason::InvalidRequest);
            }
        }
    }

    bool any_admitted = false;
    bool any_duplicate = false;
    bool any_invalid = false;
    std::vector<MeasuredDevice> eligible;
    std::vector<double> eligible_ms;
    for (const MeasuredDevice& candidate : request.candidates) {
        if (!candidate.capability_admitted) continue;
        any_admitted = true;
        const PerformanceSample* match = nullptr;
        int matches = 0;
        for (const PerformanceSample& sample : request.samples) {
            if (SameKey(sample.key, request.key) &&
                SameIdentity(sample.kind, sample.device_index,
                             candidate.kind, candidate.device_index)) {
                match = &sample;
                ++matches;
            }
        }
        if (matches > 1) {
            any_duplicate = true;
            continue;
        }
        if (matches == 0) continue;
        if (!match->measured || !std::isfinite(match->milliseconds) ||
            match->milliseconds <= 0.0) {
            any_invalid = true;
            continue;
        }
        eligible.push_back(candidate);
        eligible_ms.push_back(match->milliseconds);
    }

    if (!any_admitted) return Refuse(MeasuredSelectionReason::NoAdmittedCandidate);
    if (any_duplicate) return Refuse(MeasuredSelectionReason::DuplicateMeasurement);
    if (any_invalid) return Refuse(MeasuredSelectionReason::InvalidMeasurement);
    if (eligible.empty()) return Refuse(MeasuredSelectionReason::NoMeasuredSample);

    double best = eligible_ms.front();
    for (double value : eligible_ms) {
        if (value < best) best = value;
    }
    size_t winners = 0;
    size_t winner = 0;
    for (size_t i = 0; i < eligible_ms.size(); ++i) {
        // Exact equality: two devices with the same measured time are an
        // ambiguous tie, never an ordering or vendor preference.
        if (eligible_ms[i] == best) {
            ++winners;
            winner = i;
        }
    }
    if (winners != 1) return Refuse(MeasuredSelectionReason::AmbiguousTie);

    MeasuredSelection result;
    result.status = MeasuredSelectionStatus::Selected;
    result.reason = MeasuredSelectionReason::None;
    result.kind = eligible[winner].kind;
    result.device_index = eligible[winner].device_index;
    result.milliseconds = best;
    return result;
}

}}}
