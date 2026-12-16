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

namespace {

constexpr std::int32_t kDeviceLostResult = -4; // VK_ERROR_DEVICE_LOST

} // namespace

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

Completion completion_from_result(std::int32_t result) {
    if (result == 0) return Completion::Complete;
    if (result == kDeviceLostResult) return Completion::DeviceLost;
    return Completion::Unknown;
}

Completion CompletionObserver::observe(Completion outcome) {
    switch (outcome) {
        case Completion::DeviceLost:
            state_ = Completion::DeviceLost;
            break;
        case Completion::Unknown:
            if (state_ != Completion::DeviceLost) state_ = Completion::Unknown;
            break;
        case Completion::Complete:
            // A bare Complete observation never reopens Unknown. Only a
            // successful retry, observed through observe_result(0), can.
            break;
    }
    return state_;
}

Completion CompletionObserver::observe_result(std::int32_t result) {
    if (result == 0) {
        // A successful retry establishes completion again, but never on a lost
        // device.
        if (state_ != Completion::DeviceLost) state_ = Completion::Complete;
    } else if (result == kDeviceLostResult) {
        state_ = Completion::DeviceLost;
    } else if (state_ != Completion::DeviceLost) {
        state_ = Completion::Unknown;
    }
    return state_;
}

Completion observe_result(Ledger& ledger, CompletionObserver& observer, std::int32_t result) {
    const Completion before = observer.completion();
    const Completion now = observer.observe_result(result);
    if (now != before) ledger.settle(now);
    return now;
}

Completion observe_failed_pair_result(Ledger& ledger, CompletionObserver& observer,
                                      std::int32_t first, std::int32_t second) {
    observe_result(ledger, observer, first);
    return observe_result(ledger, observer, second);
}

Completion observe_teardown_result(Ledger& ledger, CompletionObserver& observer,
                                   std::int32_t result) {
    return observe_result(ledger, observer, result);
}

bool Ledger::reserve(std::size_t capacity) {
    if (capacity <= entries_.capacity()) return true;
    try {
        entries_.reserve(capacity);
    } catch (...) {
        return false;
    }
    return true;
}

void Ledger::record(Kind kind, std::uint64_t handle) {
    if (handle == 0) return; // a null handle was never created
    entries_.push_back(Entry{kind, handle, false});
    totals_.recorded += 1;
}

void Ledger::map_memory(std::uint64_t memory) {
    if (memory == 0) return;
    for (auto& e : entries_) {
        if (e.kind == Kind::DeviceMemory && e.handle == memory) {
            e.mapped = true;
            return;
        }
    }
}

bool Ledger::remove(Kind kind, std::uint64_t handle) {
    for (auto it = entries_.begin(); it != entries_.end(); ++it) {
        if (it->kind == kind && it->handle == handle) {
            entries_.erase(it);
            return true;
        }
    }
    return false;
}

void Ledger::abandon_entries() {
    totals_.abandoned += static_cast<std::uint64_t>(entries_.size());
    entries_.clear();
}

bool Ledger::flush_mappings(Sink& sink) {
    for (auto& e : entries_) {
        if (!e.mapped) continue;
        const SinkReply reply = sink.unmap(e.handle);
        if (!reply.entry_point || !reply.executed) return false;
        e.mapped = false;
    }
    return true;
}

int Ledger::dependency_order(Kind k) {
    switch (k) {
        case Kind::CommandBuffer: return 0;
        case Kind::DescriptorSet: return 1;
        case Kind::Pipeline: return 2;
        case Kind::PipelineLayout: return 3;
        case Kind::DescriptorSetLayout: return 4;
        case Kind::ShaderModule: return 5;
        case Kind::Buffer: return 6;
        case Kind::DeviceMemory: return 7;
        case Kind::QueryPool: return 8;
        case Kind::DescriptorPool: return 9;
        case Kind::CommandPool: return 10;
        case Kind::Device: return 11;
        case Kind::Instance: return 12;
        default: return 13;
    }
}

bool Ledger::release(Sink& sink, Kind kind, std::uint64_t handle) {
    if (handle == 0) return true;
    if (state_ == State::Quarantined || state_ == State::Lost || blocked_) {
        // Completion is unknown, the device is lost, or a previous cleanup
        // failed: no caller-side release and no driver call. The entry stays
        // live and is accounted as retained when the session is drained.
        return false;
    }
    if (kind == Kind::Buffer || kind == Kind::DeviceMemory) {
        // A mapping is a property of the memory, but it must be removed before
        // either its buffer or the memory is released. If it cannot be removed,
        // nothing is freed: the bundle is retained.
        if (!flush_mappings(sink)) {
            blocked_ = true;
            return false;
        }
    }
    bool found = false;
    for (const auto& e : entries_) {
        if (e.kind == kind && e.handle == handle) {
            found = true;
            break;
        }
    }
    if (!found) return true; // already released
    const SinkReply reply = sink.dispose(kind, handle);
    if (!reply.entry_point || !reply.executed) {
        // No entry point, or the destroy/free call failed: the object stays in
        // the ledger so drain() counts it and every parent as abandoned. No
        // parent may be destroyed after a failed child.
        blocked_ = true;
        return false;
    }
    remove(kind, handle);
    totals_.disposed += 1;
    return true;
}

void Ledger::settle(Completion outcome) {
    if (abandoned_sticky_ && outcome != Completion::DeviceLost) return;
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
    if (state_ == State::Quarantined || blocked_) {
        // Deferred disposal: the driver is not asked to unmap or destroy
        // anything that may still be executing, and the device is not destroyed
        // while its explicit children are alive. The bundle is retained on
        // purpose, and the abandonment is sticky.
        blocked_ = true;
        abandoned_sticky_ = true;
        abandon_entries();
        return totals_;
    }
    // Remove every tracked mapping before any buffer or memory is released.
    // The same ordering applies to Complete and confirmed DeviceLost.
    if (!flush_mappings(sink)) {
        blocked_ = true;
        abandoned_sticky_ = true;
        abandon_entries();
        return totals_;
    }
    // Explicit dependency order, not reverse creation order: a buffer recorded
    // before its memory is still destroyed before that memory, and every parent
    // is destroyed after all of its children.
    while (!entries_.empty()) {
        std::size_t best = 0;
        for (std::size_t i = 1; i < entries_.size(); ++i) {
            if (dependency_order(entries_[i].kind) <
                dependency_order(entries_[best].kind)) {
                best = i;
            }
        }
        const Entry e = entries_[best];
        const SinkReply reply = sink.dispose(e.kind, e.handle);
        if (!reply.entry_point || !reply.executed) {
            // No parent may be destroyed after a failed child. The affected
            // object and everything not yet released are retained.
            blocked_ = true;
            abandoned_sticky_ = true;
            break;
        }
        entries_.erase(entries_.begin() + static_cast<std::ptrdiff_t>(best));
        totals_.disposed += 1;
    }
    if (blocked_) abandon_entries();
    return totals_;
}

Totals Ledger::abandon_all() {
    // No disposal path exists at all. The session becomes permanently
    // non-disposable: a later release() must not claim the object was freed.
    state_ = State::Quarantined;
    blocked_ = true;
    abandoned_sticky_ = true;
    abandon_entries();
    return totals_;
}

} // namespace lifetime
} // namespace vulkan
} // namespace hypercine
