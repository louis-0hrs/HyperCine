// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// S5 full-extent plane path for the synthetic scheduler (issue #195).
//
// The T4 and S1 gates publish 16x4 planes and 8-byte payloads. This gate
// publishes the largest planes the research-unit contract admits -- a 480x270
// wavelet5 band and a 960x540 wavelet4 lowpass, both with padded 32-byte
// aligned pitches -- and reads them through the typed producer relation. That
// is the full extent of the research unit, not a 1080p/4K frame plane and not
// a decoder integration. No SDK, GPU, corpus or upstream link.
//
// Every rule is required. A BROKEN line exits non-zero. There is no partial pass.
//   S5-full-plane-band-selection  typed reads select the declared band at full
//                                 extents regardless of its input position
//   S5-full-plane-cancel          a typed wait refuses a previously readable
//                                 band immediately after cancellation
//   S5-full-plane-plane-view      input_plane returns the named full plane and
//                                 refuses another band's or generation's
//   S5-full-plane-limit-refusal   publications above the supported extents or
//                                 a short span are refused before any copy
//   S5-full-plane-budget-refusal  a full lowpass that exceeds the generation
//                                 budget is refused; the four full bands stay
#include "decode_task_graph.h"
#include "decode_s3_plane.h"

#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#if defined(_WIN32)
#include <malloc.h>
#endif
#include <cstring>
#include <memory>
#include <new>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace {

using namespace hypercine::detail;

const Generation kGeneration{195, 8, 1};

// Full supported research-unit extents (decode_s3_plane.h): a wavelet5 band is
// at most 480 x 270 and a level-4 lowpass at most 960 x 540. Pitches are padded
// to 32-byte rows and stay under the 2 MiB per-plane cap.
constexpr std::uint32_t kBandWidth = 480;
constexpr std::uint32_t kBandHeight = 270;
constexpr std::size_t kBandPitch = 1024;
constexpr std::size_t kBandBytes = kBandPitch * kBandHeight;

constexpr std::uint32_t kLowpassWidth = 960;
constexpr std::uint32_t kLowpassHeight = 540;
constexpr std::size_t kLowpassPitch = 1952;
constexpr std::size_t kLowpassBytes = kLowpassPitch * kLowpassHeight;

constexpr std::size_t kOwnedBytes = 4 * kBandBytes + kLowpassBytes;

int failures = 0;
int holds = 0;

void required(const char* rule, bool ok, const std::string& detail) {
    if (ok) {
        ++holds;
        std::printf("RULE %s HOLDS %s\n", rule, detail.c_str());
        return;
    }
    ++failures;
    std::printf("RULE %s BROKEN %s\n", rule, detail.c_str());
}

// Deterministic signed 16-bit sample over the whole pitched span, padding rows
// included, so a short or shifted copy fails on the sampled byte.
std::int16_t sample_at(std::uint32_t band, std::uint32_t level, std::size_t index) {
    const std::uint32_t mixed = (static_cast<std::uint32_t>(index) * 37u +
                                 band * 1009u + level * 17u) & 0xFFFFu;
    return static_cast<std::int16_t>(static_cast<int>(mixed) - 32768);
}

void* AllocateAligned(std::size_t bytes, std::size_t alignment) {
#if defined(_WIN32)
    return _aligned_malloc(bytes, alignment);
#else
    void* memory = nullptr;
    return posix_memalign(&memory, alignment, bytes) == 0 ? memory : nullptr;
#endif
}

void FreeAligned(void* memory) {
#if defined(_WIN32)
    _aligned_free(memory);
#else
    std::free(memory);
#endif
}

// Caller-owned plane, like an encoder output. The graph must copy its bytes
// into graph-owned storage, so a view never aliases this buffer.
struct HeapPlane {
    std::int16_t* data = nullptr;
    std::size_t bytes = 0;
    HeapPlane(std::uint32_t band, std::uint32_t level, std::uint32_t height,
              std::size_t pitch)
        : bytes(pitch * height) {
        void* memory = AllocateAligned(bytes, 32);
        if (!memory) throw std::bad_alloc();
        data = static_cast<std::int16_t*>(memory);
        const std::size_t samples = bytes / sizeof(std::int16_t);
        for (std::size_t i = 0; i < samples; ++i)
            data[i] = sample_at(band, level, i);
    }
    HeapPlane(const HeapPlane&) = delete;
    HeapPlane& operator=(const HeapPlane&) = delete;
    ~HeapPlane() { FreeAligned(data); }
};

TaskKey band_key(std::uint32_t band) { return TaskKey{0, 0, 5, 0, band}; }
TaskKey lowpass_key() { return TaskKey{0, 0, 4, 0, 0}; }

PlaneIdentity identity(const Generation& generation, std::uint32_t wavelet,
                       std::uint32_t band, std::uint32_t width,
                       std::uint32_t height, std::size_t pitch) {
    PlaneIdentity id;
    id.generation = generation;
    id.channel = 0;
    id.wavelet = wavelet;
    id.band = band;
    id.transform = 0;
    id.frame = 0;
    id.width = width;
    id.height = height;
    id.pitch = pitch;
    return id;
}

bool matches_full_buffer(const BufferVersion& view, std::uint32_t wavelet,
                         std::uint32_t band, std::uint32_t height, std::size_t pitch,
                         const void* caller_data) {
    const std::size_t bytes = pitch * height;
    if (!view.valid() || !(view.generation == kGeneration) || view.data == nullptr ||
        view.bytes != bytes || view.data == caller_data)
        return false;
    if (reinterpret_cast<std::uintptr_t>(view.data) % kS3PlaneAlign != 0) return false;
    const auto* samples = static_cast<const std::int16_t*>(view.data);
    const std::size_t count = bytes / sizeof(std::int16_t);
    for (std::size_t i = 0; i < count; ++i)
        if (samples[i] != sample_at(band, wavelet, i)) return false;
    return true;
}

bool matches_full_plane(const PlaneView& view, std::uint32_t wavelet, std::uint32_t band,
                        std::uint32_t width, std::uint32_t height, std::size_t pitch,
                        const void* caller_data) {
    const std::size_t bytes = pitch * height;
    if (!view.valid() || !(view.generation == kGeneration) || view.channel != 0 ||
        view.wavelet != wavelet || view.band != band || view.width != width ||
        view.height != height || view.pitch != pitch || view.bytes != bytes ||
        view.sample != PlaneSample::Signed16LittleEndian || view.data == nullptr ||
        view.data == caller_data)
        return false;
    if (reinterpret_cast<std::uintptr_t>(view.data) % kS3PlaneAlign != 0) return false;
    const auto* samples = static_cast<const std::int16_t*>(view.data);
    const std::size_t count = bytes / sizeof(std::int16_t);
    for (std::size_t i = 0; i < count; ++i)
        if (samples[i] != sample_at(band, wavelet, i)) return false;
    return true;
}

bool empty_view(const BufferVersion& view) {
    return !view.valid() && view.data == nullptr && view.bytes == 0 && view.version == 0;
}

bool empty_plane(const PlaneView& view) {
    return !view.valid() && view.data == nullptr && view.bytes == 0 && view.width == 0 &&
           view.height == 0 && view.pitch == 0;
}

GraphLimits consumer_limits() {
    GraphLimits limits;
    limits.require_published_output = false;
    return limits;
}

std::vector<std::unique_ptr<HeapPlane>> band_planes() {
    std::vector<std::unique_ptr<HeapPlane>> planes;
    for (std::uint32_t band = 0; band < 4; ++band)
        planes.push_back(std::make_unique<HeapPlane>(band, 5, kBandHeight, kBandPitch));
    return planes;
}

// ---------------------------------------------------------------------------
// S5-full-plane-band-selection. The lowpass declares its four band inputs in
// the non-arithmetic order {band 3, band 1, band 0, band 2}, and every band
// carries its full pitched span. The untyped read of ordinal 0 is band 3; every
// typed read names the band it means at every declared ordinal; an undeclared
// full-extent band key stays fail-closed without entering a publication wait.
// ---------------------------------------------------------------------------
void rule_full_plane_band_selection(std::size_t workers, bool delay_observer) {
    const auto planes = band_planes();
    const std::uint32_t declared[4] = {3, 1, 0, 2};
    std::atomic<int> typed_hits{0};
    std::atomic<int> typed_wrong{0};
    std::atomic<int> ordinal0_band3{0};
    std::atomic<int> ordinal0_band0{0};
    std::atomic<int> ordinal1_band1{0};
    std::atomic<int> published_hits{0};
    std::atomic<int> wrong_published{0};
    std::atomic<int> empties{0};
    std::atomic<int> timeouts{0};
    std::size_t wait_attempts = 0; // Single consumer writes; run() joins before read.
    long long observed_ms = -1;

    std::vector<TaskSpec> tasks;
    const std::uint32_t producer_order[4] = {2, 0, 3, 1};
    for (std::uint32_t band : producer_order) {
        tasks.push_back(TaskSpec{
            band_key(band), {},
            [&, band](const TaskContext& context) {
                const HeapPlane& plane = *planes[band];
                if (!context.publish_plane(plane.data, plane.bytes, kBandWidth, kBandHeight,
                                           kBandPitch))
                    throw std::runtime_error("full band plane publish failed");
            }});
    }
    std::vector<TaskKey> inputs;
    for (std::uint32_t band : declared) inputs.push_back(band_key(band));
    tasks.push_back(TaskSpec{
        TaskKey{0, 0, 4, 0, 0}, inputs,
        [&](const TaskContext& context) {
            for (std::uint32_t band = 0; band < 4; ++band) {
                const void* caller = planes[band]->data;
                for (std::size_t ordinal = 0; ordinal < 4; ++ordinal) {
                    const BufferVersion view = context.input(ordinal, band_key(band));
                    if (matches_full_buffer(view, 5, band, kBandHeight, kBandPitch, caller))
                        ++typed_hits;
                    else
                        ++typed_wrong;
                }
                if (context.input_published(2, band_key(band))) ++published_hits;
                else ++wrong_published;
            }
            if (matches_full_buffer(context.input(0), 5, 3, kBandHeight, kBandPitch,
                                    planes[3]->data))
                ++ordinal0_band3;
            if (matches_full_buffer(context.input(0), 5, 0, kBandHeight, kBandPitch,
                                    planes[0]->data))
                ++ordinal0_band0;
            if (matches_full_buffer(context.input(1), 5, 1, kBandHeight, kBandPitch,
                                    planes[1]->data))
                ++ordinal1_band1;
            if (context.input_published(0, band_key(4))) ++wrong_published;
            if (empty_view(context.input(0, band_key(4)))) ++empties;
            if (empty_view(context.input(3, band_key(7)))) ++empties;
            const auto attempts_before = input_wait_attempts_for_test();
            const auto began = std::chrono::steady_clock::now();
            try {
                context.wait_for_input(0, band_key(4), std::chrono::milliseconds(2000));
            } catch (const PublicationTimeout&) {
                ++timeouts;
                // Delay observation beyond the former cutoff after refusal.
                if (delay_observer) std::this_thread::sleep_for(std::chrono::milliseconds(300));
            }
            wait_attempts = input_wait_attempts_for_test() - attempts_before;
            observed_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                              std::chrono::steady_clock::now() - began).count();
        }});
    const auto node_count = tasks.size();
    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic, std::move(tasks),
                          consumer_limits());
    const bool ran = graph.run(workers);
    std::size_t completed = 0;
    for (std::size_t i = 0; i < node_count; ++i)
        if (graph.state(i) == TaskState::Completed) ++completed;
    char detail[512];
    std::snprintf(detail, sizeof(detail),
                  "run=%d error=%d typed_hits=%d (expected 16) typed_wrong=%d "
                  "ordinal0_band3=%d ordinal0_band0=%d ordinal1_band1=%d "
                  "published_hits=%d (expected 4) wrong_published=%d empties=%d "
                  "(expected 2) timeouts=%d wait_attempts=%zu (expected 0) "
                  "completed=%zu/%zu observer_delayed=%d observed_ms=%lld (diagnostic)",
                  static_cast<int>(ran), static_cast<int>(graph.error()),
                  typed_hits.load(), typed_wrong.load(), ordinal0_band3.load(),
                  ordinal0_band0.load(), ordinal1_band1.load(), published_hits.load(),
                  wrong_published.load(), empties.load(), timeouts.load(),
                  wait_attempts, completed, node_count, static_cast<int>(delay_observer),
                  observed_ms);
    required("S5-full-plane-band-selection",
             ran && graph.error() == GraphError::None && typed_hits.load() == 16 &&
                 typed_wrong.load() == 0 && ordinal0_band3.load() == 1 &&
                 ordinal0_band0.load() == 0 && ordinal1_band1.load() == 1 &&
                 published_hits.load() == 4 && wrong_published.load() == 0 &&
                 empties.load() == 2 && timeouts.load() == 1 && wait_attempts == 0 &&
                 completed == node_count && graph.quiescent(),
             detail);
}

// ---------------------------------------------------------------------------
// Cancel in the consumer so that the same declared, published key is checked
// on both sides of the stop without a race. A deadline also throws
// PublicationTimeout, so check the worker's wait counter as well.
// ---------------------------------------------------------------------------
void rule_full_plane_cancel(std::size_t workers) {
    const HeapPlane band(0, 5, kBandHeight, kBandPitch);
    const auto key = band_key(0);
    const auto id = identity(kGeneration, 5, 0, kBandWidth, kBandHeight, kBandPitch);
    // Only the consumer writes these observations. run() joins it before inspection.
    bool readable = false;
    bool canceled = false;
    bool refused = false;
    bool closed = false;
    std::size_t attempts = 0;
    // Bind after construction, before run() starts any worker.
    DecodeTaskGraph* running = nullptr;
    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic, {
        {key, {}, [&](const TaskContext& context) {
             if (!context.publish_plane(band.data, band.bytes, kBandWidth, kBandHeight, kBandPitch))
                 throw std::runtime_error("band publication failed");
         }},
        {lowpass_key(), {key}, [&](const TaskContext& context) {
             const auto timeout = std::chrono::milliseconds(1000);
             context.wait_for_input(0, key, timeout);
             readable = context.input_published(0, key) &&
                        matches_full_buffer(context.input(0, key), 5, 0, kBandHeight,
                                            kBandPitch, band.data) &&
                        matches_full_plane(context.input_plane(0, id), 5, 0, kBandWidth,
                                           kBandHeight, kBandPitch, band.data);
             canceled = running->cancel(kGeneration);
             const auto before = input_wait_attempts_for_test();
             try {
                 context.wait_for_input(0, key, timeout);
             } catch (const PublicationTimeout&) {
                 refused = true;
             }
             attempts = input_wait_attempts_for_test() - before;
             closed = !context.input_published(0, key) && empty_view(context.input(0, key)) &&
                      empty_plane(context.input_plane(0, id));
         }}});
    running = &graph;
    const bool ran = graph.run(workers);
    char detail[256];
    std::snprintf(detail, sizeof(detail),
                  "run=%d error=%d readable=%d canceled=%d refused=%d wait_attempts=%zu closed=%d",
                  ran, static_cast<int>(graph.error()), readable, canceled, refused, attempts, closed);
    required("S5-full-plane-cancel",
             readable && canceled && refused && attempts == 0 && closed && !ran &&
                 graph.error() == GraphError::Canceled && graph.state(0) == TaskState::Completed &&
                 graph.state(1) == TaskState::Canceled && graph.quiescent(),
             detail);
}

// ---------------------------------------------------------------------------
// S5-full-plane-plane-view. input_plane() at full extents returns the named
// producer's plane: exact geometry, pitch, byte span, generation, 32-byte
// alignment and graph-owned bytes. Another band's identity, another geometry,
// another generation and an untyped cross-band view stay empty. A 960x540
// wavelet4 lowpass is published at full extent and read by a collector.
// ---------------------------------------------------------------------------
void rule_full_plane_plane_view(std::size_t workers) {
    const auto planes = band_planes();
    const HeapPlane lowpass(0, 4, kLowpassHeight, kLowpassPitch);
    const Generation foreign{kGeneration.session, kGeneration.slot + 1, kGeneration.value};
    const std::uint32_t declared[4] = {3, 0, 1, 2};
    std::atomic<int> band_views{0};
    std::atomic<int> band_view_wrong{0};
    std::atomic<int> typed_band_reads{0};
    std::atomic<int> wrong_geometry{0};
    std::atomic<int> stale_generations{0};
    std::atomic<int> crossed_views{0};
    std::atomic<int> lowpass_published{0};
    std::atomic<int> lowpass_views{0};
    std::atomic<int> lowpass_buffers{0};
    std::atomic<int> collector_wrong{0};

    std::vector<TaskSpec> tasks;
    for (std::uint32_t band = 0; band < 4; ++band) {
        tasks.push_back(TaskSpec{
            band_key(band), {},
            [&, band](const TaskContext& context) {
                const HeapPlane& plane = *planes[band];
                if (!context.publish_plane(plane.data, plane.bytes, kBandWidth, kBandHeight,
                                           kBandPitch))
                    throw std::runtime_error("full band plane publish failed");
            }});
    }
    std::vector<TaskKey> band_inputs;
    for (std::uint32_t band : declared) band_inputs.push_back(band_key(band));
    tasks.push_back(TaskSpec{
        lowpass_key(), band_inputs,
        [&](const TaskContext& context) {
            for (std::uint32_t band = 0; band < 4; ++band) {
                const void* caller = planes[band]->data;
                if (matches_full_buffer(context.input(0, band_key(band)), 5, band,
                                        kBandHeight, kBandPitch, caller))
                    ++typed_band_reads;
            }
            for (std::size_t ordinal = 0; ordinal < 4; ++ordinal) {
                const std::uint32_t band = declared[ordinal];
                const PlaneView view = context.input_plane(
                    ordinal, identity(kGeneration, 5, band, kBandWidth, kBandHeight,
                                      kBandPitch));
                if (matches_full_plane(view, 5, band, kBandWidth, kBandHeight, kBandPitch,
                                       planes[band]->data))
                    ++band_views;
                else
                    ++band_view_wrong;
                if (!empty_plane(context.input_plane(
                        ordinal, identity(kGeneration, 5, band, kBandWidth - 8,
                                          kBandHeight, kBandPitch))))
                    ++wrong_geometry;
                if (!empty_plane(context.input_plane(
                        ordinal, identity(kGeneration, 5, band, kBandWidth, kBandHeight - 4,
                                          kBandPitch))))
                    ++wrong_geometry;
                if (empty_plane(context.input_plane(
                        ordinal, identity(foreign, 5, band, kBandWidth, kBandHeight,
                                          kBandPitch))))
                    ++stale_generations;
                const std::uint32_t other = declared[(ordinal + 1) % 4];
                if (empty_plane(context.input_plane(
                        ordinal, identity(kGeneration, 5, other, kBandWidth, kBandHeight,
                                          kBandPitch))))
                    ++crossed_views;
            }
            if (context.publish_plane(lowpass.data, lowpass.bytes, kLowpassWidth,
                                      kLowpassHeight, kLowpassPitch))
                ++lowpass_published;
        }});
    tasks.push_back(TaskSpec{
        TaskKey{0, 0, 6, 0, 0}, {lowpass_key()},
        [&](const TaskContext& context) {
            const PlaneView view = context.input_plane(
                0, identity(kGeneration, 4, 0, kLowpassWidth, kLowpassHeight,
                            kLowpassPitch));
            if (matches_full_plane(view, 4, 0, kLowpassWidth, kLowpassHeight, kLowpassPitch,
                                   lowpass.data))
                ++lowpass_views;
            if (matches_full_buffer(context.input(0, lowpass_key()), 4, 0, kLowpassHeight,
                                    kLowpassPitch, lowpass.data))
                ++lowpass_buffers;
            if (!empty_plane(context.input_plane(
                    0, identity(kGeneration, 4, 0, kBandWidth, kBandHeight, kBandPitch))))
                ++collector_wrong;
            if (!empty_plane(context.input_plane(
                    0, identity(kGeneration, 5, 0, kBandWidth, kBandHeight, kBandPitch))))
                ++collector_wrong;
            if (!empty_view(context.input(0, band_key(0)))) ++collector_wrong;
        }});
    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic, std::move(tasks),
                          consumer_limits());
    const bool ran = graph.run(workers);
    char detail[448];
    std::snprintf(detail, sizeof(detail),
                  "run=%d error=%d band_views=%d (expected 4) band_view_wrong=%d "
                  "typed_band_reads=%d wrong_geometry=%d stale=%d crossed=%d "
                  "lowpass_published=%d lowpass_views=%d lowpass_buffers=%d "
                  "collector_wrong=%d owned=%zu (expected %zu)",
                  static_cast<int>(ran), static_cast<int>(graph.error()), band_views.load(),
                  band_view_wrong.load(), typed_band_reads.load(), wrong_geometry.load(),
                  stale_generations.load(), crossed_views.load(), lowpass_published.load(),
                  lowpass_views.load(), lowpass_buffers.load(), collector_wrong.load(),
                  graph.owned_publication_bytes(), kOwnedBytes);
    required("S5-full-plane-plane-view",
             ran && graph.error() == GraphError::None && band_views.load() == 4 &&
                 band_view_wrong.load() == 0 && typed_band_reads.load() == 4 &&
                 wrong_geometry.load() == 0 && stale_generations.load() == 4 &&
                 crossed_views.load() == 4 && lowpass_published.load() == 1 &&
                 lowpass_views.load() == 1 && lowpass_buffers.load() == 1 &&
                 collector_wrong.load() == 0 &&
                 graph.owned_publication_bytes() == kOwnedBytes && graph.quiescent(),
             detail);
}

// ---------------------------------------------------------------------------
// S5-full-plane-limit-refusal. A 1920x1080 plane is refused as a band or as a
// lowpass: this is the research-unit extent cap, not a hidden 1080p/4K path.
// Wrong height, unaligned pitch, short span and an oversized padded span are
// refused before any copy; only the valid full band is admitted and charged.
// ---------------------------------------------------------------------------
void rule_full_plane_limit_refusal(std::size_t workers) {
    const auto planes = band_planes();
    // A 1080p scratch span: if the extent guard is removed this is still a
    // readable buffer, so the mutant fails on its counters instead of reading
    // past a short allocation.
    const HeapPlane oversized(0, 5, 1080, 3840);
    const std::int16_t* aligned = oversized.data;
    std::atomic<int> band_refusals{0};
    std::atomic<int> band_admitted{0};
    std::atomic<int> lowpass_refusals{0};
    std::atomic<int> untyped_band1_empty{0};
    std::atomic<int> probes{0};
    std::atomic<int> band1_published{0};
    std::atomic<int> band0_published{0};
    std::atomic<int> band0_view{0};
    std::atomic<int> band1_view{0};
    std::atomic<int> lowpass_view{0};

    std::vector<TaskSpec> tasks;
    tasks.push_back(TaskSpec{
        band_key(1), {},
        [&](const TaskContext& context) {
            // 1080p band: wider than 480.
            if (!context.publish_plane(aligned, 3840u * 1080u, 1920, 1080, 3840))
                ++band_refusals;
            // Height above 270.
            if (!context.publish_plane(aligned, kBandPitch * 274u, kBandWidth, 274,
                                       kBandPitch))
                ++band_refusals;
            // Pitch not a multiple of 32.
            if (!context.publish_plane(aligned, 976u * kBandHeight, kBandWidth, kBandHeight,
                                       976))
                ++band_refusals;
            // Two bytes short of the pitched span.
            if (!context.publish_plane(aligned, kBandBytes - 2, kBandWidth, kBandHeight,
                                       kBandPitch))
                ++band_refusals;
            // Padded span above the 2 MiB per-plane cap (7808 * 270 > 2 MiB).
            if (!context.publish_plane(aligned, 7808u * kBandHeight, kBandWidth, kBandHeight,
                                       7808))
                ++band_refusals;
        }});
    tasks.push_back(TaskSpec{
        band_key(0), {},
        [&](const TaskContext& context) {
            if (!context.publish_plane(aligned, 3840u * 1080u, 1920, 1080, 3840))
                ++band_refusals;
            if (context.publish_plane(planes[0]->data, planes[0]->bytes, kBandWidth,
                                      kBandHeight, kBandPitch))
                ++band_admitted;
        }});
    tasks.push_back(TaskSpec{
        lowpass_key(), {band_key(0), band_key(1)},
        [&](const TaskContext& context) {
            // 1080p lowpass: wider than 960.
            if (!context.publish_plane(aligned, 3840u * 1080u, 1920, 1080, 3840))
                ++lowpass_refusals;
            // Height above 540.
            if (!context.publish_plane(aligned, kLowpassPitch * 544u, kLowpassWidth, 544,
                                       kLowpassPitch))
                ++lowpass_refusals;
        }});
    tasks.push_back(TaskSpec{
        TaskKey{0, 0, 6, 0, 0}, {band_key(0), band_key(1)},
        [&](const TaskContext& context) {
            if (empty_view(context.input(0, band_key(1)))) ++untyped_band1_empty;
            if (context.input_published(0, band_key(1))) ++band1_published;
            if (context.input_published(1, band_key(0))) ++band0_published;
            const PlaneIdentity band1 = identity(kGeneration, 5, 1, kBandWidth, kBandHeight,
                                                 kBandPitch);
            const PlaneIdentity band0 = identity(kGeneration, 5, 0, kBandWidth, kBandHeight,
                                                 kBandPitch);
            if (!empty_plane(context.input_plane(0, band1))) ++band1_view;
            if (matches_full_plane(context.input_plane(0, band0), 5, 0, kBandWidth,
                                   kBandHeight, kBandPitch, nullptr))
                ++band0_view;
        }});
    tasks.push_back(TaskSpec{
        TaskKey{0, 0, 6, 0, 1}, {lowpass_key()},
        [&](const TaskContext& context) {
            if (!empty_plane(context.input_plane(
                    0, identity(kGeneration, 4, 0, kLowpassWidth, kLowpassHeight,
                                kLowpassPitch))))
                ++lowpass_view;
            if (!empty_view(context.input(0, lowpass_key()))) ++probes;
        }});
    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic, std::move(tasks),
                          consumer_limits());
    const bool ran = graph.run(workers);
    char detail[448];
    std::snprintf(detail, sizeof(detail),
                  "run=%d error=%d band_refusals=%d (expected 6) band_admitted=%d "
                  "lowpass_refusals=%d (expected 2) band1_empty=%d band1_published=%d "
                  "band0_published=%d band0_view=%d band1_view=%d lowpass_view=%d "
                  "probes=%d owned=%zu (expected %zu)",
                  static_cast<int>(ran), static_cast<int>(graph.error()),
                  band_refusals.load(), band_admitted.load(), lowpass_refusals.load(),
                  untyped_band1_empty.load(), band1_published.load(),
                  band0_published.load(), band0_view.load(), band1_view.load(),
                  lowpass_view.load(), probes.load(), graph.owned_publication_bytes(),
                  kBandBytes);
    required("S5-full-plane-limit-refusal",
             ran && graph.error() == GraphError::None && band_refusals.load() == 6 &&
                 band_admitted.load() == 1 && lowpass_refusals.load() == 2 &&
                 untyped_band1_empty.load() == 1 && band1_published.load() == 0 &&
                 band0_published.load() == 1 && band0_view.load() == 1 &&
                 band1_view.load() == 0 && lowpass_view.load() == 0 && probes.load() == 0 &&
                 graph.owned_publication_bytes() == kBandBytes && graph.quiescent(),
             detail);
}

// ---------------------------------------------------------------------------
// S5-full-plane-budget-refusal. A generation ceiling one byte below the four
// full bands plus the full lowpass refuses only the lowpass: the four bands are
// published and byte-exact, the lowpass is not charged, and the collector sees
// no lowpass publication. The full-extent path is therefore budget-bounded, not
// an unbounded frame cache.
// ---------------------------------------------------------------------------
void rule_full_plane_budget_refusal(std::size_t workers) {
    const auto planes = band_planes();
    const HeapPlane lowpass(0, 4, kLowpassHeight, kLowpassPitch);
    std::atomic<int> band_published{0};
    std::atomic<int> lowpass_refused{0};
    std::atomic<int> band_reads{0};
    std::atomic<int> collector_wrong{0};

    std::vector<TaskSpec> tasks;
    for (std::uint32_t band : {3, 2, 1, 0}) {
        tasks.push_back(TaskSpec{
            band_key(band), {},
            [&, band](const TaskContext& context) {
                const HeapPlane& plane = *planes[band];
                if (context.publish_plane(plane.data, plane.bytes, kBandWidth, kBandHeight,
                                          kBandPitch))
                    ++band_published;
            }});
    }
    tasks.push_back(TaskSpec{
        lowpass_key(), {band_key(3), band_key(2), band_key(1), band_key(0)},
        [&](const TaskContext& context) {
            if (!context.publish_plane(lowpass.data, lowpass.bytes, kLowpassWidth,
                                       kLowpassHeight, kLowpassPitch))
                ++lowpass_refused;
        }});
    tasks.push_back(TaskSpec{
        TaskKey{0, 0, 6, 0, 0}, {lowpass_key(), band_key(0)},
        [&](const TaskContext& context) {
            if (!empty_view(context.input(1, lowpass_key()))) ++collector_wrong;
            if (context.input_published(1, lowpass_key())) ++collector_wrong;
            if (!empty_plane(context.input_plane(
                    1, identity(kGeneration, 4, 0, kLowpassWidth, kLowpassHeight,
                                kLowpassPitch))))
                ++collector_wrong;
            if (!matches_full_buffer(context.input(1, band_key(0)), 5, 0, kBandHeight,
                                     kBandPitch, planes[0]->data))
                ++collector_wrong;
            if (matches_full_plane(context.input_plane(
                    1, identity(kGeneration, 5, 0, kBandWidth, kBandHeight, kBandPitch)),
                                   5, 0, kBandWidth, kBandHeight, kBandPitch,
                                   planes[0]->data))
                ++band_reads;
        }});
    GraphLimits limits = consumer_limits();
    limits.generation_budget_bytes = kOwnedBytes - 1;
    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic, std::move(tasks), limits);
    const bool ran = graph.run(workers);
    char detail[448];
    std::snprintf(detail, sizeof(detail),
                  "run=%d error=%d band_published=%d (expected 4) lowpass_refused=%d "
                  "band_reads=%d collector_wrong=%d owned=%zu (expected %zu)",
                  static_cast<int>(ran), static_cast<int>(graph.error()),
                  band_published.load(), lowpass_refused.load(), band_reads.load(),
                  collector_wrong.load(), graph.owned_publication_bytes(),
                  4 * kBandBytes);
    required("S5-full-plane-budget-refusal",
             ran && graph.error() == GraphError::None && band_published.load() == 4 &&
                 lowpass_refused.load() == 1 && band_reads.load() == 1 &&
                 collector_wrong.load() == 0 &&
                 graph.owned_publication_bytes() == 4 * kBandBytes && graph.quiescent(),
             detail);
}

} // namespace

int main(int argc, char** argv) {
    std::size_t workers = 1;
    if (argc > 1) workers = static_cast<std::size_t>(std::strtoul(argv[1], nullptr, 10));
    const bool delay_observer = argc == 3 && std::strcmp(argv[2], "--delay-observer") == 0;
    if (workers == 0 || workers > 16 || (argc > 2 && !delay_observer)) {
        std::printf("usage: %s [workers 1..16 [--delay-observer]]\n", argv[0]);
        return 2;
    }
    std::printf("INFO workers=%zu full supported research-unit extents only: "
                "480x270 bands and 960x540 lowpass; not 1080p/4K and not a decoder\n",
                workers);
    rule_full_plane_band_selection(workers, delay_observer);
    rule_full_plane_cancel(workers);
    rule_full_plane_plane_view(workers);
    rule_full_plane_limit_refusal(workers);
    rule_full_plane_budget_refusal(workers);
    std::printf("SUMMARY %d rule(s) hold, %d broken\n", holds, failures);
    if (failures) {
        std::printf("SCHEDULER-FULL-PLANE-195 FAIL\n");
        return 1;
    }
    std::printf("SCHEDULER-FULL-PLANE-195 PASS\n");
    return 0;
}
