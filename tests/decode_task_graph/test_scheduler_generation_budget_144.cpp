// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Synthetic generation budget for the two-stage spatial -> temporal chain
// (issue #144 slice 4). Not a decoder, not a pixel oracle and not a corpus
// replay. The decision, written down and exercised here:
//   * the one-stage 26 MiB ceiling is replaced by a two-stage 54 MiB ceiling:
//     3 channels * (4 wavelet5 + 4 wavelet4) bands * 2 MiB
//     + 3 channels * 1 wavelet2 lowpass * 2 MiB;
//   * a real admitted chain (MakeSpatialLowpassTask feeding
//     MakeTemporalLowpassTask) over all three channels, with padded 2 MiB
//     inputs, retains 31,363,203 bytes and completes at 1/2/4/16 workers;
//   * a full generation refuses the next 2 MiB plane before the copy: no
//     version, no ready transition, no waiter wake and no charge, at the
//     default ceiling and with a larger value clamped down to it;
//   * a tighter GraphLimits value is honored and zero admits no publication.

#include "decode_s3_attachment.h"
#include "decode_s3_plane.h"
#include "decode_spatial_scalar.h"
#include "decode_task_graph.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#if defined(_WIN32)
#include <malloc.h>
#endif
#include <cstring>
#include <new>
#include <stdexcept>
#include <string>
#include <vector>

namespace hypercine::detail {
struct DecodeTaskGraphTestAccess {
    static bool published_output(const DecodeTaskGraph& graph, std::size_t index) {
        return graph.published_output(index);
    }
};
}  // namespace hypercine::detail

namespace {

using namespace hypercine::detail;

const Generation kGen{144, 4, 1};
constexpr std::size_t kMiB = 1024u * 1024u;
constexpr std::size_t kTwoMiB = 2u * kMiB;
constexpr std::size_t kTwoMiBPitch = 524288u;

// Spatial inputs: width 240 so the doubled spatial output (480x270) is a legal
// temporal input. Pitch 15520 is the largest 32-byte aligned pitch that keeps
// pitch * 135 <= 2 MiB, so each of the four spatial inputs retains 2,095,200
// bytes.
constexpr std::uint32_t kWaveWidth = 240;
constexpr std::uint32_t kWaveHeight = 135;
constexpr std::size_t kWavePitch = (kTwoMiB / kWaveHeight) / 32 * 32;
constexpr std::size_t kWaveBytes = kWavePitch * kWaveHeight;

constexpr std::uint32_t kWave4Width = 480;
constexpr std::uint32_t kWave4Height = 270;
constexpr std::size_t kWave4Pitch = ((std::size_t(kWave4Width) * 2 + 31) / 32) * 32;
constexpr std::size_t kWave4Bytes = kWave4Pitch * kWave4Height;

constexpr std::uint32_t kOutputWidth = 960;
constexpr std::uint32_t kOutputHeight = 540;
constexpr std::size_t kOutputPitch = ((std::size_t(kOutputWidth) * 2 + 31) / 32) * 32;
constexpr std::size_t kOutputBytes = kOutputPitch * kOutputHeight;

// Per channel: four padded wavelet5 inputs, four wavelet4 inputs (the spatial
// lowpass is temporal band 0), one wavelet2 lowpass output and the sink token.
constexpr std::size_t kChainBytesPerChannel =
    4 * kWaveBytes + 4 * kWave4Bytes + kOutputBytes + 1;
constexpr std::size_t kChainBytes = 3 * kChainBytesPerChannel;
constexpr std::size_t kOneStageCeiling = 24u * kMiB + 2u * kMiB;

static_assert(kWavePitch % 32 == 0 && kWaveBytes <= kTwoMiB, "spatial input pitch");
static_assert(kWavePitch == 15520 && kWaveBytes == 2095200, "padded spatial extent");
static_assert(kWave4Pitch == 960 && kWave4Bytes == 259200, "temporal input extent");
static_assert(kOutputPitch == 1920 && kOutputBytes == 1036800, "temporal output extent");
static_assert(kChainBytes > kOneStageCeiling, "the two-stage chain exceeds the one-stage ceiling");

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

void require(bool ok, const char* predicate) {
    if (!ok) {
        std::fprintf(stderr, "GENERATION-BUDGET-144 BROKEN first_predicate=%s\n", predicate);
        throw std::runtime_error(predicate);
    }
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

struct AlignedPlane {
    std::int16_t* data = nullptr;
    std::size_t bytes = 0;
    explicit AlignedPlane(std::size_t byte_count) : bytes(byte_count) {
        void* memory = AllocateAligned(byte_count, 32);
        if (!memory) throw std::bad_alloc();
        data = static_cast<std::int16_t*>(memory);
        std::memset(data, 0, byte_count);
    }
    ~AlignedPlane() { FreeAligned(data); }
    AlignedPlane(const AlignedPlane&) = delete;
    AlignedPlane& operator=(const AlignedPlane&) = delete;
};

void fill_plane(AlignedPlane& plane, std::uint32_t width, std::uint32_t height,
                std::size_t pitch, std::int16_t value) {
    std::memset(static_cast<void*>(plane.data), 0, plane.bytes);
    if (value == 0) return;
    for (std::uint32_t y = 0; y < height; ++y)
        std::fill_n(plane.data + y * (pitch / 2), width, value);
}

void rule_ceiling() {
    const bool ok = kPlaneGenerationBudget == 54u * kMiB &&
                    kChainBytes > kOneStageCeiling &&
                    kChainBytes < kPlaneGenerationBudget;
    char detail[192];
    std::snprintf(detail, sizeof detail, "ceiling=%zu chain=%zu one_stage=%zu",
                  kPlaneGenerationBudget, kChainBytes, kOneStageCeiling);
    required("GB-ceiling", ok,
             ok ? "the two-stage 54 MiB ceiling covers the 31,363,203-byte chain; "
                  "the one-stage 26 MiB ceiling does not"
                : std::string(detail));
}

// A real admitted two-stage chain over Y, V and U in one generation: four
// padded wavelet5 bands feed MakeSpatialLowpassTask, whose wavelet4 lowpass is
// the temporal band 0 beside three highpass bands feeding
// MakeTemporalLowpassTask. DC 4000 in wavelet5 band 0 is 1000 after the
// spatial inverse and stays 1000 through the temporal descale.
void rule_two_stage_chain(std::size_t workers) {
    std::atomic<int> sinks{0};
    std::atomic<int> bad{0};
    std::vector<TaskSpec> tasks;
    for (std::uint32_t channel = 0; channel < 3; ++channel) {
        for (std::uint32_t band = 0; band < 4; ++band) {
            tasks.push_back(TaskSpec{
                {channel, 0, 5, 0, band}, {},
                [band](const TaskContext& context) {
                    AlignedPlane plane(kWaveBytes);
                    fill_plane(plane, kWaveWidth, kWaveHeight, kWavePitch,
                               band == 0 ? std::int16_t{4000} : std::int16_t{0});
                    require(context.publish_plane(plane.data, plane.bytes, kWaveWidth,
                                                  kWaveHeight, kWavePitch),
                            "padded wavelet5 plane admitted");
                },
                [] { return true; }});
        }
        tasks.push_back(MakeSpatialLowpassTask(kGen, channel, kWaveWidth, kWaveHeight,
                                               kWavePitch));
        for (std::uint32_t band = 1; band < 4; ++band) {
            tasks.push_back(TaskSpec{
                {channel, 0, 4, 0, band}, {},
                [](const TaskContext& context) {
                    AlignedPlane plane(kWave4Bytes);
                    require(context.publish_plane(plane.data, plane.bytes, kWave4Width,
                                                  kWave4Height, kWave4Pitch),
                            "wavelet4 highpass plane admitted");
                },
                [] { return true; }});
        }
        tasks.push_back(MakeTemporalLowpassTask(kGen, channel, kWave4Width, kWave4Height,
                                                kWave4Pitch));
        tasks.push_back(TaskSpec{
            {channel, 1, 0, 0, 0}, {{channel, 0, 2, 0, 0}},
            [channel, &sinks, &bad](const TaskContext& context) {
                const PlaneIdentity expected{kGen, channel, 2, 0, 0, 0,
                                              kOutputWidth, kOutputHeight, kOutputPitch};
                const PlaneView view = context.input_plane(0, expected);
                if (!view.valid() || view.version != 1 ||
                    view.sample != PlaneSample::Signed16LittleEndian ||
                    view.wavelet != 2 || view.band != 0 ||
                    view.bytes != kOutputBytes) {
                    bad.fetch_add(1);
                } else {
                    bool exact = true;
                    for (std::uint32_t y = 0; y < kOutputHeight && exact; ++y)
                        for (std::uint32_t x = 0; x < kOutputWidth; ++x) {
                            std::int16_t value;
                            std::memcpy(&value,
                                static_cast<const unsigned char*>(view.data) +
                                    y * kOutputPitch + x * 2, 2);
                            if (value != 1000) exact = false;
                        }
                    if (!exact) bad.fetch_add(1);
                }
                sinks.fetch_add(1);
                const unsigned char token = 1;
                require(context.publish(&token, 1), "sink publication");
            },
            [] { return true; }});
    }
    require(tasks.size() == 30, "ten nodes per channel");
    DecodeTaskGraph graph(kGen, GraphProfile::Synthetic, std::move(tasks));
    const bool ran = graph.run(workers);
    bool all_completed = ran;
    for (std::size_t node = 0; node < 30; ++node)
        all_completed = all_completed && graph.state(node) == TaskState::Completed;
    const bool ok = ran && graph.error() == GraphError::None && graph.quiescent() &&
                    sinks.load() == 3 && bad.load() == 0 && all_completed &&
                    graph.owned_publication_bytes() == kChainBytes;
    char detail[256];
    std::snprintf(detail, sizeof detail,
                  "run=%d error=%d sinks=%d bad=%d owned=%zu expected=%zu budget=%zu",
                  ran ? 1 : 0, static_cast<int>(graph.error()), sinks.load(), bad.load(),
                  graph.owned_publication_bytes(), kChainBytes, kPlaneGenerationBudget);
    required("GB-two-stage", ok,
             ok ? "the real padded two-stage chain over three channels completed and "
                  "retained exactly the expected bytes"
                : std::string(detail));
}

// 27 legal plane keys hold exactly the 54 MiB ceiling (3 channels x 4 wavelet5,
// 3 x 4 wavelet4 and 3 x wavelet2 band 0, each 2 MiB). A 28th legal plane
// (wavelet5 frame 1) is refused before the copy: no version, no ready
// transition for its consumer, no consumer run and no charge. With
// larger_limit the caller's 56 MiB value is clamped down to the same ceiling.
void rule_over_budget(std::size_t workers, bool larger_limit) {
    AlignedPlane source(kTwoMiB);
    GraphLimits limits;
    if (larger_limit) limits.generation_budget_bytes = kPlaneGenerationBudget + kTwoMiB;
    std::atomic<int> accepted{0};
    std::atomic<int> refused{0};
    std::atomic<int> consumer_runs{0};
    std::vector<TaskSpec> tasks;
    std::vector<TaskKey> filler_keys;
    std::vector<std::size_t> filler_nodes;
    for (std::uint32_t channel = 0; channel < 3; ++channel) {
        for (std::uint32_t band = 0; band < 4; ++band) {
            filler_keys.push_back({channel, 0, 5, 0, band});
            filler_nodes.push_back(tasks.size());
            tasks.push_back(TaskSpec{
                {channel, 0, 5, 0, band}, {},
                [&accepted, &refused, &source](const TaskContext& context) {
                    if (context.publish_plane(source.data, kTwoMiB, 480, 4, kTwoMiBPitch))
                        accepted.fetch_add(1);
                    else
                        refused.fetch_add(1);
                },
                [] { return true; }});
        }
        for (std::uint32_t band = 0; band < 4; ++band) {
            filler_keys.push_back({channel, 0, 4, 0, band});
            filler_nodes.push_back(tasks.size());
            tasks.push_back(TaskSpec{
                {channel, 0, 4, 0, band}, {},
                [&accepted, &refused, &source](const TaskContext& context) {
                    if (context.publish_plane(source.data, kTwoMiB, 960, 4, kTwoMiBPitch))
                        accepted.fetch_add(1);
                    else
                        refused.fetch_add(1);
                },
                [] { return true; }});
        }
        filler_keys.push_back({channel, 0, 2, 0, 0});
        filler_nodes.push_back(tasks.size());
        tasks.push_back(TaskSpec{
            {channel, 0, 2, 0, 0}, {},
            [&accepted, &refused, &source](const TaskContext& context) {
                if (context.publish_plane(source.data, kTwoMiB, 960, 4, kTwoMiBPitch))
                    accepted.fetch_add(1);
                else
                    refused.fetch_add(1);
            },
            [] { return true; }});
    }
    require(filler_keys.size() == 27, "27 legal plane keys fill the two-stage ceiling");
    const TaskKey over_key{0, 0, 5, 1, 0};
    const std::size_t over_node = tasks.size();
    tasks.push_back(TaskSpec{
        over_key, filler_keys,
        [&accepted, &refused, &source](const TaskContext& context) {
            if (context.publish_plane(source.data, kTwoMiB, 480, 4, kTwoMiBPitch))
                accepted.fetch_add(1);
            else
                refused.fetch_add(1);
        },
        [] { return true; }});
    const std::size_t consumer_node = tasks.size();
    tasks.push_back(TaskSpec{
        {0, 2, 0, 0, 0}, {over_key},
        [&consumer_runs](const TaskContext& context) {
            consumer_runs.fetch_add(1);
            const unsigned char token = 1;
            context.publish(&token, 1);
        },
        [] { return true; }});
    DecodeTaskGraph graph(kGen, GraphProfile::Synthetic, std::move(tasks), limits);
    const std::size_t ready_before = graph.ready_transitions();
    const bool ran = graph.run(workers);
    bool fillers_published = true;
    for (const auto node : filler_nodes)
        fillers_published = fillers_published &&
            DecodeTaskGraphTestAccess::published_output(graph, node);
    const bool over_published = DecodeTaskGraphTestAccess::published_output(graph, over_node);
    const bool consumer_held = graph.state(consumer_node) != TaskState::Ready &&
                               graph.state(consumer_node) != TaskState::Running &&
                               graph.state(consumer_node) != TaskState::Completed;
    const bool ok = !ran && graph.error() == GraphError::OutputNotPublished &&
                    graph.quiescent() && accepted.load() == 27 && refused.load() == 1 &&
                    consumer_runs.load() == 0 && fillers_published && !over_published &&
                    consumer_held && graph.state(over_node) == TaskState::Failed &&
                    graph.owned_publication_bytes() == kPlaneGenerationBudget &&
                    graph.ready_transitions() == ready_before + 1;
    char detail[320];
    std::snprintf(detail, sizeof detail,
                  "run=%d error=%d accepted=%d refused=%d consumer=%d owned=%zu budget=%zu "
                  "fillers=%d over_published=%d ready %zu->%zu over_state=%d",
                  ran ? 1 : 0, static_cast<int>(graph.error()), accepted.load(),
                  refused.load(), consumer_runs.load(), graph.owned_publication_bytes(),
                  kPlaneGenerationBudget, fillers_published ? 1 : 0,
                  over_published ? 1 : 0, ready_before, graph.ready_transitions(),
                  static_cast<int>(graph.state(over_node)));
    required(larger_limit ? "GB-over-budget-clamped" : "GB-over-budget", ok,
             ok ? "the 28th 2 MiB plane was refused before the copy: no version, "
                  "no ready transition, no consumer wake and no charge"
                : std::string(detail));
}

// A tighter GraphLimits value is honored below the 54 MiB ceiling; zero admits
// no owned publication at all.
void rule_tighter_and_zero() {
    AlignedPlane source(kTwoMiB);
    bool tighter_ok = true;
    {
        GraphLimits limits;
        limits.generation_budget_bytes = kTwoMiB;
        limits.require_published_output = false;
        std::atomic<int> accepted{0};
        std::atomic<int> refused{0};
        DecodeTaskGraph graph(
            kGen, GraphProfile::Synthetic,
            {TaskSpec{{0, 0, 5, 0, 0}, {}, [&](const TaskContext& context) {
                 if (context.publish_plane(source.data, kTwoMiB, 480, 4, kTwoMiBPitch))
                     accepted.fetch_add(1);
                 else
                     refused.fetch_add(1);
             }, [] { return true; }},
             TaskSpec{{0, 0, 5, 0, 1}, {}, [&](const TaskContext& context) {
                 if (context.publish_plane(source.data, kTwoMiB, 480, 4, kTwoMiBPitch))
                     accepted.fetch_add(1);
                 else
                     refused.fetch_add(1);
             }, [] { return true; }}},
            limits);
        const bool ran = graph.run(1);
        tighter_ok = ran && accepted.load() == 1 && refused.load() == 1 &&
                     graph.owned_publication_bytes() == kTwoMiB;
    }
    bool zero_ok = true;
    {
        GraphLimits limits;
        limits.generation_budget_bytes = 0;
        limits.require_published_output = false;
        std::atomic<int> accepted{0};
        std::atomic<int> refused{0};
        DecodeTaskGraph graph(
            kGen, GraphProfile::Synthetic,
            {TaskSpec{{0, 0, 5, 0, 0}, {}, [&](const TaskContext& context) {
                 if (context.publish_plane(source.data, kTwoMiB, 480, 4, kTwoMiBPitch))
                     accepted.fetch_add(1);
                 else
                     refused.fetch_add(1);
             }, [] { return true; }}},
            limits);
        const bool ran = graph.run(1);
        zero_ok = ran && accepted.load() == 0 && refused.load() == 1 &&
                  graph.owned_publication_bytes() == 0;
    }
    char detail[128];
    std::snprintf(detail, sizeof detail, "tighter=%d zero=%d",
                  tighter_ok ? 1 : 0, zero_ok ? 1 : 0);
    required("GB-tighter-and-zero", tighter_ok && zero_ok,
             tighter_ok && zero_ok
                 ? "a tighter 2 MiB ceiling admitted one plane and refused the next; "
                   "zero admitted none"
                 : std::string(detail));
}

}  // namespace

int main(int argc, char** argv) {
    try {
        std::size_t workers = 1;
        if (argc > 1)
            workers = static_cast<std::size_t>(std::strtoul(argv[1], nullptr, 10));
        if (workers != 1 && workers != 2 && workers != 4 && workers != 16) {
            std::printf("usage: %s [workers 1|2|4|16]\n", argv[0]);
            return 2;
        }
        std::printf("INFO workers=%zu synthetic two-stage generation budget only; "
                    "issue 195 races and decoder claims are not in this gate\n", workers);
        rule_ceiling();
        rule_tighter_and_zero();
        rule_two_stage_chain(workers);
        rule_over_budget(workers, false);
        rule_over_budget(workers, true);
        if (failures != 0) {
            std::printf("SCHEDULER-GENERATION-BUDGET FAIL workers=%zu holds=%d failures=%d\n",
                         workers, holds, failures);
            return 1;
        }
        std::printf("SCHEDULER-GENERATION-BUDGET PASS workers=%zu holds=%d failures=0\n",
                     workers, holds);
        return 0;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "GENERATION-BUDGET-144 BROKEN first_predicate=%s\n", e.what());
        return 1;
    }
}
