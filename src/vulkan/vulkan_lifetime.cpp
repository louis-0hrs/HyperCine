// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// See vulkan_lifetime.h for the ownership contract. This file is the whole
// policy; it holds no Vulkan type and makes no driver call of its own.

#include "vulkan_lifetime.h"

namespace hypercine {
namespace vulkan {
namespace lifetime {

const char* kind_name(Kind k) {
    switch (k) {
        case Kind::Instance: return "instance";
        case Kind::Device: return "device";
        case Kind::CommandPool: return "command-pool";
        case Kind::DescriptorPool: return "descriptor-pool";
        case Kind::QueryPool: return "query-pool";
        case Kind::ShaderModule: return "shader-module";
        case Kind::DescriptorSetLayout: return "descriptor-set-layout";
        case Kind::PipelineLayout: return "pipeline-layout";
        case Kind::Pipeline: return "pipeline";
        case Kind::Buffer: return "buffer";
        case Kind::DeviceMemory: return "device-memory";
        case Kind::DescriptorSet: return "descriptor-set";
        case Kind::CommandBuffer: return "command-buffer";
        default: return "unknown";
    }
}

const char* completion_name(Completion c) {
    switch (c) {
        case Completion::Complete: return "complete";
        case Completion::DeviceLost: return "device-lost";
        case Completion::Unknown: return "unknown";
        default: return "invalid";
    }
}

void Ledger::record(Kind kind, std::uint64_t handle) {
    if (handle == 0) return; // a null handle was never created
    entries_.emplace_back(kind, handle);
    totals_.recorded += 1;
}

bool Ledger::remove(Kind kind, std::uint64_t handle) {
    for (auto it = entries_.begin(); it != entries_.end(); ++it) {
        if (it->first == kind && it->second == handle) {
            entries_.erase(it);
            return true;
        }
    }
    return false;
}

bool Ledger::release(Sink& sink, Kind kind, std::uint64_t handle) {
    if (handle == 0) return true;
    if (state_ == State::Quarantined) {
        // Completion is unknown: no driver call at all. The entry stays live and
        // is accounted as retained when the session is drained or abandoned.
        return false;
    }
    if (state_ == State::Lost) {
        // The device is gone. Child objects were invalidated with it, and the
        // only legal destruction left is device-then-instance in drain(). The
        // caller drops its handle; nothing is called here.
        return false;
    }
    if (!remove(kind, handle)) return true; // already released
    sink.dispose(kind, handle);
    totals_.disposed += 1;
    return true;
}

void Ledger::settle(Completion outcome) {
    switch (outcome) {
        case Completion::Complete:
            // A retry established idleness after an unknown wait: the retained
            // bundle may now be released normally. Device loss is stronger than
            // idleness and is never demoted -- a driver that reported
            // VK_ERROR_DEVICE_LOST cannot later prove the same device sound.
            if (state_ != State::Lost) state_ = State::Normal;
            break;
        case Completion::DeviceLost:
            state_ = State::Lost;
            lost_reported_ = true;
            break;
        case Completion::Unknown:
            // Device loss is stronger than an unknown wait and is never demoted.
            if (state_ != State::Lost) state_ = State::Quarantined;
            break;
    }
}

Completion Ledger::completion() const {
    if (state_ == State::Lost) return Completion::DeviceLost;
    if (state_ == State::Quarantined) return Completion::Unknown;
    return Completion::Complete;
}

Totals Ledger::drain(Sink& sink) {
    if (state_ == State::Quarantined) {
        // Deferred disposal: the driver is not asked to recycle anything that
        // may still be executing, and the device is not destroyed while its
        // explicit children are alive. The bundle is retained on purpose.
        totals_.abandoned += static_cast<std::uint64_t>(entries_.size());
        entries_.clear();
        return totals_;
    }
    if (state_ == State::Lost) {
        // Spec-defined device-loss cleanup: only the device and the instance are
        // destroyed. Children are invalid, not freed, and are not reported as
        // disposed.
        for (auto it = entries_.rbegin(); it != entries_.rend(); ++it) {
            if (is_spec_cleanup_kind(it->first)) {
                sink.dispose(it->first, it->second);
                totals_.disposed += 1;
            } else {
                totals_.lost += 1;
            }
        }
        entries_.clear();
        return totals_;
    }
    // Normal: innermost first, which reverse creation order already gives.
    while (!entries_.empty()) {
        const auto last = entries_.back();
        entries_.pop_back();
        sink.dispose(last.first, last.second);
        totals_.disposed += 1;
    }
    return totals_;
}

Totals Ledger::abandon_all() {
    // No disposal path exists at all. The session becomes permanently
    // non-disposable: a later release() must not claim the object was freed.
    state_ = State::Quarantined;
    totals_.abandoned += static_cast<std::uint64_t>(entries_.size());
    entries_.clear();
    return totals_;
}

} // namespace lifetime
} // namespace vulkan
} // namespace hypercine
