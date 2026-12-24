// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// S1 producer relation for the synthetic scheduler (issue #195). The reported
// defect: a consumer that declares its inputs {band 1, band 0} and reads index
// 0 is handed band 1 under the name band 0. TaskContext::input(index)
// addresses the i-th declared input, so the ordinal -- not the band the caller
// meant -- was the edge. The typed overloads admit the declared producer key
// instead. Band 0 is the reported case, not a special one: every band uses the
// same contract.
//
// No SDK, no upstream/ link, no GoPro/CFHD decode. This gate does not
// integrate a real decoder and does not qualify one.
//
// Every rule is required. A BROKEN line exits non-zero. There is no partial pass.
//   S1-ordinal-hazard      untyped read of index 0 is band 1, not band 0
//   S1-typed-band0         a typed read that names band 0 is band 0
//   S1-typed-publication-state  typed read/probe/wait select the producer key
//                               when only one declared producer published
//   S1-typed-undeclared    a typed read of an undeclared band is fail-closed
//
// The S1-ordinal-hazard rule is the "before" witness: it must keep holding
// after the fix, because the untyped overload is unchanged for callers that
// still use it. S1-typed-band0 goes red when the typed read falls back to the
// ordinal path (see gen_mutation in the report). S1-typed-publication-state
// uses a deterministic differing publication state so that a wait or probe
// which validates the key and then uses the ordinal source is also red.
#include "decode_task_graph.h"

#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <functional>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace {

using namespace hypercine::detail;

const Generation kGeneration{195, 7, 1};
constexpr std::size_t kBytes = 8;
constexpr unsigned char kBand1Marker = 0xB1;
constexpr unsigned char kBand0Marker = 0xB0;

int failures = 0;
int holds = 0;

void required(const char* rule, bool holds_now, const std::string& detail) {
    if (holds_now) {
        ++holds;
        std::printf("RULE %s HOLDS %s\n", rule, detail.c_str());
        return;
    }
    ++failures;
    std::printf("RULE %s BROKEN %s\n", rule, detail.c_str());
}

// Producer key: channel 0, transform 0, wavelet5 level, frame 0, and the band
// the caller consumes. Only the band separates the two producers of the fixture.
TaskKey band_key(std::uint32_t band) { return TaskKey{0, 0, 5, 0, band}; }

std::vector<unsigned char> payload(unsigned char marker) {
    std::vector<unsigned char> bytes(kBytes);
    for (std::size_t i = 0; i < kBytes; ++i)
        bytes[i] = static_cast<unsigned char>(marker + (i & 0x03));
    return bytes;
}

// The view is the graph-owned copy described by the marker, with every byte
// matching. A view of another band fails on the first byte, so a silent
// substitution cannot pass.
bool carries(const BufferVersion& view, unsigned char marker) {
    if (!view.valid() || view.data == nullptr || view.bytes != kBytes) return false;
    const auto* bytes = static_cast<const unsigned char*>(view.data);
    for (std::size_t i = 0; i < kBytes; ++i)
        if (bytes[i] != static_cast<unsigned char>(marker + (i & 0x03))) return false;
    return true;
}

bool empty_view(const BufferVersion& view) {
    return !view.valid() && view.data == nullptr && view.bytes == 0 && view.version == 0;
}

// The consumers in this gate read and do not publish, exactly like a caller
// that uses the graph as a worker pool. That opt-out is explicit per graph
// (GraphLimits::require_published_output), never a per-task exemption.
GraphLimits consumer_limits() {
    GraphLimits limits;
    limits.require_published_output = false;
    return limits;
}

// ---------------------------------------------------------------------------
// S1-ordinal-hazard. Declared inputs are {band 1, band 0}, in that order. The
// untyped read of index 0 must still be band 1: that is today's behaviour,
// and the fixture the typed rules are compared against. If this rule stops
// holding, the typed tests below would no longer describe the reported bug.
// ---------------------------------------------------------------------------
void rule_ordinal_hazard(std::size_t workers) {
    const auto band1 = payload(kBand1Marker);
    const auto band0 = payload(kBand0Marker);
    std::atomic<int> index0_is_band1{0};
    std::atomic<int> index0_is_band0{0};
    std::atomic<int> index1_is_band0{0};
    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic, {
        {band_key(1), {},
         [&](const TaskContext& context) {
             if (!context.publish(band1.data(), band1.size()))
                 throw std::runtime_error("band 1 publish failed");
         },
         {[] { return true; }}},
        {band_key(0), {},
         [&](const TaskContext& context) {
             if (!context.publish(band0.data(), band0.size()))
                 throw std::runtime_error("band 0 publish failed");
         },
         {[] { return true; }}},
        {TaskKey{0, 0, 6, 0, 1}, {band_key(1), band_key(0)},
         [&](const TaskContext& context) {
             const BufferVersion first = context.input(0);
             const BufferVersion second = context.input(1);
             if (carries(first, kBand1Marker)) ++index0_is_band1;
             if (carries(first, kBand0Marker)) ++index0_is_band0;
             if (carries(second, kBand0Marker)) ++index1_is_band0;
         },
         {[] { return true; }}}},
        consumer_limits());
    const bool ran = graph.run(workers);
    char detail[320];
    std::snprintf(detail, sizeof(detail),
                  "run=%d error=%d index0_band1=%d (expected 1) index0_band0=%d "
                  "(expected 0) index1_band0=%d (expected 1)",
                  static_cast<int>(ran), static_cast<int>(graph.error()),
                  index0_is_band1.load(), index0_is_band0.load(), index1_is_band0.load());
    required("S1-ordinal-hazard",
             ran && graph.error() == GraphError::None && index0_is_band1.load() == 1 &&
                 index0_is_band0.load() == 0 && index1_is_band0.load() == 1,
             detail);
}

// ---------------------------------------------------------------------------
// S1-typed-band0. Same declaration {band 1, band 0}, but the read names the
// producer key. The typed read of ordinal 0 that expects band 0 must return
// band 0, at both ordinals and for both keys. The probe and the bounded wait
// of that key must also see the publication. This is the rule that goes red
// if the typed overload ever falls back to the ordinal path.
// ---------------------------------------------------------------------------
void rule_typed_band0(std::size_t workers) {
    const auto band1 = payload(kBand1Marker);
    const auto band0 = payload(kBand0Marker);
    std::atomic<int> typed_hits{0};
    std::atomic<int> typed_wrong{0};
    std::atomic<int> published_hits{0};
    std::atomic<int> wrong_published{0};
    std::atomic<int> waits_ok{0};
    std::atomic<int> waits_threw{0};
    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic, {
        {band_key(1), {},
         [&](const TaskContext& context) {
             if (!context.publish(band1.data(), band1.size()))
                 throw std::runtime_error("band 1 publish failed");
         },
         {[] { return true; }}},
        {band_key(0), {},
         [&](const TaskContext& context) {
             if (!context.publish(band0.data(), band0.size()))
                 throw std::runtime_error("band 0 publish failed");
         },
         {[] { return true; }}},
        {TaskKey{0, 0, 6, 0, 2}, {band_key(1), band_key(0)},
         [&](const TaskContext& context) {
             if (carries(context.input(0, band_key(0)), kBand0Marker)) ++typed_hits;
             if (carries(context.input(1, band_key(0)), kBand0Marker)) ++typed_hits;
             if (carries(context.input(0, band_key(1)), kBand1Marker)) ++typed_hits;
             if (carries(context.input(0, band_key(0)), kBand1Marker)) ++typed_wrong;
             if (carries(context.input(0, band_key(1)), kBand0Marker)) ++typed_wrong;
             if (context.input_published(0, band_key(0))) ++published_hits;
             if (context.input_published(0, band_key(1))) ++published_hits;
             if (context.input_published(0, band_key(2))) ++wrong_published;
             const auto began = std::chrono::steady_clock::now();
             try {
                 context.wait_for_input(0, band_key(0), std::chrono::milliseconds(2000));
                 const auto elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
                                          std::chrono::steady_clock::now() - began)
                                          .count();
                 if (elapsed < 250) ++waits_ok;
             } catch (const PublicationTimeout&) {
                 ++waits_threw;
             }
         },
         {[] { return true; }}}},
        consumer_limits());
    const bool ran = graph.run(workers);
    char detail[384];
    std::snprintf(detail, sizeof(detail),
                  "run=%d error=%d typed_hits=%d (expected 3) typed_wrong=%d "
                  "published_hits=%d (expected 2) wrong_published=%d waits_ok=%d "
                  "waits_threw=%d",
                  static_cast<int>(ran), static_cast<int>(graph.error()), typed_hits.load(),
                  typed_wrong.load(), published_hits.load(), wrong_published.load(),
                  waits_ok.load(), waits_threw.load());
    required("S1-typed-band0",
             ran && graph.error() == GraphError::None && typed_hits.load() == 3 &&
                 typed_wrong.load() == 0 && published_hits.load() == 2 &&
                 wrong_published.load() == 0 && waits_ok.load() == 1 &&
                 waits_threw.load() == 0,
             detail);
}

// ---------------------------------------------------------------------------
// S1-typed-undeclared. A key that no declared input names is not an edge of
// this consumer and is never published for it. The typed read is empty, the
// probe is false, and the bounded wait throws PublicationTimeout without
// parking. An ordinal outside the declared inputs is the same fail-closed
// answer. A declared key keeps working after both refusals. Both waits request
// a deliberately long 2000 ms budget; the assertion window stays below 250 ms,
// so a wait that parks for the full deadline instead of refusing immediately is
// red, not hidden under a loose 3000 ms bound.
// ---------------------------------------------------------------------------
void rule_typed_undeclared(std::size_t workers) {
    const auto band1 = payload(kBand1Marker);
    const auto band0 = payload(kBand0Marker);
    std::atomic<int> empties{0};
    std::atomic<int> probes_false{0};
    std::atomic<int> timeouts{0};
    std::atomic<int> unexpected{0};
    std::atomic<int> still_reads_band0{0};
    std::atomic<long long> waited_ms{-1};
    std::atomic<long long> out_of_range_ms{-1};
    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic, {
        {band_key(1), {},
         [&](const TaskContext& context) {
             if (!context.publish(band1.data(), band1.size()))
                 throw std::runtime_error("band 1 publish failed");
         },
         {[] { return true; }}},
        {band_key(0), {},
         [&](const TaskContext& context) {
             if (!context.publish(band0.data(), band0.size()))
                 throw std::runtime_error("band 0 publish failed");
         },
         {[] { return true; }}},
        {TaskKey{0, 0, 6, 0, 3}, {band_key(1), band_key(0)},
         [&](const TaskContext& context) {
             if (empty_view(context.input(0, band_key(2)))) ++empties;
             if (empty_view(context.input(5, band_key(1)))) ++empties;
             if (!context.input_published(0, band_key(2))) ++probes_false;
             if (!context.input_published(5, band_key(1))) ++probes_false;
             const auto began = std::chrono::steady_clock::now();
             try {
                 context.wait_for_input(0, band_key(2), std::chrono::milliseconds(2000));
             } catch (const PublicationTimeout&) {
                 ++timeouts;
                 waited_ms.store(std::chrono::duration_cast<std::chrono::milliseconds>(
                                     std::chrono::steady_clock::now() - began)
                                     .count());
             }
             const auto began_oob = std::chrono::steady_clock::now();
             try {
                 context.wait_for_input(5, band_key(1), std::chrono::milliseconds(2000));
             } catch (const std::out_of_range&) {
                 ++timeouts;
                 out_of_range_ms.store(std::chrono::duration_cast<std::chrono::milliseconds>(
                                           std::chrono::steady_clock::now() - began_oob)
                                           .count());
             }
             if (carries(context.input(0, band_key(0)), kBand0Marker)) ++still_reads_band0;
         },
         {[] { return true; }}}},
        consumer_limits());
    const bool ran = graph.run(workers);
    char detail[448];
    std::snprintf(detail, sizeof(detail),
                  "run=%d error=%d empties=%d (expected 2) probes_false=%d (expected 2) "
                  "timeouts=%d (expected 2) unexpected=%d waited_ms=%lld oob_ms=%lld "
                  "still_reads_band0=%d (expected 1)",
                  static_cast<int>(ran), static_cast<int>(graph.error()), empties.load(),
                  probes_false.load(), timeouts.load(), unexpected.load(),
                  static_cast<long long>(waited_ms.load()),
                  static_cast<long long>(out_of_range_ms.load()), still_reads_band0.load());
    const bool prompt = waited_ms.load() >= 0 && waited_ms.load() < 250 &&
                        out_of_range_ms.load() >= 0 && out_of_range_ms.load() < 250;
    required("S1-typed-undeclared",
             ran && graph.error() == GraphError::None && empties.load() == 2 &&
                 probes_false.load() == 2 && timeouts.load() == 2 && unexpected.load() == 0 &&
                 prompt && still_reads_band0.load() == 1,
             detail);
}

// ---------------------------------------------------------------------------
// S1-typed-publication-state. The producers have DIFFERENT publication state:
// band 1 publishes, band 0 completes without publishing. Both have completed
// when the consumer runs, so the state is deterministic at every worker count
// (require_published_output is off for this synthetic pool). A typed read,
// probe or wait that validates the expected key but then uses the ordinal
// source would consult band 1 for ordinal 0 and answer for band 0 wrongly.
// S1-typed-band0 cannot see that mutation because both of its producers have
// already published.
//
// The declared, unpublished band 0 is also the deadline witness: its 50 ms
// typed wait must park and throw PublicationTimeout after at least the
// requested 50 ms and before 250 ms. It is not an undeclared key.
// ---------------------------------------------------------------------------
void rule_typed_publication_state(std::size_t workers) {
    const auto band1 = payload(kBand1Marker);
    const auto band0 = payload(kBand0Marker);
    std::atomic<int> wrong_reads{0};
    std::atomic<int> probes_false{0};
    std::atomic<int> probes_true{0};
    std::atomic<int> wrong_probes{0};
    std::atomic<int> deadline_timeouts{0};
    std::atomic<int> unexpected{0};
    std::atomic<long long> waited_ms{-1};
    std::atomic<long long> published_ms{-1};
    DecodeTaskGraph graph(kGeneration, GraphProfile::Synthetic, {
        {band_key(1), {},
         [&](const TaskContext& context) {
             if (!context.publish(band1.data(), band1.size()))
                 throw std::runtime_error("band 1 publish failed");
         },
         {[] { return true; }}},
        {band_key(0), {},
         [&](const TaskContext&) {
             // Completes without publishing: require_published_output is off.
         },
         {[] { return true; }}},
        {TaskKey{0, 0, 6, 0, 4}, {band_key(1), band_key(0)},
         [&](const TaskContext& context) {
             // Typed reads: band 0 is unpublished under either ordinal; the
             // published band 1 is reachable under either declared ordinal.
             if (!empty_view(context.input(0, band_key(0)))) ++wrong_reads;
             if (!empty_view(context.input(1, band_key(0)))) ++wrong_reads;
             if (!carries(context.input(0, band_key(1)), kBand1Marker)) ++wrong_reads;
             if (!carries(context.input(1, band_key(1)), kBand1Marker)) ++wrong_reads;
             // Typed probes: same publication state, selected by key.
             if (!context.input_published(0, band_key(0))) ++probes_false;
             if (!context.input_published(1, band_key(0))) ++probes_false;
             if (context.input_published(0, band_key(1))) ++probes_true;
             if (context.input_published(1, band_key(1))) ++probes_true;
             if (context.input_published(0, band_key(0))) ++wrong_probes;
             if (context.input_published(1, band_key(0))) ++wrong_probes;
             if (!context.input_published(0, band_key(1))) ++wrong_probes;
             if (!context.input_published(1, band_key(1))) ++wrong_probes;
             // The published producer returns at once at ordinal 1 too: the
             // key selects band 1 although ordinal 1 holds band 0.
             const auto published_began = std::chrono::steady_clock::now();
             try {
                 context.wait_for_input(1, band_key(1), std::chrono::milliseconds(50));
             } catch (...) {
                 ++unexpected;
             }
             published_ms.store(std::chrono::duration_cast<std::chrono::milliseconds>(
                                     std::chrono::steady_clock::now() - published_began)
                                     .count());
             // Declared but unpublished: the wait must honor the 50 ms deadline.
             const auto deadline_began = std::chrono::steady_clock::now();
             try {
                 context.wait_for_input(0, band_key(0), std::chrono::milliseconds(50));
             } catch (const PublicationTimeout&) {
                 ++deadline_timeouts;
                 waited_ms.store(std::chrono::duration_cast<std::chrono::milliseconds>(
                                     std::chrono::steady_clock::now() - deadline_began)
                                     .count());
             } catch (...) {
                 ++unexpected;
             }
         },
         {[] { return true; }}}},
        consumer_limits());
    const bool ran = graph.run(workers);
    char detail[448];
    std::snprintf(detail, sizeof(detail),
                  "run=%d error=%d wrong_reads=%d (expected 0) probes_false=%d "
                  "(expected 2) probes_true=%d (expected 2) wrong_probes=%d "
                  "(expected 0) deadline_timeouts=%d (expected 1) unexpected=%d "
                  "waited_ms=%lld (>=50,<250) published_ms=%lld (<250)",
                  static_cast<int>(ran), static_cast<int>(graph.error()), wrong_reads.load(),
                  probes_false.load(), probes_true.load(), wrong_probes.load(),
                  deadline_timeouts.load(), unexpected.load(),
                  static_cast<long long>(waited_ms.load()),
                  static_cast<long long>(published_ms.load()));
    const bool window = waited_ms.load() >= 50 && waited_ms.load() < 250 &&
                        published_ms.load() >= 0 && published_ms.load() < 250;
    required("S1-typed-publication-state",
             ran && graph.error() == GraphError::None && wrong_reads.load() == 0 &&
                 probes_false.load() == 2 && probes_true.load() == 2 &&
                 wrong_probes.load() == 0 && deadline_timeouts.load() == 1 &&
                 unexpected.load() == 0 && window,
             detail);
}

} // namespace

int main(int argc, char** argv) {
    std::size_t workers = 1;
    if (argc > 1) workers = static_cast<std::size_t>(std::strtoul(argv[1], nullptr, 10));
    if (workers == 0 || workers > 16) {
        std::printf("usage: %s [workers 1..16]\n", argv[0]);
        return 2;
    }
    std::printf("INFO workers=%zu synthetic band-0 producer relation only; "
                "not a decoder integration\n",
                workers);
    rule_ordinal_hazard(workers);
    rule_typed_band0(workers);
    rule_typed_publication_state(workers);
    rule_typed_undeclared(workers);
    std::printf("SUMMARY %d rule(s) hold, %d broken\n", holds, failures);
    if (failures) {
        std::printf("SCHEDULER-BAND0 FAIL\n");
        return 1;
    }
    std::printf("SCHEDULER-BAND0 PASS\n");
    return 0;
}
