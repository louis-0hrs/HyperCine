// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "hypercine/filmscan3.h"
#include "hypercine/wavelet.h"
#include "scoped_launch.h"
#include "filmscan3_backend.h"
#include "filmscan3_stride_source.h"
#include <atomic>
#include <cstdint>
#include <stdexcept>
#include <iostream>
#include <string>
#include <vector>
using namespace hypercine::standalone;
namespace {
void Require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}
struct Arm {
    detail::LaunchSite site;
    explicit Arm(detail::LaunchSite s, int after = 1) : site(s) { detail::ArmLaunchFault(s, after); }
    ~Arm() { detail::LaunchFaultSlot(site).store(0, std::memory_order_relaxed); }
};
void GuardJoinsBeforeRelease() {
    std::atomic<int> ran{0};
    bool caught = false;
    try {
        Arm arm(detail::LaunchSite::DensePack);
        detail::LaunchJoin(detail::LaunchSite::DensePack, 4, [&](unsigned) { ran.fetch_add(1); });
    } catch (const detail::LaunchFailure&) {
        caught = true;
    }
    Require(caught, "launch fault did not throw");
    Require(ran.load() == 0, "worker ran before the launch was released");
}
void UnavailableNeonRefuses() {
    // The stub never forms a strip pointer. Its contract is NOT_SUPPORTED for
    // every argument, including null, rather than the validating NEON kernel.
    int16_t dummy = 7;
    Require(HyperCine_ForwardHorizontal26_NEON(nullptr, 1920, 512, 1920, &dummy, 960, &dummy, 960)
                == HYPERCINE_STATUS_NOT_SUPPORTED,
            "unavailable horizontal NEON did not refuse");
    Require(HyperCine_ForwardVertical26_NEON(&dummy, 960, 1536, 960, nullptr, 960, &dummy, 960)
                == HYPERCINE_STATUS_NOT_SUPPORTED,
            "unavailable vertical NEON did not refuse");
}
void HorizontalRejectsBeforePointers() {
    const int width = 1920;
    const int height = 512;
    const int half = width / 2;
    int16_t dummy = 7;
    Require(HyperCine_ForwardHorizontal26_NEON(nullptr, width, height, width, &dummy, half, &dummy, half)
                == HYPERCINE_STATUS_INVALID_ARGUMENT,
            "null source accepted");
    Require(HyperCine_ForwardHorizontal26_NEON(&dummy, width, height, width, nullptr, half, &dummy, half)
                == HYPERCINE_STATUS_INVALID_ARGUMENT,
            "null lowpass accepted");
    Require(HyperCine_ForwardHorizontal26_NEON(&dummy, width, height, width, &dummy, half, nullptr, half)
                == HYPERCINE_STATUS_INVALID_ARGUMENT,
            "null highpass accepted");
    Require(HyperCine_ForwardHorizontal26_NEON(&dummy, width + 1, height, width + 1, &dummy, half, &dummy, half)
                == HYPERCINE_STATUS_INVALID_ARGUMENT,
            "odd width accepted");
    Require(HyperCine_ForwardHorizontal26_NEON(&dummy, width, 0, width, &dummy, half, &dummy, half)
                == HYPERCINE_STATUS_INVALID_ARGUMENT,
            "zero height accepted");
    Require(HyperCine_ForwardHorizontal26_NEON(&dummy, width, height, width - 1, &dummy, half, &dummy, half)
                == HYPERCINE_STATUS_INVALID_ARGUMENT,
            "short source stride accepted");
    Require(HyperCine_ForwardHorizontal26_NEON(&dummy, width, height, width, &dummy, half - 1, &dummy, half)
                == HYPERCINE_STATUS_INVALID_ARGUMENT,
            "short lowpass stride accepted");
}
void Fill(std::vector<int16_t>& plane, int seed) {
    for (std::size_t i = 0; i < plane.size(); ++i)
        plane[i] = static_cast<int16_t>((static_cast<int>(i) * seed) % 20001 - 10000);
}
void HorizontalLaunchLeavesBuffers() {
    const int width = 1920;
    const int height = 512;
    const int stride = width + 8;
    const int out_stride = width / 2 + 8;
    std::vector<int16_t> src(static_cast<std::size_t>(stride) * height);
    std::vector<int16_t> low(static_cast<std::size_t>(out_stride) * height, 0x5a5a);
    std::vector<int16_t> high(low.size(), static_cast<int16_t>(0xa5a5));
    Fill(src, 17);
    const auto low_before = low;
    const auto high_before = high;
    {
        Arm arm(detail::LaunchSite::HorizontalNeon);
        const auto status = HyperCine_ForwardHorizontal26_NEON(
            src.data(), width, height, stride, low.data(), out_stride, high.data(), out_stride);
        Require(status == HYPERCINE_STATUS_OUT_OF_MEMORY, "horizontal launch fault was not a resource refusal");
    }
    Require(low == low_before && high == high_before, "horizontal launch fault wrote an output");
    detail::HorizontalNeonScratchFault().store(7, std::memory_order_relaxed);
    const auto scratch_fault = HyperCine_ForwardHorizontal26_NEON(
        src.data(), width, height, stride, low.data(), out_stride, high.data(), out_stride);
    detail::HorizontalNeonScratchFault().store(0, std::memory_order_relaxed);
    Require(scratch_fault == HYPERCINE_STATUS_OUT_OF_MEMORY, "late NEON scratch fault did not refuse");
    Require(low == low_before && high == high_before, "late NEON scratch fault wrote output or padding");
    Require(HyperCine_ForwardHorizontal26_NEON(src.data(), width, height, stride, low.data(), out_stride, high.data(), out_stride)
                == HYPERCINE_STATUS_SUCCESS,
            "horizontal retry failed");
    std::vector<int16_t> low_cpu = low_before, high_cpu = high_before;
    Require(HyperCine_ForwardHorizontal26_CPU(src.data(), width, height, stride, low_cpu.data(), out_stride, high_cpu.data(), out_stride)
                == HYPERCINE_STATUS_SUCCESS,
            "horizontal scalar failed");
    Require(low == low_cpu && high == high_cpu, "horizontal retry diverged from scalar");
}
void VerticalLaunchLeavesBuffers() {
    const int width = 960;
    const int height = 1536;
    std::vector<int16_t> src(static_cast<std::size_t>(width) * height);
    std::vector<int16_t> low(static_cast<std::size_t>(width) * (height / 2), 0x5a5a);
    std::vector<int16_t> high(low.size(), static_cast<int16_t>(0xa5a5));
    Fill(src, 29);
    const auto low_before = low;
    const auto high_before = high;
    {
        Arm arm(detail::LaunchSite::VerticalNeon);
        const auto status = HyperCine_ForwardVertical26_NEON(
            src.data(), width, height, width, low.data(), width, high.data(), width);
        Require(status == HYPERCINE_STATUS_OUT_OF_MEMORY, "vertical launch fault was not a resource refusal");
    }
    Require(low == low_before && high == high_before, "vertical launch fault wrote an output");
    Require(HyperCine_ForwardVertical26_NEON(src.data(), width, height, width, low.data(), width, high.data(), width)
                == HYPERCINE_STATUS_SUCCESS,
            "vertical retry failed");
    std::vector<int16_t> low_cpu(low.size()), high_cpu(high.size());
    Require(HyperCine_ForwardVertical26_CPU(src.data(), width, height, width, low_cpu.data(), width, high_cpu.data(), width)
                == HYPERCINE_STATUS_SUCCESS,
            "vertical scalar failed");
    Require(low == low_cpu && high == high_cpu, "vertical retry diverged from scalar");
}
FilmScan3Geometry Hd() {
    FilmScan3Geometry geom;
    geom.width = 1920;
    geom.height = 1080;
    return geom;
}
std::vector<uint8_t> NoiseFrame(FilmScan3Geometry geom, int frame) {
    std::vector<uint8_t> input(static_cast<std::size_t>(geom.width) * geom.height * 4);
    reference_fixture::GeneratePhase3AFrame(
        geom.width, geom.height, frame, reference_fixture::Phase3APattern::DeterministicNoise,
        input.data(), geom.width * 4, 0x1337beef);
    return input;
}
void EncoderFaultDoesNotAdvance() {
    const auto geom = Hd();
    const auto input = NoiseFrame(geom, 0);
    FilmScan3Encoder enc{geom};
    enc.SetSessionQuality(hypercine::EncodingQuality::FilmScan1);
    enc.SetCoefficientHashing(false);
    bool caught = false;
    try {
        Arm arm(detail::LaunchSite::DensePack);
        enc.Encode(input.data(), input.size(), static_cast<std::size_t>(geom.width) * 4);
    } catch (const detail::LaunchFailure&) {
        caught = true;
    }
    Require(caught, "encoder did not refuse the injected launch failure");
    Require(enc.state().frame_index == 0, "failed encode advanced the frame index");
    Require(enc.state().previous_sample_bytes == 0, "failed encode stored a sample size");
    Require(detail::FrontendAccess::DiagnosticSerial(enc) == 1, "failed encode stamped a diagnostic serial");
    Require(detail::FrontendAccess::HashSession(enc) == 0, "failed encode minted a hash session");
    enc.SetSessionQuality(hypercine::EncodingQuality::Low);
}
void SameState(const FilmScan3State& a, const FilmScan3State& b, const char* what) {
    Require(a.frame_index == b.frame_index && a.fs_rate_limiter == b.fs_rate_limiter &&
                a.previous_sample_bytes == b.previous_sample_bytes && a.fs_overbitrate == b.fs_overbitrate,
            what);
}
// A host model of the two-slot input protocol. One-slot capacity refuses a
// submission while its completed wavelet is still borrowed.
struct BorrowSlots final : detail::Frontend {
    explicit BorrowSlots(FilmScan3Geometry g = {128, 24}) : geometry(g) {}
    FilmScan3Geometry Geometry() const noexcept override { return geometry; }
    std::string DeviceName() const override { return "borrow slot model"; }
    Planes Convert(const uint8_t*, std::size_t, int, int, std::size_t) override {
        throw std::logic_error("unexpected slot conversion");
    }
    WaveletLevel Forward(const Plane&, int) override { throw std::logic_error("unexpected slot transform"); }
    bool OverlapsNextFrame() const noexcept override { return true; }
    void ReleaseBorrowedFrame() noexcept override { held = -1; }
    void AbandonTransform() noexcept override { pending = held = staged_slot = -1; }
    void BeginInputStage(const uint8_t* data, std::size_t bytes, int w, int h, std::size_t stride) override {
        Require(staged_slot < 0, "overwriting staged input");
        detail::ValidateFilmScan3Input(data, bytes, w, h, stride);
        const int slot = pending >= 0 ? held : PickSlot();
        Require(slot >= 0 && slot != pending, "staging into the in-flight slot");
        if (slot == held && strides[slot] != stride)
            throw std::invalid_argument("staged frame geometry changed while borrowed");
        strides[slot] = stride;
        staged_input.assign(data, data + stride * (h - 1) + static_cast<std::size_t>(w) * 4);
        staged_slot = slot;
        overlapping_stages += pending >= 0;
    }
    void SubmitTransform(const uint8_t* data, std::size_t bytes, int w, int h,
                         std::size_t stride, bool audit) override {
        Require(pending == -1, "two transforms in flight");
        const int slot = PickSlot();
        if (slot >= capacity) throw std::length_error("one-slot budget refuses overlap");
        if (staged_slot >= 0) {
            Require(staged_slot == slot && strides[slot] == stride, "staged input did not match submit");
            data = staged_input.data();
            bytes = staged_input.size();
        }
        strides[slot] = stride;
        submitted.push_back(slot);
        frames[slot] = cpu->Transform(data, bytes, w, h, stride, audit);
        pending = slot;
        staged_slot = -1;
    }
    detail::FrontendFrame CompleteTransform() override {
        Require(pending >= 0, "complete without submit");
        held = pending;
        pending = -1;
        return std::move(frames[held]);
    }
    detail::FrontendFrame Transform(const uint8_t* data, std::size_t bytes, int w, int h,
                                    std::size_t stride, bool audit) override {
        SubmitTransform(data, bytes, w, h, stride, audit);
        return CompleteTransform();
    }
    int PickSlot() const { return held == 0 ? 1 : 0; }
    FilmScan3Geometry geometry;
    int capacity = 1, pending = -1, held = -1, staged_slot = -1;
    std::size_t strides[2]{};
    AlignedVector<uint8_t> staged_input;
    unsigned overlapping_stages = 0;
    std::vector<int> submitted;
    detail::FrontendFrame frames[2];
    const std::shared_ptr<detail::Frontend> cpu = detail::CpuFrontend(Geometry(), WaveletIsa::Scalar,
                                                                      detail::Cg709Isa::Scalar);
};
struct SlotSource {
    const std::vector<uint8_t>* data;
    int remaining;
    static bool Pull(void* context, const uint8_t*& ptr, std::size_t& bytes, std::size_t& stride) {
        auto& self = *static_cast<SlotSource*>(context);
        if (self.remaining == 0) return false;
        --self.remaining;
        ptr = self.data->data(); bytes = self.data->size(); stride = 128 * 4;
        ++self.data;
        return true;
    }
};
void SameFrame(const FilmScan3Frame& a, const FilmScan3Frame& b) {
    Require(a.sample == b.sample && a.tables.quant == b.tables.quant && a.tables.scale == b.tables.scale &&
                FilmScan3FullCoefficientHashesEqual(a, b), "slot packet, tables or hashes diverged");
    SameState(a.state, b.state, "slot frame state diverged");
}
void CompletedAndLiveBorrows() {
    const FilmScan3Geometry geom{128, 24};
    const std::vector<uint8_t> in[]{NoiseFrame(geom, 0), NoiseFrame(geom, 1)};
    auto sequence = [&](FilmScan3Encoder& enc, int start, int count) {
        SlotSource source{in + start, count};
        return enc.EncodeSequence(SlotSource::Pull, &source);
    };
    for (bool first_sequence : {false, true}) for (bool reset : {false, true}) {
        auto slots = std::make_shared<BorrowSlots>();
        FilmScan3Encoder enc;
        detail::FrontendAccess::Use(enc, slots);
        FilmScan3Encoder serial{geom, WaveletIsa::Scalar};
        const auto first = first_sequence ? sequence(enc, 0, 1).at(0)
                                          : enc.Encode(in[0].data(), in[0].size(), 128 * 4);
        SameFrame(first, serial.Encode(in[0].data(), in[0].size(), 128 * 4));
        if (reset) { enc.Reset(); serial.Reset(); }
        SameFrame(sequence(enc, 1, 1).at(0), serial.Encode(in[1].data(), in[1].size(), 128 * 4));
        Require(slots->submitted == std::vector<int>{0, 0}, "completed borrow retained across serial calls");
    }
    auto slots = std::make_shared<BorrowSlots>();
    FilmScan3Encoder enc;
    detail::FrontendAccess::Use(enc, slots);
    const auto before = enc.state();
    bool refused = false;
    try { sequence(enc, 0, 2); } catch (const std::length_error&) { refused = true; }
    Require(refused && slots->submitted == std::vector<int>{0}, "one slot did not refuse live overlap");
    Require(slots->held == -1 && slots->pending == -1 && slots->staged_slot == -1, "refused overlap did not drain");
    SameState(enc.state(), before, "refused overlap advanced state");
    slots->capacity = 2;
    slots->submitted.clear();
    const auto retry = sequence(enc, 0, 2);
    Require(retry.size() == 2 && slots->submitted == std::vector<int>{0, 1}, "retry did not use both slots");
    FilmScan3Encoder serial{geom, WaveletIsa::Scalar};
    for (unsigned i = 0; i < 2; ++i)
        SameFrame(retry[i], serial.Encode(in[i].data(), in[i].size(), 128 * 4));
    SameState(enc.state(), serial.state(), "overlap retry session state diverged");
    std::cout << "PASS borrow: 4/4 serial 0->0; one-slot overlap refused; retry 0->1\n";
}

void MixedStrideSlots() {
    const auto geom = Hd();
    unsigned packets = 0, compatible_stages = 0;
    auto compare = [&](FilmScan3Encoder& overlap, FilmScan3Encoder& serial, const BorrowSlots& slots,
                       std::string_view pitches, int first) {
        const unsigned before = slots.overlapping_stages;
        stride_test::Source source(geom, pitches, first);
        const auto actual = overlap.EncodeSequence(stride_test::Source::Pull, &source);
        Require(actual.size() == pitches.size(), "mixed-stride sequence lost a frame");
        stride_test::Source reference(geom, pitches, first);
        const uint8_t* data;
        std::size_t bytes, stride;
        unsigned expected_stages = 0;
        for (std::size_t i = 0; i < actual.size(); ++i) {
            Require(stride_test::Source::Pull(&reference, data, bytes, stride), "missing serial input");
            SameFrame(actual[i], serial.Encode(data, bytes, stride));
            ++packets;
            expected_stages += i >= 2 && pitches[i] == pitches[i - 2];
        }
        Require(slots.overlapping_stages - before == expected_stages, "mixed-stride overlap decision diverged");
        compatible_stages += expected_stages;
        SameState(overlap.state(), serial.state(), "mixed-stride session state diverged");
    };
    for (unsigned mask = 0; mask < 16; ++mask) {
        std::string pitches(4, 'A');
        for (unsigned i = 0; i < 4; ++i) if (mask & (1u << i)) pitches[i] = 'B';
        auto slots = std::make_shared<BorrowSlots>(geom);
        slots->capacity = 2;
        FilmScan3Encoder overlap, serial;
        detail::FrontendAccess::Use(overlap, slots);
        detail::FrontendAccess::Use(serial, slots->cpu);
        compare(overlap, serial, *slots, pitches, 0);
    }
    for (bool reset : {false, true}) {
        auto slots = std::make_shared<BorrowSlots>(geom);
        slots->capacity = 2;
        FilmScan3Encoder overlap, serial;
        detail::FrontendAccess::Use(overlap, slots);
        detail::FrontendAccess::Use(serial, slots->cpu);
        compare(overlap, serial, *slots, "AA", 0);
        if (reset) { overlap.Reset(); serial.Reset(); }
        compare(overlap, serial, *slots, "BB", 2);
        Require(slots->submitted == std::vector<int>{0, 1, 0, 1}, "mixed-stride reuse lost slot order");
    }
    Require(packets == 72 && compatible_stages == 16, "mixed-stride host coverage drift");
    std::cout << "PASS mixed stride: " << packets << "/72 host packets, " << compatible_stages
              << " compatible overlaps, 16 permutations and 2 reused sessions\n";
}

// Derive the two signed rounding rules independently, then run only the
// scalar filters as the reference. Include horizontal and lowpass tails.
WaveletLevel PrescaleReference(const Plane& in) {
    auto round = [](int v) {
        const int n = v + 3;
        return static_cast<int16_t>(n / 4 - (n % 4 < 0));
    };
    const int w = in.width / 2, h = in.height;
    Plane scaled(in.width, h), low(w, h), high(w, h);
    for (int y = 0; y < h; ++y) for (int x = 0; x < in.width; ++x)
        scaled.pixels[y * scaled.stride + x] = round(in.pixels[y * in.stride + x]);
    Require(HyperCine_ForwardHorizontal26_CPU(scaled.pixels.data(), in.width, h, scaled.stride,
                low.pixels.data(), low.stride, high.pixels.data(), high.stride) == HYPERCINE_STATUS_SUCCESS,
            "reference prescale horizontal failed");
    for (int y = 0; y < h; ++y) for (int x = 0; x < w; ++x)
        low.pixels[y * low.stride + x] = round(in.pixels[y * in.stride + 2*x] + in.pixels[y * in.stride + 2*x+1]);
    WaveletLevel out{{Plane(w,h/2), Plane(w,h/2), Plane(w,h/2), Plane(w,h/2)}};
    for (int pair = 0; pair < 2; ++pair) {
        const auto& src = pair ? high : low;
        auto& a = out.bands[pair]; auto& b = out.bands[pair+2];
        Require(HyperCine_ForwardVertical26_CPU(src.pixels.data(), w, h, src.stride,
                    a.pixels.data(), a.stride, b.pixels.data(), b.stride) == HYPERCINE_STATUS_SUCCESS,
                "reference prescale vertical failed");
    }
    return out;
}
void PrescaleDispatchAndTails() {
    struct RestoreSwitch {
        bool prior = HyperCine_IsNEONWaveletEnabled();
        ~RestoreSwitch() { HyperCine_SetNEONWaveletEnabled(prior); }
    } restore;
    const bool native = HyperCine_IsNEONWaveletAvailable();
    unsigned cases = 0, neon_entries = 0;
    for (int width : {6, 8, 10, 14, 16, 18, 30, 32, 34, 62, 64, 66}) {
        Plane in(width, 10);
        constexpr int16_t signed_edges[] = {-32768, 32767, -32767, 32766, -9, -8, -7, -6, -5, -4, -3, -2, -1, 0, 1, 2, 3, 4};
        for (int y = 0; y < in.height; ++y) for (int x = 0; x < width; ++x)
            in.pixels[y * in.stride + x] = signed_edges[(5*x + 7*y) % 18];
        const auto reference = PrescaleReference(in);
        for (int enabled : {0, 1}) {
            HyperCine_SetNEONWaveletEnabled(enabled);
            for (auto isa : {WaveletIsa::Scalar, WaveletIsa::Neon, WaveletIsa::Auto}) {
                if (isa == WaveletIsa::Neon && !native) continue;
                const bool vector = native && (isa == WaveletIsa::Neon || (isa == WaveletIsa::Auto && enabled));
                const auto before = detail::WaveletDispatchSnapshot();
                const auto actual = ForwardLevel(in, 2, isa);
                const auto after = detail::WaveletDispatchSnapshot();
                Require(after.neon - before.neon == (vector ? 3u : 0u) &&
                            after.scalar - before.scalar == (vector ? 0u : 3u), "wrong prescale kernel dispatch");
                for (int b = 0; b < 4; ++b)
                    Require(actual.bands[b].pixels == reference.bands[b].pixels, "signed prescale or tail mismatch");
                ++cases;
                neon_entries += static_cast<unsigned>(after.neon - before.neon);
            }
        }
    }
    std::cout << "PASS prescale-2: " << cases << " cases over 12 widths; " << neon_entries << " NEON dispatches\n";
}

void PrescaleWorkerFallback() {
    const int width = 1930; // qualifies for horizontal workers; both prescale loops have tails
    Plane in(width, 512);
    for (std::size_t i = 0; i < in.pixels.size(); ++i)
        in.pixels[i] = static_cast<int16_t>(int(i * 29 % 65536) - 32768);
    const auto reference = PrescaleReference(in);
    struct RestoreSwitch {
        bool prior = HyperCine_IsNEONWaveletEnabled();
        ~RestoreSwitch() { HyperCine_SetNEONWaveletEnabled(prior); }
    } restore;
    HyperCine_SetNEONWaveletEnabled(true);
    bool refused = false;
    try {
        Arm arm(detail::LaunchSite::HorizontalNeon);
        ForwardLevel(in, 2, WaveletIsa::Neon);
    } catch (const std::runtime_error&) { refused = true; }
    Require(refused, "explicit prescale NEON did not enter the guarded worker dispatch");
    const auto before = detail::WaveletDispatchSnapshot();
    {
        Arm arm(detail::LaunchSite::HorizontalNeon);
        const auto fallback = ForwardLevel(in, 2, WaveletIsa::Auto);
        for (int b = 0; b < 4; ++b)
            Require(fallback.bands[b].pixels == reference.bands[b].pixels, "Auto prescale fallback diverged");
    }
    const auto after = detail::WaveletDispatchSnapshot();
    Require(after.scalar - before.scalar == 1 && after.neon - before.neon == 2,
            "Auto did not fall back only on the failed prescale worker dispatch");
    const auto retry = ForwardLevel(in, 2, WaveletIsa::Neon);
    const auto end = detail::WaveletDispatchSnapshot();
    Require(end.neon - after.neon == 3 && end.scalar == after.scalar, "NEON retry dispatched the wrong kernels");
    for (int b = 0; b < 4; ++b)
        Require(retry.bands[b].pixels == reference.bands[b].pixels, "NEON prescale worker retry diverged");
    std::cout << "PASS prescale worker: explicit refusal; Auto 1 scalar+2 NEON; retry 3 NEON\n";
}

void EncoderRetryMatchesClean() {
    const auto geom = Hd();
    const auto input = NoiseFrame(geom, 3);
    const auto stride = static_cast<std::size_t>(geom.width) * 4;
    FilmScan3Encoder retry{geom};
    retry.SetSessionQuality(hypercine::EncodingQuality::FilmScan1);
    retry.SetCoefficientHashing(true);
    try {
        Arm arm(detail::LaunchSite::DensePack);
        retry.Encode(input.data(), input.size(), stride);
        throw std::runtime_error("armed encoder returned a packet");
    } catch (const detail::LaunchFailure&) {
    }
    const auto again = retry.Encode(input.data(), input.size(), stride);
    FilmScan3Encoder clean{geom};
    clean.SetSessionQuality(hypercine::EncodingQuality::FilmScan1);
    clean.SetCoefficientHashing(true);
    const auto expected = clean.Encode(input.data(), input.size(), stride);
    Require(again.sample == expected.sample, "retry packet diverged from a clean session");
    SameState(again.state, expected.state, "retry frame state diverged");
    SameState(retry.state(), clean.state(), "retry session state diverged");
    Require(FilmScan3FullCoefficientHashesEqual(again, expected), "retry coefficient hashes diverged");
}
void Cg709CompositionMatches() {
    FilmScan3Geometry geom;
    geom.width = 3840;
    geom.height = 2160;
    const auto stride = static_cast<std::size_t>(geom.width) * 4;
    std::vector<uint8_t> input(stride * geom.height);
    const reference_fixture::Phase3APattern patterns[] = {
        reference_fixture::Phase3APattern::FlatMidGray,
        reference_fixture::Phase3APattern::HorizontalGradient,
        reference_fixture::Phase3APattern::DeterministicNoise
    };
    for (const auto pattern : patterns) {
        FilmScan3Encoder scalar{geom};
        FilmScan3Encoder neon{geom};
        scalar.SetSessionQuality(hypercine::EncodingQuality::FilmScan1);
        neon.SetSessionQuality(hypercine::EncodingQuality::FilmScan1);
        scalar.SetCoefficientHashing(true);
        neon.SetCoefficientHashing(true);
        detail::FrontendAccess::Use(scalar, detail::CpuFrontend(geom, WaveletIsa::Neon, detail::Cg709Isa::Scalar));
        detail::FrontendAccess::Use(neon, detail::CpuFrontend(geom, WaveletIsa::Neon, detail::Cg709Isa::Neon));
        for (int frame = 0; frame < 2; ++frame) {
            reference_fixture::GeneratePhase3AFrame(
                geom.width, geom.height, frame, pattern, input.data(), static_cast<int>(stride), 0x1337beef);
            const auto a = scalar.Encode(input.data(), input.size(), stride);
            const auto b = neon.Encode(input.data(), input.size(), stride);
            Require(a.sample == b.sample, "CG709 NEON packet diverged from scalar");
            SameState(a.state, b.state, "CG709 NEON frame state diverged");
            Require(a.tables.quant == b.tables.quant && a.tables.scale == b.tables.scale, "CG709 tables diverged");
            Require(FilmScan3FullCoefficientHashesEqual(a, b), "CG709 per-band hashes diverged");
        }
        SameState(scalar.state(), neon.state(), "CG709 session state diverged");
    }
}
}
void DefaultColorMatchesExplicitScalar() {
    // The ordinary constructor is the Apple default: CG709 NEON there, scalar
    // everywhere else. The other session is the same wavelet policy with the
    // color conversion forced to scalar. Packets, rate state and full
    // coefficient hashes have to match for every session quality, not only
    // FilmScan 1. Geometry is validated in the constructor, before any
    // pyramid or retained highpass payload exists.
#if defined(__APPLE__) && defined(__ARM_NEON)
    Require(detail::DefaultCpuCg709() == detail::Cg709Isa::Neon,
            "Apple default CG709 is not NEON");
#else
    Require(detail::DefaultCpuCg709() == detail::Cg709Isa::Scalar,
            "non-Apple default CG709 is not scalar");
#endif
    FilmScan3Geometry geom;
    geom.width = 1920;
    geom.height = 1080;
    const auto stride = static_cast<std::size_t>(geom.width) * 4;
    std::vector<uint8_t> input(stride * geom.height);
    const hypercine::EncodingQuality qualities[] = {
        hypercine::EncodingQuality::Low, hypercine::EncodingQuality::Medium,
        hypercine::EncodingQuality::High, hypercine::EncodingQuality::FilmScan1,
        hypercine::EncodingQuality::FilmScan2, hypercine::EncodingQuality::FilmScan3};
    for (const auto quality : qualities) {
        FilmScan3Encoder ordinary{geom};
        FilmScan3Encoder scalar{geom};
        ordinary.SetSessionQuality(quality);
        scalar.SetSessionQuality(quality);
        ordinary.SetCoefficientHashing(true);
        scalar.SetCoefficientHashing(true);
        detail::FrontendAccess::Use(
            scalar, detail::CpuFrontend(geom, WaveletIsa::Auto, detail::Cg709Isa::Scalar));
        for (int frame = 0; frame < 3; ++frame) {
            reference_fixture::GeneratePhase3AFrame(
                geom.width, geom.height, frame, reference_fixture::Phase3APattern::DeterministicNoise,
                input.data(), static_cast<int>(stride), 0x1337beef);
            const auto a = ordinary.Encode(input.data(), input.size(), stride);
            const auto b = scalar.Encode(input.data(), input.size(), stride);
            Require(a.sample == b.sample, "default CG709 packet diverged from explicit scalar");
            SameState(a.state, b.state, "default CG709 frame state diverged");
            Require(a.tables.quant == b.tables.quant && a.tables.scale == b.tables.scale,
                    "default CG709 tables diverged");
            Require(a.coefficient_hash == FilmScan3CoefficientHash::Full &&
                        FilmScan3FullCoefficientHashesEqual(a, b),
                    "default CG709 hashes diverged");
        }
        SameState(ordinary.state(), scalar.state(), "default CG709 session state diverged");
    }
    bool budget = false;
    try {
        FilmScan3Encoder refused{FilmScan3Geometry{12288, 8040}};
    } catch (const std::length_error&) {
        budget = true;
    }
    Require(budget, "12K encoder constructor did not refuse on the pixel budget");
    bool format = false;
    try {
        FilmScan3Encoder refused{FilmScan3Geometry{17520, 8040}};
    } catch (const std::invalid_argument&) {
        format = true;
    }
    Require(format, "17K encoder constructor did not refuse the unaligned width");
}
void Cg709RequestMatchesBuild() {
    FilmScan3Geometry probe;
    probe.width = 128;
    probe.height = 24;
    bool neon_color = false;
    try {
        neon_color = detail::CpuFrontend(probe, WaveletIsa::Auto, detail::Cg709Isa::Neon) != nullptr;
    } catch (const std::runtime_error&) {
        neon_color = false;
    }
    if (!neon_color) {
        Require(detail::DefaultCpuCg709() == detail::Cg709Isa::Scalar,
                "non-NEON CG709 default is not scalar");
        return;
    }
    Cg709CompositionMatches();
}
int main() {
    try {
        GuardJoinsBeforeRelease();
        if (HyperCine_IsNEONWaveletAvailable()) {
            HorizontalRejectsBeforePointers();
            HorizontalLaunchLeavesBuffers();
            VerticalLaunchLeavesBuffers();
            PrescaleWorkerFallback();
            std::cout << "PASS NEON launch and 7th-strip scratch refusal: no output writes; exact retry\n";
        } else {
            UnavailableNeonRefuses();
        }
        PrescaleDispatchAndTails();
        CompletedAndLiveBorrows();
        MixedStrideSlots();
        EncoderFaultDoesNotAdvance();
        EncoderRetryMatchesClean();
        Cg709RequestMatchesBuild();
        DefaultColorMatchesExplicitScalar();
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
    std::cout << "PASS\n";
    return 0;
}
