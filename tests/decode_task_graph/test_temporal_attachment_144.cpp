// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Synthetic S3 temporal attachment (issue #144 slice 3). Not a decoder, not a
// pixel oracle and not an original corpus replay. Rules, in order:
//   1  four real graph edges carry wavelet4 bands 0..3 into one same-channel
//      wavelet2 band 0; DC 4000 in band 0 yields 4000 at every output sample
//   2  a missing fourth band leaves the consumer not Ready, graph error
//      OutputNotPublished, and no fabricated plane reaches the sink
//   3  a crossed band, a wrong generation, an untyped producer and an SDK
//      V/U swap are hard failures, never silent passes
//   4  cancellation discards the partial output; the graph reports Canceled

#include "decode_s3_attachment.h"
#include "decode_s3_plane.h"
#include "decode_spatial_descale.h"
#include "decode_spatial_scalar.h"

#include <array>
#include <cstdio>
#include <cstring>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

using namespace hypercine::detail;
namespace {
constexpr Generation kGen{144, 3, 1};
void require(bool ok, const char* predicate) {
    if (!ok) {
        // A callback exception is converted to GraphError by the scheduler.
        // Print the failing predicate here, before that conversion hides it.
        std::fprintf(stderr, "TEMPORAL-ATTACHMENT-144 BROKEN first_predicate=%s\n", predicate);
        throw std::runtime_error(predicate);
    }
}
enum class Mutant {
    None,
    WrongBand,
    WrongChannel,
    VuSwap,
    Untyped,
    Cancel,
    WrongGeneration,
    MissingBand,
};

// The widened key space itself: wavelet4 bands 0..3 and the wavelet2 band-0
// lowpass are planes; a crossed band, a wavelet2 bandwidth > 0 and an SDK V/U
// swap are not.
void rule_admission() {
    constexpr std::uint32_t w = 16, h = 4;
    std::array<OwnedSignedPlane, 4> bands{
        OwnedSignedPlane(w, h), OwnedSignedPlane(w, h),
        OwnedSignedPlane(w, h), OwnedSignedPlane(w, h)};
    for (std::uint32_t b = 0; b < 4; ++b) {
        const auto v = bands[b].view();
        const PlaneEdge edge{kGen, 0, 4, b, {v.data, v.width, v.height, v.pitch, v.bytes}};
        const TaskKey key{0, 0, 4, 0, b};
        require(match_plane_edge(edge, key, kGen) == EdgeStatus::Match,
                "wavelet4 band edge match");
        PlaneEdge crossed = edge;
        crossed.band = (b + 1) % 4;
        require(match_plane_edge(crossed, key, kGen) == EdgeStatus::Band,
                "crossed wavelet4 band edge rejected");
        PlaneEdge swapped = edge;
        swapped.channel = 1;
        require(match_plane_edge(swapped, TaskKey{2, 0, 4, 0, b}, kGen) == EdgeStatus::Channel,
                "V/U swapped wavelet4 edge rejected");
        BufferVersion owned;
        owned.generation = kGen;
        owned.version = 1;
        owned.data = v.data;
        owned.bytes = v.bytes;
        const AdmittedPlane admitted = admit_owned_plane(owned, edge, key, kGen);
        require(admitted.ok && admitted.plane.data == v.data && admitted.plane.bytes == v.bytes,
                "wavelet4 band owned span admitted");
        require(!admit_owned_plane(owned, crossed, key, kGen).ok,
                "crossed wavelet4 band owned span rejected");
    }
    OwnedDescalePlane output(32, 8);
    const auto o = output.view();
    const PlaneEdge lowpass{kGen, 0, 2, 0, {o.data, o.width, o.height, o.pitch, o.bytes}};
    require(match_plane_edge(lowpass, TaskKey{0, 0, 2, 0, 0}, kGen) == EdgeStatus::Match,
            "wavelet2 band0 edge match");
    PlaneEdge highpass = lowpass;
    highpass.band = 1;
    require(match_plane_edge(highpass, TaskKey{0, 0, 2, 0, 1}, kGen) == EdgeStatus::Band,
            "wavelet2 highpass rejected");
    require(match_plane_edge(lowpass, TaskKey{0, 0, 4, 0, 0}, kGen) == EdgeStatus::Wavelet,
            "wavelet2 edge under a wavelet4 key rejected");
    require(match_plane_edge(lowpass, TaskKey{0, 0, 3, 0, 0}, kGen) == EdgeStatus::Wavelet,
            "wavelet level 3 rejected");
    PlaneEdge swapped = lowpass;
    swapped.channel = 1;
    require(match_plane_edge(swapped, TaskKey{2, 0, 2, 0, 0}, kGen) == EdgeStatus::Channel,
            "V/U swapped wavelet2 edge rejected");
    BufferVersion owned;
    owned.generation = kGen;
    owned.version = 1;
    owned.data = o.data;
    owned.bytes = o.bytes;
    require(admit_owned_plane(owned, lowpass, TaskKey{0, 0, 2, 0, 0}, kGen).ok,
            "wavelet2 band0 owned span admitted");
    require(!admit_owned_plane(owned, highpass, TaskKey{0, 0, 2, 0, 1}, kGen).ok,
            "wavelet2 highpass owned span rejected");
}
void exercise(unsigned workers, unsigned channel, unsigned w, unsigned h, Mutant mutant) {
    std::array<OwnedSignedPlane, 4> planes{
        OwnedSignedPlane(w, h), OwnedSignedPlane(w, h),
        OwnedSignedPlane(w, h), OwnedSignedPlane(w, h)};
    for (unsigned b = 0; b < 4; ++b) {
        auto v = planes[b].view();
        for (unsigned y = 0; y < h; ++y)
            for (unsigned x = 0; x < w; ++x)
                v.data[y * v.pitch / 2 + x] = static_cast<std::int16_t>(b == 0 ? 4000 : 0);
    }
    const auto input = planes[0].view();
    const Generation consumer_generation =
        mutant == Mutant::WrongGeneration ? Generation{144, 3, 2} : kGen;
    auto consumer = MakeTemporalLowpassTask(consumer_generation, channel, w, h, input.pitch);
    if (mutant == Mutant::WrongBand) std::swap(consumer.inputs[0], consumer.inputs[1]);
    // A legal foreign channel (and, for V/U, the other chroma channel), so the
    // refusal must come from the consumer's identity check, not from a key
    // guard that rejects channel > 2.
    unsigned source_channel = channel;
    if (mutant == Mutant::WrongChannel) source_channel = (channel + 1) % 3;
    if (mutant == Mutant::VuSwap) source_channel = 3 - channel;
    if (mutant == Mutant::WrongChannel || mutant == Mutant::VuSwap)
        for (auto& key : consumer.inputs) key.channel = source_channel;

    DecodeTaskGraph* running = nullptr;
    const bool missing = mutant == Mutant::MissingBand;
    std::vector<TaskSpec> tasks;
    // LL (band 0) is deliberately queued after the other bands. Even at one
    // worker the consumer must remain Pending until this last required band
    // completes, which is what makes the fourth edge a real edge.
    for (unsigned b : std::array<unsigned, 4>{{1, 2, 3, 0}}) {
        tasks.push_back({{source_channel, 0, 4, 0, b}, {},
            [&, b](const TaskContext& ctx) {
                auto v = planes[b].view();
                if (b == 0 && !missing)
                    require(running->state(4) == TaskState::Pending,
                            "temporal consumer admitted before LL publication");
                if (missing && b == 3) return; // the fourth edge never publishes
                // Rejection must be atomic, and a later valid extent may publish.
                require(!ctx.publish_plane(v.data, v.bytes - 1, w, h, v.pitch),
                        "short-span plane admitted");
                const bool ok = mutant == Mutant::Untyped
                    ? ctx.publish(v.data, v.bytes)
                    : ctx.publish_plane(v.data, v.bytes, w, h, v.pitch);
                require(ok, "valid source plane rejected");
                std::fill_n(v.data, v.bytes / 2, static_cast<std::int16_t>(-12345));
            },
            [] { return true; }});
    }
    if (mutant == Mutant::Cancel) {
        auto original = consumer.execute;
        consumer.execute = [&running, original](const TaskContext& ctx) {
            require(running->cancel(kGen), "cancel not observed");
            original(ctx);
        };
    }
    tasks.push_back(std::move(consumer));
    unsigned sinks = 0, sink_entries = 0;
    tasks.push_back({{channel, 1, 0, 0, 0}, {{channel, 0, 2, 0, 0}},
        [&](const TaskContext& ctx) {
            ++sink_entries;
            const unsigned ow = w * 2, oh = h * 2;
            const std::size_t pitch = (ow * 2 + 31) / 32 * 32;
            PlaneIdentity expected{kGen, channel, 2, 0, 0, 0, ow, oh, pitch};
            const auto result = ctx.input_plane(0, expected);
            require(result.valid() && result.version == 1 &&
                        result.sample == PlaneSample::Signed16LittleEndian,
                    "output typed version");
            require(result.wavelet == 2 && result.band == 0, "output identity");
            auto foreign = expected;
            foreign.generation.value++;
            require(!ctx.input_plane(0, foreign).valid(), "foreign generation admitted");
            foreign = expected;
            foreign.band = 1;
            require(!ctx.input_plane(0, foreign).valid(), "wrong output band admitted");
            foreign = expected;
            foreign.wavelet = 4;
            require(!ctx.input_plane(0, foreign).valid(), "wrong output wavelet admitted");
            foreign = expected;
            foreign.width = w;
            require(!ctx.input_plane(0, foreign).valid(), "wrong output extent admitted");
            for (unsigned y = 0; y < oh; ++y)
                for (unsigned x = 0; x < ow; ++x) {
                    std::int16_t value;
                    std::memcpy(&value,
                        static_cast<const unsigned char*>(result.data) + y * pitch + x * 2, 2);
                    require(value == 4000, "bit-exact coefficient");
                }
            ++sinks;
            const unsigned char token = 1;
            require(ctx.publish(&token, 1), "sink publication");
        },
        [] { return true; }});
    DecodeTaskGraph graph(kGen, GraphProfile::Synthetic, std::move(tasks));
    running = &graph;
    const bool ok = graph.run(workers);
    require(graph.quiescent(), "worker drain");
    if (mutant == Mutant::None) {
        require(ok && sinks == 1 && sink_entries == 1, "complete temporal attachment");
        require(graph.error() == GraphError::None, "complete graph error");
        for (std::size_t node = 0; node < 6; ++node)
            require(graph.state(node) == TaskState::Completed, "completed node");
    } else if (mutant == Mutant::Cancel) {
        require(!ok && sinks == 0 && sink_entries == 0, "cancel reached temporal output consumer");
        require(graph.error() == GraphError::Canceled, "cancel error");
        require(graph.state(4) != TaskState::Ready && graph.state(4) != TaskState::Completed,
                "canceled temporal node became ready");
        require(graph.state(5) != TaskState::Ready &&
                    graph.state(5) != TaskState::Completed,
                "canceled successor became ready");
    } else if (mutant == Mutant::MissingBand) {
        require(!ok && sinks == 0 && sink_entries == 0, "missing band published a plane");
        require(graph.error() == GraphError::OutputNotPublished, "missing band error");
        require(graph.state(4) == TaskState::Failed, "missing band consumer state");
        require(graph.state(4) != TaskState::Ready && graph.state(4) != TaskState::Completed,
                "missing band consumer became ready");
        require(graph.state(5) != TaskState::Ready && graph.state(5) != TaskState::Completed,
                "missing band successor became ready");
    } else {
        require(!ok && sinks == 0 && sink_entries == 0,
                "mutant reached temporal output consumer");
        require(graph.state(4) == TaskState::Failed, "mutant consumer state");
        require(graph.state(5) != TaskState::Ready && graph.state(5) != TaskState::Completed,
                "failed successor ready");
        require(graph.error() == GraphError::Callback, "first error changed");
    }
}
}  // namespace

int main(int argc, char** argv) {
    try {
        require(argc == 2, "workers argument");
        const unsigned workers = static_cast<unsigned>(std::stoul(argv[1]));
        require(workers == 1 || workers == 2 || workers == 4 || workers == 16, "worker matrix");
        rule_admission();
        for (unsigned ch = 0; ch < 3; ++ch) {
            for (const auto& extent :
                 std::array<std::array<unsigned, 2>, 4>{{{{120, 135}}, {{240, 135}},
                                                        {{480, 270}}, {{240, 270}}}})
                exercise(workers, ch, extent[0], extent[1], Mutant::None);
            for (auto mutant :
                 {Mutant::WrongBand, Mutant::WrongChannel, Mutant::Untyped, Mutant::Cancel,
                  Mutant::WrongGeneration, Mutant::MissingBand})
                exercise(workers, ch, 16, 4, mutant);
        }
        // SDK V/U swap: channel 1 is V and channel 2 is U and the two chroma
        // channels are never interchangeable.
        for (unsigned ch = 1; ch <= 2; ++ch)
            exercise(workers, ch, 16, 4, Mutant::VuSwap);
        std::printf("TEMPORAL-ATTACHMENT-144 PASS workers=%u\n", workers);
        return 0;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "TEMPORAL-ATTACHMENT-144 BROKEN first_predicate=%s\n", e.what());
        return 1;
    }
}
