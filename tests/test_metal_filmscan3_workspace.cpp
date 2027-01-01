// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// #45 S3a/S3b: Metal workspace admission before any allocation (42-buffer
// S1 model + S2 admission), replacement overlap and rollback observation, and
// warm-path reuse. Built only under HYPERCINE_ENABLE_METAL; mandatory GPU,
// no skip and no CPU fallback. 8K/12K/17K are refused, never allocated.
#include "../src/core/encoder_backend_selection.h"
#include "../src/core/filmscan3_memory.h"
#include "metal_audit.h"
#include "filmscan3_stride_source.h"

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>
#include <sys/resource.h>
#include <type_traits>
#include <utility>

using namespace hypercine::standalone;
using namespace hypercine::standalone::detail;
using metal_test::Equal;
using metal_test::EqualPacket;
using reference_fixture::GeneratePhase3AFrame;
using reference_fixture::Phase3APattern;

namespace {
constexpr int kW1080 = 1920, kH1080 = 1080;
constexpr int kW4K = 3840, kH4K = 2160;
constexpr FilmScan3Geometry G1080{1920, 1080};
constexpr std::size_t kStride1080 = static_cast<std::size_t>(kW1080) * 4u;
constexpr std::size_t kStride4K = static_cast<std::size_t>(kW4K) * 4u;
constexpr std::size_t kResident1080 = 31622400u, kLargest1080 = 8294400u;
constexpr std::size_t kResident4K = 126489600u, kLargest4K = 33177600u;
constexpr std::size_t kOverlap1080To4K = 158112000u;
constexpr std::size_t kBudget140M = 140000000u;
constexpr std::uint64_t kNoCallerCeiling = ~std::uint64_t{0};

int checks = 0, failures = 0;

void Check(bool ok, const std::string& what) {
    ++checks;
    if (!ok) {
        ++failures;
        std::printf("FAIL %s\n", what.c_str());
    }
}

template <class F> bool ThrowsLength(F fn) {
    try { fn(); }
    catch (const std::length_error&) { return true; }
    catch (...) { return false; }
    return false;
}
template <class F> bool RefusedFor(F fn, const char* reason) {
    try { fn(); }
    catch (const std::length_error& e) {
        return std::string(e.what()).find(reason) != std::string::npos;
    }
    return false;
}
template <class F> bool ThrowsBadAlloc(F fn) {
    try { fn(); }
    catch (const std::bad_alloc&) { return true; }
    catch (...) { return false; }
    return false;
}
template <class F> bool ThrowsInvalid(F fn) {
    try { fn(); }
    catch (const std::invalid_argument&) { return true; }
    catch (...) { return false; }
    return false;
}

AlignedVector<uint8_t> MakeFrame(int w, int h, int frame,
                                 std::uint32_t seed = 0x1337beefu) {
    AlignedVector<uint8_t> out(static_cast<std::size_t>(w) * 4u *
                               static_cast<std::size_t>(h));
    GeneratePhase3AFrame(w, h, frame, Phase3APattern::DeterministicNoise,
                         out.data(), w * 4, seed);
    return out;
}

void TransformFrame(Frontend& frontend, int w, int h, int frame,
                     bool audit = true, std::uint32_t seed = 0x1337beefu) {
    const auto input = MakeFrame(w, h, frame, seed);
    frontend.Transform(input.data(), input.size(), w, h,
                       static_cast<std::size_t>(w) * 4u, audit);
}

void EqualPyramid(const FrontendFrame& cpu, const FrontendFrame& metal) {
    for (int c = 0; c < 3; ++c) {
        Equal(cpu.color[c], metal.color[c], c, 0, 0);
        for (int l = 0; l < 3; ++l)
            for (int b = 0; b < 4; ++b)
                Equal(cpu.levels[c][l].bands[b], metal.levels[c][l].bands[b],
                      c, l + 1, b);
    }
}

template <class T, class = void> struct HasOverlap : std::false_type {};
template <class T> struct HasOverlap<T, std::void_t<
    decltype(std::declval<T&>().OverlapsNextFrame())>> : std::true_type {};

template <class T> void RetireCompletedBorrow(T& frontend) {
    if constexpr (HasOverlap<T>::value) frontend.ReleaseBorrowedFrame();
}

bool SameState(const FilmScan3State& a, const FilmScan3State& b) {
    return a.frame_index == b.frame_index && a.fs_rate_limiter == b.fs_rate_limiter &&
           a.previous_sample_bytes == b.previous_sample_bytes &&
           a.fs_overbitrate == b.fs_overbitrate;
}

void CheckNoAllocation(const MetalTiming& before, const MetalTiming& after) {
    Check(after.buffer_allocations == before.buffer_allocations &&
              after.peak_buffer_bytes == before.peak_buffer_bytes &&
              after.peak_device_allocated_bytes == before.peak_device_allocated_bytes,
          "refusal touched the allocation counters");
    Check(after.workspace_generation == before.workspace_generation &&
              after.replacement_overlap_bytes == before.replacement_overlap_bytes &&
              after.peak_replacement_overlap_bytes == before.peak_replacement_overlap_bytes &&
              after.replacement_device_allocated_bytes == before.replacement_device_allocated_bytes &&
              after.replacement_device_delta_bytes == before.replacement_device_delta_bytes &&
              after.post_switch_device_allocated_bytes == before.post_switch_device_allocated_bytes,
          "refusal touched the workspace generation or replacement observation");
    Check(after.upload_copies == before.upload_copies &&
              after.overlapped_upload_copies == before.overlapped_upload_copies &&
              after.uploaded_bytes == before.uploaded_bytes &&
              after.command_buffers == before.command_buffers,
          "refusal uploaded input or submitted GPU work");
}

void CompareFrame(const FilmScan3Frame& cpu, const FilmScan3Frame& metal,
                  int frame) {
    try {
        EqualPacket(cpu.sample, metal.sample);
    } catch (const std::exception& e) {
        Check(false, "frame " + std::to_string(frame) + " packet differs: " + e.what());
        return;
    }
    Check(cpu.coefficient_hash == FilmScan3CoefficientHash::Full &&
              metal.coefficient_hash == FilmScan3CoefficientHash::Full,
          "frame " + std::to_string(frame) + " lost full coefficient hashing");
    for (int k = 0; k < 30; ++k)
        Check(cpu.coefficient_fnv64[k] == metal.coefficient_fnv64[k],
              "frame " + std::to_string(frame) + " coefficient hash " +
                  std::to_string(k) + " differs");
    Check(cpu.tables.quant == metal.tables.quant,
          "frame " + std::to_string(frame) + " quant tables differ");
    Check(cpu.tables.scale == metal.tables.scale,
          "frame " + std::to_string(frame) + " scale tables differ");
    Check(cpu.state.fs_overbitrate == metal.state.fs_overbitrate,
          "frame " + std::to_string(frame) + " hysteresis differs");
    Check(cpu.state.fs_rate_limiter == metal.state.fs_rate_limiter,
          "frame " + std::to_string(frame) + " rate limiter differs");
    Check(cpu.state.frame_index == metal.state.frame_index,
          "frame " + std::to_string(frame) + " frame index differs");
    Check(cpu.state.previous_sample_bytes == metal.state.previous_sample_bytes,
          "frame " + std::to_string(frame) + " previous sample size differs");
    Check(cpu.sample.size() == metal.sample.size(),
          "frame " + std::to_string(frame) + " sample size differs");
}

// ---- S3a 1: real device facts, mandatory GPU --------------------------------
void RealFacts() {
    auto frontend = detail::MetalFrontend(G1080);
    const auto facts = detail::ReadMetalWorkspaceFacts(*frontend);
    std::printf("Metal device: %s\n", frontend->DeviceName().c_str());
    std::printf("device facts: maxBufferLength=%llu recommendedMaxWorkingSetSize=%llu "
                "physicalMemory=%llu currentAllocatedSize=%llu os_proc_available_memory=%llu\n",
                static_cast<unsigned long long>(facts.max_buffer_length_bytes),
                static_cast<unsigned long long>(facts.recommended_working_set_bytes),
                static_cast<unsigned long long>(facts.physical_memory_bytes),
                static_cast<unsigned long long>(facts.current_allocated_bytes),
                static_cast<unsigned long long>(facts.process_available_bytes));
    Check(!frontend->DeviceName().empty(), "device name is empty");
    Check(facts.max_buffer_length_bytes > 0, "maxBufferLength is 0");
    Check(facts.recommended_working_set_bytes > 0,
          "recommendedMaxWorkingSetSize is 0");
    Check(facts.physical_memory_bytes > 0, "physicalMemory is 0");
    Check(facts.current_allocated_bytes > 0, "currentAllocatedSize is 0");
    if (facts.process_available_bytes > 0)
        Check(facts.process_available_bytes > 0,
              "os_proc_available_memory is positive but reported zero");
    else
        std::printf("INFO os_proc_available_memory is not available on this OS (0); "
                    "the physicalMemory fallback is the shared-memory guard\n");
}

// ---- S3a 2: 1080p/4K cold workspaces ---------------------------------------
void ColdGeometry() {
    const auto m1080 = ModelFilmScan3Workspace(kW1080, kH1080);
    const auto m4k = ModelFilmScan3Workspace(kW4K, kH4K);
    Check(m1080.ok && m1080.buffer_count == 42 &&
              m1080.resident_bytes == kResident1080 &&
              m1080.largest_buffer_bytes == kLargest1080,
          "1080p S1 workspace model mismatch");
    Check(m4k.ok && m4k.buffer_count == 42 &&
              m4k.resident_bytes == kResident4K &&
              m4k.largest_buffer_bytes == kLargest4K,
          "4K S1 workspace model mismatch");

    auto frontend = detail::MetalFrontend(G1080);
    const auto start = detail::ReadMetalTiming(*frontend);
    TransformFrame(*frontend, kW1080, kH1080, 0);
    const auto cold1080 = detail::ReadMetalTiming(*frontend);
    Check(cold1080.buffer_allocations - start.buffer_allocations == 42u,
          "1080p cold did not allocate 42 buffers");
    Check(cold1080.peak_buffer_bytes == kResident1080,
          "1080p cold resident peak mismatch");
    Check(cold1080.workspace_generation == start.workspace_generation + 1,
          "1080p cold generation did not advance once");
    Check(cold1080.replacement_overlap_bytes == 0 &&
              cold1080.peak_replacement_overlap_bytes == 0,
          "first allocation reported a replacement overlap");

    TransformFrame(*frontend, kW4K, kH4K, 0);
    const auto cold4k = detail::ReadMetalTiming(*frontend);
    Check(cold4k.buffer_allocations - cold1080.buffer_allocations == 42u,
          "4K cold did not allocate 42 buffers");
    Check(cold4k.peak_buffer_bytes == kResident4K,
          "4K cold resident peak mismatch");
    Check(cold4k.workspace_generation == cold1080.workspace_generation + 1,
          "4K cold generation did not advance once");
    std::printf("COLD 1080p buffers=42 resident=%zu largest=%zu; "
                "4K buffers=42 resident=%zu largest=%zu\n",
                kResident1080, kLargest1080, kResident4K, kLargest4K);
}

// ---- S3a 3: 1080p warm path -------------------------------------------------
void WarmPath1080p() {
    auto frontend = detail::MetalFrontend(G1080);
    TransformFrame(*frontend, kW1080, kH1080, 0);
    const auto warm = detail::ReadMetalTiming(*frontend);
    for (int i = 1; i <= 4; ++i)
        TransformFrame(*frontend, kW1080, kH1080, i);
    const auto after = detail::ReadMetalTiming(*frontend);
    Check(after.buffer_allocations == warm.buffer_allocations,
          "1080p warm path allocated buffers");
    Check(after.workspace_generation == warm.workspace_generation,
          "1080p warm path changed the workspace generation");
    std::printf("WARM 1080p: 0 buffer allocations over 4 frames\n");
}

// ---- S3b 1+2: 1080p<->4K replacement overlap -------------------------------
void OverlapSwitch() {
    auto frontend = detail::MetalFrontend(G1080);
    TransformFrame(*frontend, kW1080, kH1080, 0);
    const auto warm1080 = detail::ReadMetalTiming(*frontend);
    TransformFrame(*frontend, kW4K, kH4K, 0);
    const auto after1080To4K = detail::ReadMetalTiming(*frontend);
    Check(after1080To4K.replacement_overlap_bytes == kOverlap1080To4K,
          "1080p->4K replacement overlap mismatch");
    Check(after1080To4K.peak_replacement_overlap_bytes == kOverlap1080To4K,
          "1080p->4K peak replacement overlap mismatch");
    Check(after1080To4K.replacement_device_allocated_bytes >= kOverlap1080To4K,
          "replacement device allocation was below the old+new overlap");
    Check(after1080To4K.replacement_device_delta_bytes >= kResident4K,
          "replacement device delta was below the new resident workspace");
    Check(after1080To4K.workspace_generation ==
              warm1080.workspace_generation + 1,
          "1080p->4K generation did not advance once");
    Check(after1080To4K.post_switch_device_allocated_bytes > 0,
          "post-switch device allocation missing");

    TransformFrame(*frontend, kW4K, kH4K, 1);
    const auto warm4K = detail::ReadMetalTiming(*frontend);
    Check(warm4K.buffer_allocations == after1080To4K.buffer_allocations,
          "4K warm path allocated buffers");

    TransformFrame(*frontend, kW1080, kH1080, 1);
    const auto after4KTo1080 = detail::ReadMetalTiming(*frontend);
    Check(after4KTo1080.replacement_overlap_bytes == kOverlap1080To4K,
          "4K->1080p replacement overlap mismatch");
    Check(after4KTo1080.peak_replacement_overlap_bytes == kOverlap1080To4K,
          "4K->1080p peak replacement overlap mismatch");
    Check(after4KTo1080.workspace_generation ==
              warm4K.workspace_generation + 1,
          "4K->1080p generation did not advance once");

    TransformFrame(*frontend, kW1080, kH1080, 2);
    const auto warm1080Again = detail::ReadMetalTiming(*frontend);
    Check(warm1080Again.buffer_allocations == after4KTo1080.buffer_allocations,
          "1080p warm path after returning allocated buffers");
    std::printf("OVERLAP 1080p->4K=%zu peak=%zu device_allocated=%zu delta=%zu "
                "generation=%u; 4K->1080p=%zu\n",
                after1080To4K.replacement_overlap_bytes,
                after1080To4K.peak_replacement_overlap_bytes,
                after1080To4K.replacement_device_allocated_bytes,
                after1080To4K.replacement_device_delta_bytes,
                after1080To4K.workspace_generation,
                after4KTo1080.replacement_overlap_bytes);
}

// ---- S3a 4: aggregated session budget refusal --------------------------------
void BudgetRefusal() {
    auto frontend = detail::MetalFrontend(G1080);
    TransformFrame(*frontend, kW1080, kH1080, 0);
    const auto before = detail::ReadMetalTiming(*frontend);
    Check(before.buffer_allocations == 42u,
          "fresh 1080p workspace did not allocate 42 buffers");
    detail::SetMetalWorkspaceBudget(*frontend, kBudget140M);
    Check(ThrowsLength([&] { TransformFrame(*frontend, kW4K, kH4K, 0); }),
          "4K switch was not refused by the aggregated session budget");
    const auto after = detail::ReadMetalTiming(*frontend);
    Check(after.buffer_allocations == before.buffer_allocations,
          "budget-refused switch allocated buffers");
    Check(after.workspace_generation == before.workspace_generation,
          "budget-refused switch changed the workspace generation");
    Check(after.replacement_overlap_bytes == before.replacement_overlap_bytes &&
              after.peak_replacement_overlap_bytes ==
                  before.peak_replacement_overlap_bytes,
          "budget-refused switch changed the overlap timing");
    TransformFrame(*frontend, kW1080, kH1080, 1);
    const auto warm = detail::ReadMetalTiming(*frontend);
    Check(warm.buffer_allocations == before.buffer_allocations,
          "old 1080p workspace was not kept after the budget refusal");
    std::printf("REFUSED aggregated-budget: 1080p warm, budget=%zu, "
                "4K refused before any allocation\n", kBudget140M);
}

// ---- S3a 5: maxBufferLength refusal before the first allocation -------------
void MaxBufferRefusal() {
    auto frontend = detail::MetalFrontend(G1080);
    TransformFrame(*frontend, kW1080, kH1080, 0);
    const auto real = detail::ReadMetalWorkspaceFacts(*frontend);
    auto limited = real;
    limited.max_buffer_length_bytes = kLargest4K - 1u;
    detail::SetMetalWorkspaceLimitsForTests(*frontend, limited);
    detail::SetMetalWorkspaceBudget(*frontend, kNoCallerCeiling);
    const auto before = detail::ReadMetalTiming(*frontend);
    Check(ThrowsLength([&] { TransformFrame(*frontend, kW4K, kH4K, 0); }),
          "4K transform was not refused by maxBufferLength");
    const auto after = detail::ReadMetalTiming(*frontend);
    Check(after.buffer_allocations == before.buffer_allocations,
          "maxBufferLength refusal allocated buffers");
    Check(after.workspace_generation == before.workspace_generation,
          "maxBufferLength refusal changed the workspace generation");
    Check(after.replacement_overlap_bytes == before.replacement_overlap_bytes,
          "maxBufferLength refusal changed the overlap timing");
    detail::ClearMetalWorkspaceLimitsForTests(*frontend);
    TransformFrame(*frontend, kW1080, kH1080, 1);
    Check(detail::ReadMetalTiming(*frontend).buffer_allocations ==
              before.buffer_allocations,
          "old 1080p workspace was not kept after the maxBufferLength refusal");
    std::printf("REFUSED maxBufferLength: injected largest-1=%zu, "
                "4K refused before the first allocation\n", kLargest4K - 1u);
}

// ---- S3a 6: available shared memory refusal --------------------------------
void SharedMemoryRefusal() {
    auto frontend = detail::MetalFrontend(G1080);
    TransformFrame(*frontend, kW1080, kH1080, 0);
    const auto real = detail::ReadMetalWorkspaceFacts(*frontend);
    auto limited = real;
    limited.process_available_bytes = kResident4K - 1u;
    detail::SetMetalWorkspaceLimitsForTests(*frontend, limited);
    detail::SetMetalWorkspaceBudget(*frontend, kNoCallerCeiling);
    const auto before = detail::ReadMetalTiming(*frontend);
    Check(ThrowsLength([&] { TransformFrame(*frontend, kW4K, kH4K, 0); }),
          "4K transform was not refused by the available shared memory");
    const auto after = detail::ReadMetalTiming(*frontend);
    Check(after.buffer_allocations == before.buffer_allocations,
          "shared-memory refusal allocated buffers");
    Check(after.workspace_generation == before.workspace_generation,
          "shared-memory refusal changed the workspace generation");
    Check(after.replacement_overlap_bytes == before.replacement_overlap_bytes,
          "shared-memory refusal changed the overlap timing");
    detail::ClearMetalWorkspaceLimitsForTests(*frontend);
    TransformFrame(*frontend, kW1080, kH1080, 1);
    Check(detail::ReadMetalTiming(*frontend).buffer_allocations ==
              before.buffer_allocations,
          "old 1080p workspace was not kept after the shared-memory refusal");
    std::printf("REFUSED shared-memory: injected available-1=%zu, "
                "4K refused before the first allocation\n", kResident4K - 1u);
}

// Fail only the intended guard: the current device total includes memory
// beyond this session's old slot. Caller and per-buffer caps cannot win.
void DeviceLimitRefusal(bool physical) {
    auto frontend = detail::MetalFrontend(G1080);
    TransformFrame(*frontend, kW1080, kH1080, 0, true);
    const auto before = detail::ReadMetalTiming(*frontend);
    auto facts = detail::ReadMetalWorkspaceFacts(*frontend);
    facts.current_allocated_bytes = 2 * kResident1080;
    const auto limit = facts.current_allocated_bytes + kResident4K - 1u;
    facts.recommended_working_set_bytes = physical ? kNoCallerCeiling : limit;
    facts.physical_memory_bytes = physical ? limit : kNoCallerCeiling;
    facts.process_available_bytes = physical ? 0 : kNoCallerCeiling;
    detail::SetMetalWorkspaceLimitsForTests(*frontend, facts);
    const auto* reason = physical ? "physical memory fallback" : "device-working-set";
    Check(RefusedFor([&] { TransformFrame(*frontend, kW4K, kH4K, 0, true); }, reason),
          std::string("missing independent refusal: ") + reason);
    CheckNoAllocation(before, detail::ReadMetalTiming(*frontend));
    detail::ClearMetalWorkspaceLimitsForTests(*frontend);
    TransformFrame(*frontend, kW1080, kH1080, 1, true);
    Check(detail::ReadMetalTiming(*frontend).workspace_generation == before.workspace_generation &&
              detail::ReadMetalTiming(*frontend).buffer_allocations == before.buffer_allocations,
          "old workspace was not reusable after device limit refusal");
    TransformFrame(*frontend, kW4K, kH4K, 0, true);
    const auto after = detail::ReadMetalTiming(*frontend);
    Check(after.workspace_generation == before.workspace_generation + 1 &&
              after.buffer_allocations == before.buffer_allocations + 42 &&
              after.replacement_overlap_bytes == kOverlap1080To4K,
          "replacement did not succeed after restoring real device limits");
    std::printf("DEVICE LIMIT %s cap=%llu\n", reason,
                static_cast<unsigned long long>(limit));
}

// ---- S3a 7: 8K/12K/17K with 0 Metal allocations ----------------------------
void LargeGeometryRefusal() {
    auto frontend = detail::MetalFrontend(G1080);
    TransformFrame(*frontend, kW1080, kH1080, 0);
    const auto before = detail::ReadMetalTiming(*frontend);
    const auto factsBefore = detail::ReadMetalWorkspaceFacts(*frontend);
    Check(ThrowsLength([&] {
              frontend->Transform(nullptr, 0, 7680, 4320, 7680u * 4u);
          }),
          "8K was not refused before any Metal buffer");
    Check(ThrowsLength([&] {
              frontend->Transform(nullptr, 0, 12288, 8040, 12288u * 4u);
          }),
          "12K was not refused before any Metal buffer");
    Check(ThrowsInvalid([&] {
              frontend->Transform(nullptr, 0, 17520, 8040, 17520u * 4u);
          }),
          "17K was not refused by form");
    const auto after = detail::ReadMetalTiming(*frontend);
    const auto factsAfter = detail::ReadMetalWorkspaceFacts(*frontend);
    Check(after.buffer_allocations == before.buffer_allocations,
          "8K/12K/17K allocated Metal buffers");
    Check(after.workspace_generation == before.workspace_generation,
          "8K/12K/17K changed the workspace generation");
    Check(factsAfter.current_allocated_bytes ==
              factsBefore.current_allocated_bytes,
          "8K/12K/17K changed the device currentAllocatedSize");
    TransformFrame(*frontend, kW1080, kH1080, 1);
    Check(detail::ReadMetalTiming(*frontend).buffer_allocations ==
              before.buffer_allocations,
          "1080p after large-geometry refusals allocated buffers");
    std::printf("REFUSED 8K/12K/17K before any Metal buffer; buffers=%u "
                "device_current_allocated=%llu unchanged\n",
                after.buffer_allocations,
                static_cast<unsigned long long>(factsAfter.current_allocated_bytes));
}

// ---- S3a 8: the declared session budget reaches the Metal frontend ---------
void SelectionBinding() {
    const auto device = detail::ProbeMetalEncoderDevice();
    Check(device.metal_available, "Metal device probe reported unavailable");
    Check(device.metal_max_buffer_length_bytes > 0 &&
              device.metal_recommended_working_set_bytes > 0,
          "Metal device probe facts are zero");
    if (!device.metal_available) return;

    EncoderSessionConfig config;
    config.codec = CodecFamily::FilmScan3;
    config.quality = hypercine::EncodingQuality::FilmScan3;
    config.pixel_format = SourcePixelFormat::Bgra8;
    config.width = kW1080;
    config.height = kH1080;
    config.input_stride_bytes = kStride1080;
    config.input_bytes = kStride1080 * static_cast<std::uint64_t>(kH1080);
    config.frame_rate = Rational{30, 1};
    config.gop = GopMode::IntraGop1;
    config.progressive = true;
    config.backend = SessionBackend::Metal;
    config.allow_cpu_scalar_fallback = false;
    config.gpu_memory_budget_bytes = kBudget140M;
    config.max_sample_bytes = 0;
    config.diagnostic = DiagnosticMode::CoefficientFnv64;

    EncoderSession session(config, device);
    Check(session.active() &&
              session.selection().effective.effective_backend ==
                  SessionBackend::Metal,
          "Metal session was not selected");
    const auto input = MakeFrame(kW1080, kH1080, 0);
    const auto frame = session.Encode(input.data(), input.size(), kStride1080);
    Check(!frame.sample.empty(), "1080p Metal session frame is empty");
    const auto frontend = session.selection().frontend;
    Check(frontend && frontend->Backend() == FrontendBackend::Metal,
          "selected frontend is not Metal");
    const auto before = detail::ReadMetalTiming(*frontend);
    Check(before.buffer_allocations == 42u,
          "Metal session first frame did not allocate 42 buffers");
    const auto big = MakeFrame(kW4K, kH4K, 0);
    Check(ThrowsLength([&] {
              frontend->Transform(big.data(), big.size(), kW4K, kH4K, kStride4K);
          }),
          "session-bound 140 MB budget did not refuse the 1080p->4K switch");
    const auto after = detail::ReadMetalTiming(*frontend);
    Check(after.buffer_allocations == before.buffer_allocations,
          "session-refused 4K switch allocated buffers");
    Check(after.workspace_generation == before.workspace_generation,
          "session-refused 4K switch changed the generation");
    const auto again = MakeFrame(kW1080, kH1080, 1);
    Check(!session.Encode(again.data(), again.size(), kStride1080).sample.empty(),
          "1080p session was blocked after the refused 4K switch");

    // A 1080p Metal session with the same 140 M budget remains possible.
    EncoderSessionConfig small = config;
    small.gpu_memory_budget_bytes = kBudget140M;
    EncoderSession allowed(small, device);
    const auto allowedFrame =
        allowed.Encode(input.data(), input.size(), kStride1080);
    Check(!allowedFrame.sample.empty(),
          "1080p Metal session with a 140 M budget was refused");
    std::printf("SELECTION Metal session budget=%zu bound before "
                "FrontendAccess::Use; 1080p admitted, 4K switch refused\n",
                kBudget140M);
}

// ---- S3b 3: a budget refusal preserves workspace and packets -----------------
void RefusalPreservesState() {
    auto frontend = detail::MetalFrontend(G1080);
    TransformFrame(*frontend, kW1080, kH1080, 0);
    detail::SetMetalWorkspaceBudget(*frontend, kBudget140M);

    const auto input = MakeFrame(kW1080, kH1080, 0, 0x1337beefu);
    const auto cpuPyramid = detail::CpuFrontend(G1080)->Transform(
        input.data(), input.size(), kW1080, kH1080, kStride1080, true);
    const auto pyramidBefore = frontend->Transform(
        input.data(), input.size(), kW1080, kH1080, kStride1080, true);
    EqualPyramid(cpuPyramid, pyramidBefore);

    FilmScan3Encoder before;
    detail::FrontendAccess::Use(before, frontend);
    const auto packetBefore =
        before.Encode(input.data(), input.size(), kStride1080);
    // The packet has been packed. The next raw frontend probe is serial; do
    // not accidentally turn it into a second-slot request on #737.
    RetireCompletedBorrow(*frontend);
    const auto timingBefore = detail::ReadMetalTiming(*frontend);

    Check(ThrowsLength([&] { TransformFrame(*frontend, kW4K, kH4K, 0); }),
          "budget refusal on the switch is missing");
    const auto timingAfter = detail::ReadMetalTiming(*frontend);
    Check(timingAfter.buffer_allocations == timingBefore.buffer_allocations,
          "refusal on the switch allocated buffers");
    Check(timingAfter.workspace_generation == timingBefore.workspace_generation,
          "refusal on the switch changed the generation");
    Check(timingAfter.replacement_overlap_bytes ==
                  timingBefore.replacement_overlap_bytes &&
              timingAfter.peak_replacement_overlap_bytes ==
                  timingBefore.peak_replacement_overlap_bytes,
          "refusal on the switch changed the last successful overlap");

    const auto pyramidAfter = frontend->Transform(
        input.data(), input.size(), kW1080, kH1080, kStride1080, true);
    EqualPyramid(cpuPyramid, pyramidAfter);
    EqualPyramid(pyramidBefore, pyramidAfter);

    FilmScan3Encoder after;
    detail::FrontendAccess::Use(after, frontend);
    const auto packetAfter =
        after.Encode(input.data(), input.size(), kStride1080);
    try {
        EqualPacket(packetBefore.sample, packetAfter.sample);
    } catch (const std::exception& e) {
        Check(false, std::string("packet after the refusal differs: ") + e.what());
    }
    const auto warm = detail::ReadMetalTiming(*frontend);
    Check(warm.buffer_allocations == timingBefore.buffer_allocations,
          "1080p after the refusal allocated buffers");
    std::printf("REFUSED budget on the switch: 1080p pyramid and packet stay "
                "identical, generation=%u, buffers=%u\n",
                warm.workspace_generation, warm.buffer_allocations);
}

// ---- S3b 4: allocation failure mid-Prepare keeps the old workspace ---------
void AllocationFailureMidPrepare() {
    auto frontend = detail::MetalFrontend(G1080);
    TransformFrame(*frontend, kW1080, kH1080, 0);
    const auto before = detail::ReadMetalTiming(*frontend);
    detail::FailMetalWorkspaceAllocationAfter(*frontend, 5);
    Check(ThrowsBadAlloc([&] { TransformFrame(*frontend, kW4K, kH4K, 0); }),
          "Prepare did not throw bad_alloc after 5 buffer allocations");
    const auto failed = detail::ReadMetalTiming(*frontend);
    Check(failed.buffer_allocations - before.buffer_allocations == 5u,
          "failed Prepare did not allocate exactly 5 buffers");
    Check(failed.workspace_generation == before.workspace_generation,
          "failed Prepare changed the workspace generation");
    Check(failed.replacement_overlap_bytes == before.replacement_overlap_bytes &&
              failed.peak_replacement_overlap_bytes ==
                  before.peak_replacement_overlap_bytes,
          "failed Prepare changed the last successful overlap");

    const auto input = MakeFrame(kW1080, kH1080, 0, 0x1337beefu);
    const auto cpuPyramid = detail::CpuFrontend(G1080)->Transform(
        input.data(), input.size(), kW1080, kH1080, kStride1080, true);
    const auto afterFailure = frontend->Transform(
        input.data(), input.size(), kW1080, kH1080, kStride1080, true);
    const auto warm = detail::ReadMetalTiming(*frontend);
    Check(warm.buffer_allocations == failed.buffer_allocations,
          "1080p warm path after the failed Prepare allocated buffers");
    EqualPyramid(cpuPyramid, afterFailure);
    std::printf("REFUSED mid-Prepare allocation failure after 5 buffers: old "
                "1080p workspace kept, generation=%u\n",
                warm.workspace_generation);

    detail::FailMetalWorkspaceAllocationAfter(*frontend, 0);
    TransformFrame(*frontend, kW4K, kH4K, 0);
    const auto replaced = detail::ReadMetalTiming(*frontend);
    Check(replaced.buffer_allocations - warm.buffer_allocations == 42u,
          "4K replacement after clearing the seam did not allocate 42 buffers");
    Check(replaced.workspace_generation == warm.workspace_generation + 1,
          "4K replacement after clearing the seam did not advance generation");
    Check(replaced.replacement_overlap_bytes == kOverlap1080To4K,
          "4K replacement after clearing the seam lost the overlap");
    std::printf("PASS 4K replacement after the cleared seam: 42 new buffers, "
                "overlap=%zu\n", replaced.replacement_overlap_bytes);
}

// ---- S3b 5: a refused replacement leaves the encoder state intact -----------
void EncodeState() {
    auto frontend = detail::MetalFrontend(G1080);
    FilmScan3Encoder metal;
    detail::FrontendAccess::Use(metal, frontend);
    FilmScan3Encoder cpu(G1080);

    const auto f0 = MakeFrame(kW1080, kH1080, 0, 0x1337beefu);
    const auto c0 = cpu.Encode(f0.data(), f0.size(), kStride1080);
    const auto m0 = metal.Encode(f0.data(), f0.size(), kStride1080);
    CompareFrame(c0, m0, 0);

    detail::SetMetalWorkspaceBudget(*frontend, kBudget140M);
    Check(ThrowsLength([&] { TransformFrame(*frontend, kW4K, kH4K, 0); }),
          "direct 4K transform did not honour the 140 M budget");

    const auto f1 = MakeFrame(kW1080, kH1080, 1, 0x1337beefu);
    const auto c1 = cpu.Encode(f1.data(), f1.size(), kStride1080);
    const auto m1 = metal.Encode(f1.data(), f1.size(), kStride1080);
    CompareFrame(c1, m1, 1);
    Check(m1.state.frame_index == 1 &&
              m1.state.fs_rate_limiter == c1.state.fs_rate_limiter &&
              m1.state.previous_sample_bytes == c1.state.previous_sample_bytes,
          "encoder state after the refused replacement differs from the CPU reference");
    std::printf("PASS encode state after a refused replacement: frame_index=%u "
                "limiter=%d previous_sample_bytes=%zu, packet equal\n",
                m1.state.frame_index, m1.state.fs_rate_limiter,
                m1.state.previous_sample_bytes);
}

// #737 adds explicit submit/complete to Frontend. Compile the same gate on
// #719 alone (two resident frontends) and on the composed build (two occupied
// slots in one frontend). The latter must exercise actual borrowed buffers.
template <class T> void WorkspacePeak(bool require_overlap) {
    constexpr std::size_t paddedStride = kStride1080 + 64u;
    const auto input = MakeFrame(kW1080, kH1080, 0);
    const auto second = MakeFrame(kW1080, kH1080, 1);
    AlignedVector<uint8_t> padded(paddedStride * kH1080);
    for (int row = 0; row < kH1080; ++row)
        std::memcpy(padded.data() + row * paddedStride,
                    second.data() + row * kStride1080, kStride1080);
    const auto staged = ModelFilmScan3Workspace(kW1080, kH1080, paddedStride - kStride1080);
    Check(staged.ok && staged.resident_bytes == kResident1080 + 64u * (kH1080 - 1),
          "staged replacement model does not include padded input rows");

    auto target = detail::MetalFrontend(G1080);
    FilmScan3Encoder metal, cpu(G1080);
    detail::FrontendAccess::Use(metal, target);
    CompareFrame(cpu.Encode(input.data(), input.size(), kStride1080),
                 metal.Encode(input.data(), input.size(), kStride1080), 0);
    const auto state = metal.state();
    const auto warm = detail::ReadMetalTiming(*target);
    std::shared_ptr<T> slots = detail::MetalFrontend(G1080);
    std::shared_ptr<T> separate;
    const auto current = [&] { return detail::ReadMetalWorkspaceFacts(*target).current_allocated_bytes; };
    const auto old = current();
    std::uint64_t withOne = 0;
    const auto tryPeak = [&] {
        const auto withTwo = current();
        Check(withOne >= old + kResident1080 && withTwo >= withOne + kResident1080,
              "two occupied slots did not each add at least one modeled workspace");
        const auto modeledPeak = 3u * kResident1080 + staged.resident_bytes;
        Check(withTwo + staged.resident_bytes >= modeledPeak,
              "peak did not include old workspace + replacement + both slots");
        const auto cap = withOne + staged.resident_bytes;
        for (const bool physical : {false, true}) {
            auto facts = detail::ReadMetalWorkspaceFacts(*target);
            facts.recommended_working_set_bytes = physical ? kNoCallerCeiling : cap;
            facts.physical_memory_bytes = physical ? cap : kNoCallerCeiling;
            facts.process_available_bytes = physical ? 0 : kNoCallerCeiling;
            detail::SetMetalWorkspaceLimitsForTests(*target, facts);
            const auto* reason = physical ? "physical memory fallback" : "device-working-set";
            Check(RefusedFor([&] { metal.Encode(padded.data(), padded.size(), paddedStride); }, reason),
                  std::string("peak with one-slot headroom did not refuse: ") + reason);
            CheckNoAllocation(warm, detail::ReadMetalTiming(*target));
            Check(SameState(state, metal.state()), "peak refusal advanced live encoder state");
            detail::ClearMetalWorkspaceLimitsForTests(*target);
            Check(current() == withTwo, "peak refusal changed device allocation");
        }
        std::printf("PEAK model=%zu old=%zu staged=%zu slots=2x%zu device=%llu cap=%llu\n",
                    modeledPeak, kResident1080, staged.resident_bytes, kResident1080,
                    static_cast<unsigned long long>(withTwo + staged.resident_bytes),
                    static_cast<unsigned long long>(cap));
        return cap;
    };
    std::uint64_t cap;
    if constexpr (HasOverlap<T>::value) {
        if (!slots->OverlapsNextFrame()) throw std::runtime_error("Metal overlap unavailable");
        const auto submit = [&](const auto& frame) {
            slots->SubmitTransform(frame.data(), frame.size(), kW1080, kH1080, kStride1080);
        };
        submit(input);
        {
            const auto first = slots->CompleteTransform();
            const auto& band = first.levels[0][0].bands[1];
            const auto* storage = band.samples();
            if (!storage || band.sample_count() == 0 || !band.pixels.empty())
                throw std::runtime_error("first slot did not return borrowed Metal storage");
            const std::vector<int16_t> snapshot(storage, storage + band.sample_count());
            const auto firstTiming = detail::ReadMetalTiming(*slots);
            withOne = current();
            detail::SetMetalWorkspaceBudget(*slots, kResident1080);
            Check(RefusedFor([&] { submit(second); }, "aggregated-budget"),
                  "one-slot caller budget admitted a second slot with the first borrowed");
            CheckNoAllocation(firstTiming, detail::ReadMetalTiming(*slots));
            Check(std::equal(snapshot.begin(), snapshot.end(), storage),
                  "one-slot refusal changed borrowed coefficients");
        }
        slots->ReleaseBorrowedFrame();
        submit(input);
        {
            const auto first = slots->CompleteTransform();
            const auto& band = first.levels[0][0].bands[1];
            const auto* storage = band.samples();
            if (!storage || band.sample_count() == 0 || !band.pixels.empty())
                throw std::runtime_error("retry did not return borrowed Metal storage");
            Check(detail::ReadMetalTiming(*slots).buffer_allocations == 42,
                  "retry after borrow release did not reuse the existing slot");
            const std::vector<int16_t> snapshot(storage, storage + band.sample_count());
            detail::SetMetalWorkspaceBudget(*slots, 2u * kResident1080);
            submit(second); // slot 0 is borrowed, slot 1 is in flight
            Check(detail::ReadMetalTiming(*slots).buffer_allocations == 84,
                  "second occupied slot did not allocate exactly 42 new buffers");
            cap = tryPeak();
            const auto next = slots->CompleteTransform();
            const auto& nextBand = next.levels[0][0].bands[1];
            Check(nextBand.samples() != storage && nextBand.pixels.empty() &&
                      nextBand.sample_count() == snapshot.size(),
                  "second slot did not return distinct borrowed storage");
            Check(std::equal(snapshot.begin(), snapshot.end(), storage),
                  "overlap/refusal clobbered the first borrowed slot");
        }
        slots->ReleaseBorrowedFrame();
        std::puts("SLOTS #737 borrowed + in-flight; one-slot refusal and release/reuse checked");
    } else {
        if (require_overlap) throw std::runtime_error("#737 overlap API missing from this build");
        TransformFrame(*slots, kW1080, kH1080, 0);
        separate = detail::MetalFrontend(G1080);
        withOne = current();
        TransformFrame(*separate, kW1080, kH1080, 1);
        cap = tryPeak();
        std::puts("SLOTS standalone: two resident Metal frontends (no #737 overlap API)");
    }
    // Dropping the borrow marker alone does not evict #737's cached buffers.
    // Tear down the auxiliary owner(s); retry under the same numeric caps.
    separate.reset();
    slots.reset();
    auto released = detail::ReadMetalWorkspaceFacts(*target);
    Check(released.current_allocated_bytes + staged.resident_bytes <= cap,
          "releasing both slots did not restore headroom at the same cap");
    released.recommended_working_set_bytes = cap;
    released.physical_memory_bytes = cap;
    released.process_available_bytes = 0;
    detail::SetMetalWorkspaceLimitsForTests(*target, released);
    CompareFrame(cpu.Encode(padded.data(), padded.size(), paddedStride),
                 metal.Encode(padded.data(), padded.size(), paddedStride), 1);
    const auto retry = detail::ReadMetalTiming(*target);
    Check(retry.buffer_allocations == warm.buffer_allocations + 42 &&
              retry.workspace_generation == warm.workspace_generation + 1 &&
              retry.replacement_overlap_bytes == kResident1080 + staged.resident_bytes,
          "retry did not replace the target workspace exactly once");
    Check(SameState(cpu.state(), metal.state()), "retry did not restore CPU-exact state");
    std::printf("RETRY under unchanged cap: generation=%u allocations=%u overlap=%zu\n",
                retry.workspace_generation, retry.buffer_allocations,
                retry.replacement_overlap_bytes);
}

// All input is overwritten on pull; each call also checks the actual Metal
// uploads and submits, not just output parity with the serial scalar writer.
std::vector<FilmScan3Frame> EncodeStrides(FilmScan3Encoder& encoder, stride_test::Source& source) {
    return encoder.EncodeSequence(stride_test::Source::Pull, &source);
}

void CompareStrideSequence(FilmScan3Encoder& metal, FilmScan3Encoder& cpu,
                           const Frontend& frontend, stride_test::Source source) {
    const auto before = ReadMetalTiming(frontend);
    stride_test::Source reference(source.geometry, source.pitches, source.first_frame);
    const auto result = EncodeStrides(metal, source);
    const auto after = ReadMetalTiming(frontend);
    Check(result.size() == reference.pitches.size(), "Metal sequence lost a frame");
    unsigned overlaps = 0;
    std::size_t uploaded = 0;
    for (std::size_t n = 0; n < reference.pitches.size(); ++n) {
        const uint8_t* data;
        std::size_t bytes, stride;
        if (!stride_test::Source::Pull(&reference, data, bytes, stride))
            throw std::logic_error("missing reference input");
        uploaded += bytes;
        overlaps += n >= 2 && reference.pitches[n] == reference.pitches[n - 2];
        CompareFrame(cpu.Encode(data, bytes, stride), result.at(n), source.first_frame + static_cast<int>(n));
    }
    Check(SameState(metal.state(), cpu.state()), "Metal sequence state differs from serial scalar");
    Check(after.command_buffers - before.command_buffers == result.size() &&
              after.waits - before.waits == result.size() &&
              after.upload_copies - before.upload_copies == result.size() &&
              after.uploaded_bytes - before.uploaded_bytes == uploaded &&
              after.readback_copies == before.readback_copies,
          "Metal sequence did not consume exactly one upload and one GPU command per frame");
    Check(after.overlapped_upload_copies - before.overlapped_upload_copies == overlaps,
          "Metal sequence overlapped the wrong uploads");
}

void MixedStrideSequences() {
    unsigned packets = 0;
    for (std::string_view pitches : {"AAB", "BBA", "BB", "ABA"}) {
        auto frontend = MetalFrontend(G1080);
        FilmScan3Encoder metal, cpu;
        FrontendAccess::Use(metal, frontend);
        FrontendAccess::Use(cpu, CpuFrontend(G1080, WaveletIsa::Scalar, Cg709Isa::Scalar));
        CompareStrideSequence(metal, cpu, *frontend, {G1080, pitches});
        const auto timing = ReadMetalTiming(*frontend);
        const unsigned workspaces = pitches == "AAB" || pitches == "BBA" ? 3 : 2;
        Check(timing.workspace_generation == workspaces && timing.buffer_allocations == 42 * workspaces,
              "mixed-stride sequence replaced the wrong slot");
        packets += static_cast<unsigned>(pitches.size());
    }
    for (bool reset : {false, true}) {
        auto frontend = MetalFrontend(G1080);
        FilmScan3Encoder metal, cpu;
        FrontendAccess::Use(metal, frontend);
        FrontendAccess::Use(cpu, CpuFrontend(G1080, WaveletIsa::Scalar, Cg709Isa::Scalar));
        CompareStrideSequence(metal, cpu, *frontend, {G1080, "AA"});
        const auto first = ReadMetalTiming(*frontend);
        Check(first.buffer_allocations == 84 && first.workspace_generation == 2,
              "first constant-stride call did not warm two slots");
        if (reset) { metal.Reset(); cpu.Reset(); }
        CompareStrideSequence(metal, cpu, *frontend, {G1080, "BB", 2});
        const auto second = ReadMetalTiming(*frontend);
        Check(second.buffer_allocations == first.buffer_allocations + 84 &&
                  second.workspace_generation == first.workspace_generation + 2,
              "reused encoder did not replace both stride-incompatible slots");
        CompareStrideSequence(metal, cpu, *frontend, {G1080, "BB", 4});
        const auto warm = ReadMetalTiming(*frontend);
        Check(warm.buffer_allocations == second.buffer_allocations &&
                  warm.workspace_generation == second.workspace_generation,
              "compatible slots were not reused after replacement");
        packets += 6;
    }
    std::printf("STRIDE native: %u exact 1080p packets (four fresh sequences, reuse with/without Reset)\n", packets);
}

void MixedStrideBudgetRetry(FilmScan3Geometry geometry, std::size_t resident) {
    const std::size_t stride = 4u * geometry.width;
    // Two tight slots remain live while the new input adds 16 bytes
    // between rows. There is no padding after the final active row.
    const auto padded_bytes = resident + 16u * (geometry.height - 1);
    const auto peak = 2 * resident + padded_bytes;
    const auto padded = ModelFilmScan3Workspace(geometry.width, geometry.height, 16);
    Check(padded.ok && padded.resident_bytes == padded_bytes,
          "padded workspace accounting drifted");
    for (bool deferred : {false, true}) {
        auto frontend = MetalFrontend(geometry);
        FilmScan3Encoder metal(geometry), cpu(geometry);
        FrontendAccess::Use(metal, frontend);
        FrontendAccess::Use(cpu, CpuFrontend(geometry, WaveletIsa::Scalar, Cg709Isa::Scalar));
        CompareStrideSequence(metal, cpu, *frontend, {geometry, "AA"});
        auto warm = ReadMetalTiming(*frontend);
        Check(warm.buffer_allocations == 84 && warm.workspace_generation == 2 &&
                  warm.peak_buffer_bytes == resident, "stride budget test needs two tight slots");
        SetMetalWorkspaceBudget(*frontend, peak - 1);
        stride_test::Source input(geometry, deferred ? "AAB" : "AB", 2);
        Check(RefusedFor([&] { EncodeStrides(metal, input); }, "aggregated-budget"),
              "stride replacement accepted a budget one byte below the two-slot peak");
        // A warm A transform (two if deferred) is legitimate. The failed B
        // replacement itself must not allocate, stage, upload or submit.
        const unsigned accepted_a = deferred ? 2 : 1;
        warm.upload_copies += accepted_a;
        warm.command_buffers += accepted_a;
        warm.uploaded_bytes += accepted_a * stride * geometry.height;
        CheckNoAllocation(warm, ReadMetalTiming(*frontend));
        if (deferred) {
            // Late refusal follows one completed pack; only that frame's
            // state is committed. Retry the uncommitted suffix, not frame 2.
            const auto first = MakeFrame(geometry.width, geometry.height, 2);
            cpu.Encode(first.data(), first.size(), stride);
        }
        Check(SameState(cpu.state(), metal.state()), "stride refusal advanced uncommitted frame state");
        SetMetalWorkspaceBudget(*frontend, peak);
        CompareStrideSequence(metal, cpu, *frontend, {geometry, "AB", deferred ? 3 : 2});
        const auto retry = ReadMetalTiming(*frontend);
        Check(retry.buffer_allocations == warm.buffer_allocations + 42 &&
                  retry.workspace_generation == warm.workspace_generation + 1 &&
                  retry.peak_buffer_bytes == padded_bytes &&
                  retry.replacement_overlap_bytes == resident + padded_bytes &&
                  retry.peak_replacement_overlap_bytes == resident + padded_bytes &&
                  retry.replacement_device_allocated_bytes >= peak,
              "stride retry did not replace one slot at the exact cap");
    }
    std::printf("STRIDE budget: initial and deferred refusal at %zu B; exact-cap retries at %zu B\n",
                peak - 1, peak);
}

void BorrowedStrideGuard() {
    auto frontend = MetalFrontend(G1080);
    const auto input = MakeFrame(kW1080, kH1080, 0);
    frontend->SubmitTransform(input.data(), input.size(), kW1080, kH1080, kStride1080);
    const auto first = frontend->CompleteTransform();
    const auto& band = first.levels[0][0].bands[1];
    const auto* samples = band.samples();
    if (!samples || !band.sample_count() || !band.pixels.empty())
        throw std::runtime_error("expected a live borrowed band");
    const std::vector<int16_t> before(samples, samples + band.sample_count());
    frontend->SubmitTransform(input.data(), input.size(), kW1080, kH1080, kStride1080);
    const auto timing = ReadMetalTiming(*frontend);
    stride_test::Source padded(G1080, "B");
    const uint8_t* data;
    std::size_t bytes, stride;
    if (!stride_test::Source::Pull(&padded, data, bytes, stride)) throw std::logic_error("missing padded input");
    const bool refused = ThrowsInvalid([&] { frontend->BeginInputStage(data, bytes, kW1080, kH1080, stride); });
    Check(refused, "incompatible stage replaced a workspace while its bands were borrowed");
    CheckNoAllocation(timing, ReadMetalTiming(*frontend));
    if (refused) Check(std::equal(before.begin(), before.end(), samples), "refused stage damaged a borrowed band");
    frontend->FinishInputStage();
    frontend->AbandonTransform();
}

void ConstantStride4kOverlap() {
    const FilmScan3Geometry geometry{kW4K, kH4K};
    using Quality = hypercine::EncodingQuality;
    auto frontend = MetalFrontend(geometry);
    for (auto quality : {Quality::Low, Quality::Medium, Quality::High,
                         Quality::FilmScan1, Quality::FilmScan2, Quality::FilmScan3}) {
        FilmScan3Encoder metal, cpu;
        FrontendAccess::Use(metal, frontend);
        FrontendAccess::Use(cpu, CpuFrontend(geometry, WaveletIsa::Scalar, Cg709Isa::Scalar));
        metal.SetSessionQuality(quality);
        cpu.SetSessionQuality(quality);
        CompareStrideSequence(metal, cpu, *frontend, {geometry, "AAAA"});
    }
    const auto timing = ReadMetalTiming(*frontend);
    Check(timing.overlapped_upload_copies == 12 && timing.command_buffers == 24 &&
              timing.buffer_allocations == 84 && timing.workspace_generation == 2,
          "4K constant stride did not keep both slots warm and overlap 12 uploads");
    std::puts("STRIDE 4K: 24 exact constant-stride packets, 12 overlapped uploads, two warm slots");
}

template <class F> void Run(const char* name, F fn) {
    try {
        fn();
    } catch (const std::exception& e) {
        ++failures;
        std::printf("FAIL %s: %s\n", name, e.what());
    }
}
}  // namespace

int main(int argc, char** argv) {
    if (argc != 1) {
        if (argc != 2 || (std::strcmp(argv[1], "--peak") != 0 &&
                          std::strcmp(argv[1], "--require-overlap") != 0)) return 2;
        Run("workspace-peak", [&] { WorkspacePeak<Frontend>(
            std::strcmp(argv[1], "--require-overlap") == 0); });
        std::printf("FILMSCAN3-METAL-WORKSPACE-PEAK %s checks=%d failures=%d\n",
                    failures == 0 ? "PASS" : "FAIL", checks, failures);
        return failures == 0 ? 0 : 1;
    }
    struct rusage usage{};
    getrusage(RUSAGE_SELF, &usage);
    std::printf("Process peak RSS at start: %ld bytes\n", usage.ru_maxrss);
    Run("real-facts", RealFacts);
    Run("cold-geometry", ColdGeometry);
    Run("warm-1080p", WarmPath1080p);
    Run("overlap-switch", OverlapSwitch);
    Run("budget-refusal", BudgetRefusal);
    Run("maxBufferLength-refusal", MaxBufferRefusal);
    Run("shared-memory-refusal", SharedMemoryRefusal);
    Run("recommended-working-set-refusal", [] { DeviceLimitRefusal(false); });
    Run("physical-memory-fallback-refusal", [] { DeviceLimitRefusal(true); });
    Run("large-geometry-refusal", LargeGeometryRefusal);
    Run("selection-binding", SelectionBinding);
    Run("refusal-preserves-state", RefusalPreservesState);
    Run("allocation-failure-mid-prepare", AllocationFailureMidPrepare);
    Run("encode-state", EncodeState);
    Run("mixed-stride-sequences", MixedStrideSequences);
    Run("mixed-stride-budget-retry", [] { MixedStrideBudgetRetry(G1080, kResident1080); });
    Run("mixed-stride-budget-retry-4k", [] { MixedStrideBudgetRetry({kW4K, kH4K}, kResident4K); });
    Run("borrowed-stride-guard", BorrowedStrideGuard);
    Run("constant-stride-4k-overlap", ConstantStride4kOverlap);
    getrusage(RUSAGE_SELF, &usage);
    std::printf("Process peak RSS at end: %ld bytes\n", usage.ru_maxrss);
    std::printf("FILMSCAN3-METAL-WORKSPACE %s checks=%d failures=%d\n",
                failures == 0 ? "PASS" : "FAIL", checks, failures);
    return failures == 0 ? 0 : 1;
}
