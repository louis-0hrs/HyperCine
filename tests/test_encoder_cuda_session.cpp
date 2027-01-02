// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #259, implementation step 2: the existing internal CUDA FilmScan3
// frontend bound to the same capability-gated detail::EncoderSession that already
// carries CPU scalar and Metal.
//
// This is a bounded experimental internal session backend. It is not a public
// backend enum, a product selector, a CUDA product qualification, an original-SDK
// reference comparison or a conformance claim. The sole FilmScan3 writer and the
// pinned 30/1 timecode behaviour are untouched.
//
// The check is a real GPU run: the session must select the CUDA identity, dispatch
// real spatial kernels, and produce the complete packet, quantization/scale tables,
// rate state and 30 coefficient hashes that an independent explicit-scalar session
// produces from the same input. A CUDA frontend that quietly became CPU would be
// caught both by the dispatch counter and by the identity assertions.
#include "../src/core/encoder_backend_selection.h"
#include "../src/cuda/filmscan3_cuda_stats.h"
#include <cuda_runtime.h>
#include <algorithm>
#include <fstream>
#include <future>
#include <iostream>
#include <limits>
#include <set>
#include <string>
#include <string_view>
#include <stdexcept>
#include <utility>
#include <vector>

using namespace hypercine::standalone;
using namespace hypercine::standalone::detail;
using hypercine::EncodingQuality;

namespace {
constexpr EncodingQuality kProfiles[] = {EncodingQuality::Low, EncodingQuality::Medium,
    EncodingQuality::High, EncodingQuality::FilmScan1, EncodingQuality::FilmScan2,
    EncodingQuality::FilmScan3};
constexpr std::uint64_t kDiagnosticSerialMask = 0xffffffu;
constexpr std::uint64_t kDiagnosticIdentityMask = 0xffffffffffffull;

void Require(bool value, const char* message) { if (!value) throw std::runtime_error(message); }

EncoderSessionConfig Config(int w, int h, bool hashes = true) {
    EncoderSessionConfig c;
    c.width = w; c.height = h; c.backend = SessionBackend::Cuda;
    // Padded storage is deliberate: the session must accept a caller stride above
    // the row and still validate the real pointer/extent on every frame.
    c.input_stride_bytes = static_cast<std::size_t>(w) * 4 + 64;
    c.input_bytes = c.input_stride_bytes * h;
    c.max_sample_bytes = 8u * static_cast<std::size_t>(w) * h + 16384u;
    c.diagnostic = hashes ? DiagnosticMode::CoefficientFnv64 : DiagnosticMode::None;
    return c;
}

void Fill(AlignedVector<std::uint8_t>& input, const EncoderSessionConfig& c, unsigned f) {
    for (int y = 0; y < c.height; ++y)
        for (int x = 0; x < c.width; ++x) {
            auto* p = input.data() + y * static_cast<std::size_t>(c.input_stride_bytes) + 4 * x;
            p[0] = static_cast<std::uint8_t>(x + f * 17);
            p[1] = static_cast<std::uint8_t>(y + f * 31);
            p[2] = static_cast<std::uint8_t>((x ^ y) + f * 7);
            p[3] = 255;
        }
}

bool ValidDiagnosticOffStamps(const FilmScan3Frame& frame) {
    if (frame.coefficient_hash != FilmScan3CoefficientHash::DiagnosticOff) return false;
    const auto identity = frame.coefficient_fnv64.front() & kDiagnosticIdentityMask;
    for (std::size_t slot = 0; slot < frame.coefficient_fnv64.size(); ++slot) {
        const auto stamp = frame.coefficient_fnv64[slot];
        if ((stamp >> 48) != (0xd100u | slot) || (stamp & kDiagnosticIdentityMask) != identity)
            return false;
    }
    return true;
}

void EqualState(const FilmScan3State& a, const FilmScan3State& b) {
    Require(a.frame_index == b.frame_index && a.fs_rate_limiter == b.fs_rate_limiter &&
            a.previous_sample_bytes == b.previous_sample_bytes &&
            a.fs_overbitrate == b.fs_overbitrate, "FilmScan3 frame/rate state differs");
}

// Compares everything the sole writer produces. The packet comparison alone would
// hide a table or rate-state difference that happens not to change bytes here.
void Equal(const FilmScan3Frame& a, const FilmScan3Frame& b, bool hashes) {
    Require(!a.sample.empty() && a.sample == b.sample, "unified CUDA session packet differs from scalar");
    Require(a.tables.quant == b.tables.quant && a.tables.scale == b.tables.scale,
            "unified CUDA session tables differ");
    EqualState(a.state, b.state);
    if (hashes) {
        Require(FilmScan3FullCoefficientHashesEqual(a, b), "30 coefficient hashes differ");
    } else {
        Require(b.coefficient_hash == FilmScan3CoefficientHash::Full, "scalar hashing disabled");
        Require(ValidDiagnosticOffStamps(a), "malformed DiagnosticOff coefficient stamps");
    }
}

void CheckDiagnosticOffComparator() {
    FilmScan3Frame full;
    full.sample = {1};
    full.coefficient_hash = FilmScan3CoefficientHash::Full;
    FilmScan3Frame valid = full;
    valid.coefficient_hash = FilmScan3CoefficientHash::DiagnosticOff;
    for (std::size_t slot = 0; slot < valid.coefficient_fnv64.size(); ++slot) {
        full.coefficient_fnv64[slot] = 0x100u + slot;
        valid.coefficient_fnv64[slot] = (std::uint64_t{0xd100u | slot} << 48) | 0x12000001u;
    }
    Equal(valid, full, false);
    const auto reject = [&](const FilmScan3Frame& malformed, const char* message) {
        try { Equal(malformed, full, false); } catch (const std::runtime_error&) { return; }
        throw std::runtime_error(message);
    };
    auto malformed = valid;
    malformed.coefficient_fnv64.fill(0);
    reject(malformed, "comparator accepted zero DiagnosticOff stamps");
    malformed.coefficient_fnv64 = full.coefficient_fnv64;
    reject(malformed, "comparator accepted full hashes relabelled DiagnosticOff");
    malformed = valid;
    malformed.coefficient_fnv64[12] = malformed.coefficient_fnv64[11];
    reject(malformed, "comparator accepted a duplicated DiagnosticOff slot");
    malformed = valid;
    malformed.coefficient_fnv64[12] ^= 1u;
    reject(malformed, "comparator accepted an inconsistent DiagnosticOff serial");
}

// Each frame was validated by Equal. Slot zero carries the session and serial
// for all 30 slots, and only the low 24 bits advance on each successful encode.
void RequireNextDiagnosticStamp(const FilmScan3Frame& previous, const FilmScan3Frame& current) {
    const auto before = previous.coefficient_fnv64.front();
    const auto after = current.coefficient_fnv64.front();
    Require((after >> 24) == (before >> 24), "DiagnosticOff session identity changed");
    Require((after & kDiagnosticSerialMask) == ((before + 1) & kDiagnosticSerialMask),
            "DiagnosticOff serial did not advance exactly once");
}

void Dispatch(std::uint64_t before, std::uint64_t after, const FilmScan3Frame& frame);

template <typename Encode>
void RequireCudaMidframeFailure(hypercine::standalone::detail::Frontend& frontend, Encode encode) {
    const auto before = CudaSpatialDispatchCount(frontend);
    ArmCudaMidframeFailureAfter(frontend, before + 1);
    bool injected = false;
    try { (void)encode(); }
    catch (const std::runtime_error& error) {
        const std::string_view message(error.what());
        injected = message.find("CUDA FilmScan3 mid-frame failure: ") == 0 &&
                   message.find(" code=") != std::string_view::npos;
    }
    ArmCudaMidframeFailureAfter(frontend, 0);
    Require(injected, "expected injected CUDA mid-frame allocation failure");
    Require(CudaSpatialDispatchCount(frontend) == before + 1,
            "injected CUDA failure did not follow one spatial launch");
}

bool CoversOverbitrateRecovery(const std::vector<int>& trace) {
    bool persisted = false;
    bool decayedWhilePositive = false;
    for (std::size_t i = 1; i < trace.size(); ++i) {
        const int previous = trace[i - 1];
        const int current = trace[i];
        if (current == 0) {
            if (persisted && decayedWhilePositive) return true;
            persisted = false;
            decayedWhilePositive = false;
        } else if (previous > 0 && current > 0) {
            persisted = true;
            decayedWhilePositive = decayedWhilePositive || current < previous;
        }
    }
    return false;
}

// Direct, measurement-only use of the shared writer. This does not widen the
// production session capability matrix, which still admits only FilmScan3.
void Profiles(int w, int h, unsigned frames) {
    for (const auto quality : kProfiles) {
        auto c = Config(w, h);
        c.quality = quality;
        const auto device = ProbeCudaEncoderDevice();
        const auto capability = CheckEncoderCapability(c, device);
        Require(capability.profile_admitted == (quality == EncodingQuality::FilmScan3),
                "CUDA profile admission changed");
        const FilmScan3Geometry geometry{w, h, static_cast<std::size_t>(c.max_sample_bytes)};
        auto frontend = CudaSessionFrontend(geometry);
        Require(frontend && frontend->Backend() == FrontendBackend::Cuda,
                "direct CUDA frontend unavailable");
        FilmScan3Encoder gpu(geometry, WaveletIsa::Scalar), cpu(geometry, WaveletIsa::Scalar);
        FrontendAccess::Use(gpu, frontend);
        gpu.SetSessionQuality(quality); cpu.SetSessionQuality(quality);
        AlignedVector<std::uint8_t> input(static_cast<std::size_t>(c.input_bytes), 0xa5);
        std::vector<int> overbitrateTrace{gpu.state().fs_overbitrate};
        for (unsigned f = 0; f < frames; ++f) {
            std::uint32_t rng = 0x1337beefu ^ (f * 0x9e3779b9u);
            for (int y = 0; y < h; ++y) for (int x = 0; x < w; ++x) {
                auto* p = input.data() + static_cast<std::size_t>(y) * c.input_stride_bytes + 4 * x;
                rng = rng * 1664525u + 1013904223u;
                p[0] = static_cast<std::uint8_t>(rng);
                p[1] = static_cast<std::uint8_t>(rng >> 8);
                p[2] = static_cast<std::uint8_t>(rng >> 16);
                p[3] = 255;
            }
            if (f >= 8 && frames > 4)
                for (int y = 0; y < h; ++y)
                    std::fill_n(input.data() + static_cast<std::size_t>(y) * c.input_stride_bytes,
                                static_cast<std::size_t>(w) * 4, 0);
            const auto before = CudaSpatialDispatchCount(*frontend);
            const auto actual = gpu.Encode(input.data(), input.size(), c.input_stride_bytes);
            const auto expected = cpu.Encode(input.data(), input.size(), c.input_stride_bytes);
            Equal(actual, expected, true);
            EqualState(gpu.state(), cpu.state());
            Dispatch(before, CudaSpatialDispatchCount(*frontend), actual);
            overbitrateTrace.push_back(gpu.state().fs_overbitrate);
        }
        // Consecutive positive samples establish persistence in this fixture.
        // The CPU boundary tests establish the 80–100% hysteresis behavior.
        if (frames > 4 && (quality == EncodingQuality::Low || quality == EncodingQuality::Medium || quality == EncodingQuality::High))
            Require(CoversOverbitrateRecovery(overbitrateTrace),
                    "overbitrate persistence, positive decay and return to zero not exercised");
        FilmScan3State changed = gpu.state();
        ++changed.fs_overbitrate;
        bool detected = false;
        try { EqualState(gpu.state(), changed); } catch (const std::runtime_error&) { detected = true; }
        Require(detected, "overbitrate mismatch escaped committed-state comparison");
        gpu.Reset(); cpu.Reset();
        EqualState(gpu.state(), FilmScan3State{});
        EqualState(cpu.state(), FilmScan3State{});
        std::cout << "PASS CUDA profile " << static_cast<int>(quality) << " geometry="
                  << w << 'x' << h << " frames=" << frames << '\n';
    }
}

void Dispatch(std::uint64_t before, std::uint64_t after, const FilmScan3Frame& frame) {
    // Three channels, two spatial levels each; the prescale-2 middle level stays on
    // the scalar CPU path by design and must not be counted as a CUDA launch.
    Require(after > before, "unified session did not execute real CUDA work");
    Require(after - before == 6u, "unexpected CUDA spatial launch count for one frame");
    Require(!frame.sample.empty(), "empty packet after real CUDA dispatch");
}

int CurrentDevice() {
    int ordinal = -1;
    Require(cudaGetDevice(&ordinal) == cudaSuccess && ordinal >= 0, "cannot query current CUDA device");
    return ordinal;
}

// Exercise the caller's device and, where available, a second physical
// device in the same process. Never rely on CUDA_VISIBLE_DEVICES renumbering.
void CheckDeviceBinding(bool require_two) {
    int count = 0;
    Require(cudaGetDeviceCount(&count) == cudaSuccess && count > 0, "CUDA device count");
    Require(!require_two || count >= 2, "two visible CUDA devices required");
    const int original = CurrentDevice();
    struct Restore {
        int ordinal;
        ~Restore() { cudaSetDevice(ordinal); }
    } restore{original};
    const int other = original == 0 ? 1 : 0;
    const auto c = Config(128, 24);
    AlignedVector<std::uint8_t> input(static_cast<std::size_t>(c.input_bytes), 0xa5);
    const int devices[] = {original, other};
    for (int i = 0; i < std::min(count, 2); ++i) {
        const int active = devices[i];
        Require(cudaSetDevice(active) == cudaSuccess && CurrentDevice() == active, "select CUDA device");
        cudaDeviceProp properties{};
        Require(cudaGetDeviceProperties(&properties, active) == cudaSuccess, "CUDA device properties");
        const auto facts = ProbeCudaEncoderDevice();
        EncoderSession session(c, facts);
        const auto frontend = session.selection().frontend;
        Require(frontend && frontend->Backend() == FrontendBackend::Cuda, "expected CUDA frontend");
        std::cout << "CUDA device " << active << " expected=" << properties.name
                  << " memory=" << properties.totalGlobalMem << " frontend=" << frontend->DeviceName()
                  << " probed=" << facts.cuda_total_global_memory_bytes << '\n';
        Require(CurrentDevice() == active && facts.cuda_hardware_observed && facts.cuda_available &&
                facts.cuda_device_ordinal == active && facts.cuda_total_global_memory_bytes == properties.totalGlobalMem,
                "CUDA probe did not describe the active device");
        Require(frontend->DeviceName() == std::string(properties.name) + " CUDA spatial wavelet",
                "CUDA frontend did not describe the active device");
        const auto reject_probe = [&](const EncoderDevice& stale, int current) {
            for (bool fallback : {false, true}) {
                auto config = c;
                config.allow_cpu_scalar_fallback = fallback;
                const auto before = ProcessCudaSpatialDispatchTotal();
                const auto selected = SelectBackend(config, stale);
                Require(!selected && !selected.frontend &&
                        selected.status == BackendSelectionStatus::InitializationFailed &&
                        selected.fallback == ScalarFallbackReason::None && CurrentDevice() == current &&
                        ProcessCudaSpatialDispatchTotal() == before,
                        "stale CUDA probe was not refused before dispatch");
            }
        };
        auto stale = facts;
        stale.cuda_device_ordinal = -1;
        reject_probe(stale, active);
        // Keep the correct memory size even when both devices have the same model.
        stale.cuda_device_ordinal = active == original ? other : original;
        reject_probe(stale, active);
        stale = facts;
        stale.cuda_hardware_observed = false;
        reject_probe(stale, active);
        stale = facts;
        ++stale.cuda_total_global_memory_bytes;
        reject_probe(stale, active);
        FilmScan3Encoder scalar(session.geometry(), WaveletIsa::Scalar);
        const auto encode = [&] { return session.Encode(input.data(), input.size(), c.input_stride_bytes); };
        const auto compare = [&] {
            const auto before = CudaSpatialDispatchCount(*frontend);
            const auto frame = encode();
            Require(CurrentDevice() == active, "encode changed caller device");
            Equal(frame, scalar.Encode(input.data(), input.size(), c.input_stride_bytes), true);
            Dispatch(before, CudaSpatialDispatchCount(*frontend), frame);
        };
        Fill(input, c, 0);
        compare();
        if (count < 2) {
            std::cout << "NOT_RUN CUDA device switch (one visible device)\n";
            break;
        }
        Fill(input, c, 1);
        const int alternate = active == original ? other : original;
        Require(cudaSetDevice(alternate) == cudaSuccess, "switch device after CUDA session construction");
        const auto before = CudaSpatialDispatchCount(*frontend);
        bool refused = false;
        try { (void)encode(); }
        catch (const std::runtime_error& error) {
            refused = std::string_view(error.what()) == "CUDA FilmScan3 session device changed";
        }
        const auto after = CudaSpatialDispatchCount(*frontend);
        std::cout << "Device switch " << active << " -> " << alternate
                  << " launches=" << after - before << " refused=" << refused << '\n';
        Require(refused && CurrentDevice() == alternate && after == before &&
                cudaPeekAtLastError() == cudaSuccess, "CUDA device switch was not refused cleanly");
        // The probe can also go stale between preflight and construction.
        // An explicitly allowed fallback must not hide that binding failure.
        reject_probe(facts, alternate);
        Require(cudaSetDevice(active) == cudaSuccess, "restore CUDA session device");
        compare(); // same next packet, tables, state and hashes as the uninterrupted scalar session
        std::cout << "PASS CUDA " << active << " -> " << alternate << " refusal and exact retry\n";
    }
    Require(cudaSetDevice(original) == cudaSuccess && CurrentDevice() == original, "restore caller device");
}

void ProfileDiagnosticOff(EncodingQuality quality) {
    constexpr int size = 256;
    const auto c = Config(size, size, false);
    const FilmScan3Geometry geometry{size, size, static_cast<std::size_t>(c.max_sample_bytes)};
    auto frontend = CudaSessionFrontend(geometry);
    Require(frontend && frontend->Backend() == FrontendBackend::Cuda,
            "direct CUDA frontend unavailable");
    FilmScan3Encoder gpu(geometry, WaveletIsa::Scalar), cpu(geometry, WaveletIsa::Scalar);
    FrontendAccess::Use(gpu, frontend);
    gpu.SetSessionQuality(quality);
    cpu.SetSessionQuality(quality);
    gpu.SetCoefficientHashing(false);
    AlignedVector<std::uint8_t> input(static_cast<std::size_t>(c.input_bytes), 0xa5);
    const auto encode_gpu = [&] { return gpu.Encode(input.data(), input.size(), c.input_stride_bytes); };
    const auto compare = [&] {
        const auto before = CudaSpatialDispatchCount(*frontend);
        auto actual = encode_gpu();
        const auto expected = cpu.Encode(input.data(), input.size(), c.input_stride_bytes);
        Equal(actual, expected, false);
        EqualState(gpu.state(), cpu.state());
        Dispatch(before, CudaSpatialDispatchCount(*frontend), actual);
        return actual;
    };

    Fill(input, c, 0);
    const auto first = compare();
    Fill(input, c, 1);
    const auto committed = gpu.state();
    RequireCudaMidframeFailure(*frontend, encode_gpu);
    EqualState(gpu.state(), committed);
    const auto retried = compare();
    RequireNextDiagnosticStamp(first, retried);

    gpu.Reset();
    cpu.Reset();
    EqualState(gpu.state(), FilmScan3State{});
    EqualState(cpu.state(), FilmScan3State{});
    Require(gpu.session_quality() == quality && cpu.session_quality() == quality &&
            !gpu.coefficient_hashing() && cpu.coefficient_hashing(), "Reset changed profile or hashing policy");
    Fill(input, c, 0);
    const auto restarted = compare();
    Require(restarted.sample == first.sample, "Reset did not reproduce the first packet");
    RequireNextDiagnosticStamp(retried, restarted);
    std::cout << "PASS CUDA profile " << static_cast<int>(quality)
              << " DiagnosticOff stamps, rollback/retry and Reset\n";
}

void Dump(const std::string& root, int w, int h, const char* backend,
          const std::vector<std::uint8_t>& packet) {
    if (root.empty()) return;
    const auto name = root + "/" + std::to_string(w) + "x" + std::to_string(h) + "_" + backend + ".cfhd";
    std::ofstream out(name, std::ios::binary);
    out.write(reinterpret_cast<const char*>(packet.data()), static_cast<std::streamsize>(packet.size()));
    Require(static_cast<bool>(out), "packet dump failed");
}

void Run(int w, int h, unsigned frames, bool hashes, EncoderDevice device,
         std::shared_future<void> start, const std::string& dump,
         std::promise<void>* prepared = nullptr) {
    auto c = Config(w, h, hashes);
    EncoderSession session(c, device);
    const auto& selection = session.selection();
    const auto frontend = selection.frontend; // Value snapshot, independent of later selection state.
    Require(selection.effective.effective_backend == SessionBackend::Cuda &&
            selection.fallback == ScalarFallbackReason::None &&
            selection.frontend->Backend() == FrontendBackend::Cuda,
            "CUDA-required unified session silently fell back");
    Require(session.geometry().sample_capacity_bytes == c.max_sample_bytes,
            "CUDA session lost sample capacity");
    FilmScan3Encoder scalar({w, h, static_cast<std::size_t>(c.max_sample_bytes)}, WaveletIsa::Scalar);
    AlignedVector<std::uint8_t> input(static_cast<std::size_t>(c.input_bytes), 0xa5);
    // Both caller-owned objects may change after construction; session policy may not.
    device.cuda_available = false;
    c.backend = SessionBackend::CpuScalar;
    if (prepared) prepared->set_value();
    if (start.valid()) start.wait();
    std::set<std::vector<std::uint8_t>> packets;
    std::set<std::uint64_t> inputs;
    for (unsigned f = 0; f < frames; ++f) {
        Fill(input, c, f);
        std::uint64_t input_hash = 14695981039346656037ull;
        for (auto byte : input) { input_hash ^= byte; input_hash *= 1099511628211ull; }
        inputs.insert(input_hash);
        auto before = CudaSpatialDispatchCount(*selection.frontend);
        bool refused = false;
        try { (void)session.Encode(input.data(), input.size(), c.input_stride_bytes - 16); }
        catch (const std::invalid_argument&) { refused = true; }
        Require(refused, "bound CUDA storage bypassed");
        Require(CudaSpatialDispatchCount(*selection.frontend) == before, "invalid input reached the GPU");
        if (f == frames / 2) {
            RequireCudaMidframeFailure(*selection.frontend, [&] {
                return session.Encode(input.data(), input.size(), c.input_stride_bytes);
            });
            Require(selection.frontend->Backend() == FrontendBackend::Cuda &&
                    selection.fallback == ScalarFallbackReason::None, "failed frame switched backend");
            before = CudaSpatialDispatchCount(*selection.frontend);
        }
        const auto actual = session.Encode(input.data(), input.size(), c.input_stride_bytes);
        const auto expected = scalar.Encode(input.data(), input.size(), c.input_stride_bytes);
        Equal(actual, expected, hashes);
        Dispatch(before, CudaSpatialDispatchCount(*selection.frontend), actual);
        packets.insert(actual.sample);
        if (f == 0) { Dump(dump, w, h, "cuda", actual.sample); Dump(dump, w, h, "cpu", expected.sample); }
    }
    Require(packets.size() == frames && inputs.size() == frames,
            "sequence did not contain distinct inputs/packets");
    session.Reset(); scalar.Reset();
    Equal(session.Encode(input.data(), input.size(), c.input_stride_bytes),
          scalar.Encode(input.data(), input.size(), c.input_stride_bytes), hashes);
    Require(session.selection().frontend == frontend &&
            session.config().backend == SessionBackend::Cuda &&
            session.config().diagnostic == (hashes ? DiagnosticMode::CoefficientFnv64 : DiagnosticMode::None),
            "Reset or caller mutation changed session policy");
    std::cout << "PASS unified CUDA " << w << 'x' << h << " frames=" << frames
              << " hashes=" << hashes
              << " full-packet/state/tables/dispatch/rollback/Reset\n";
}

uint64_t DiagnosticIdentity(const FilmScan3Frame& frame) {
    return (frame.coefficient_fnv64[0] >> 24) & 0xffffffu;
}

uint64_t DiagnosticSerial(const FilmScan3Frame& frame) {
    return frame.coefficient_fnv64[0] & 0xffffffu;
}

bool InactiveEncodeRefused(EncoderSession& session,
                           const AlignedVector<std::uint8_t>& input,
                           const EncoderSessionConfig& c) {
    bool refused = false;
    try { (void)session.Encode(input.data(), input.size(), c.input_stride_bytes); }
    catch (const std::logic_error& error) {
        refused = std::string(error.what()).find("inactive") != std::string::npos;
    }
    return refused;
}

void CheckInactiveCudaSession(EncoderSession& session) {
    Require(!session.active() && session.geometry().width == 0 &&
            session.geometry().height == 0 &&
            session.geometry().sample_capacity_bytes == 0 &&
            session.selection().frontend == nullptr &&
            session.selection().status == BackendSelectionStatus::CapabilityRefused &&
            session.config().backend == SessionBackend::CpuScalar &&
            session.config().width == 1920 && session.config().height == 1080 &&
            session.config().input_stride_bytes == 0 &&
            session.config().diagnostic == DiagnosticMode::CoefficientFnv64,
            "moved-from CUDA session kept old policy, geometry or frontend");
}

void MoveSession(EncoderDevice device) {
    constexpr int w = 128, h = 24;
    auto c = Config(w, h, false);
    EncoderSession original(c, device);
    const auto frontend = original.selection().frontend;
    const auto geometry = original.geometry();
    Require(original.active() &&
            original.selection().effective.effective_backend == SessionBackend::Cuda &&
            original.selection().fallback == ScalarFallbackReason::None &&
            frontend && frontend->Backend() == FrontendBackend::Cuda,
            "move source did not hold a live CUDA session");
    FilmScan3Encoder scalar({w, h, static_cast<std::size_t>(c.max_sample_bytes)},
                            WaveletIsa::Scalar);
    AlignedVector<std::uint8_t> input(static_cast<std::size_t>(c.input_bytes), 0xa5);
    Fill(input, c, 0);
    auto before = CudaSpatialDispatchCount(*frontend);
    const auto first = original.Encode(input.data(), input.size(), c.input_stride_bytes);
    Equal(first, scalar.Encode(input.data(), input.size(), c.input_stride_bytes), false);
    Dispatch(before, CudaSpatialDispatchCount(*frontend), first);
    Require(DiagnosticIdentity(first) != 0,
            "diagnostic-off CUDA session did not stamp its identity");

    EncoderSession moved(std::move(original));
    CheckInactiveCudaSession(original);
    Require(moved.active() && moved.selection().frontend == frontend &&
            moved.selection().effective.effective_backend == SessionBackend::Cuda &&
            moved.selection().fallback == ScalarFallbackReason::None &&
            moved.config().backend == SessionBackend::Cuda &&
            moved.config().diagnostic == DiagnosticMode::None &&
            moved.config().quality == c.quality &&
            moved.config().width == c.width && moved.config().height == c.height &&
            moved.config().input_stride_bytes == c.input_stride_bytes &&
            moved.config().input_bytes == c.input_bytes &&
            moved.geometry().width == geometry.width &&
            moved.geometry().height == geometry.height &&
            moved.geometry().sample_capacity_bytes == geometry.sample_capacity_bytes,
            "move construction lost the CUDA frontend, profile or geometry");
    const auto refused_before = CudaSpatialDispatchCount(*frontend);
    Require(InactiveEncodeRefused(original, input, c) &&
            CudaSpatialDispatchCount(*frontend) == refused_before,
            "moved-from CUDA source answered Encode or reached the GPU");
    original.Reset();
    CheckInactiveCudaSession(original);
    Require(InactiveEncodeRefused(original, input, c) &&
            CudaSpatialDispatchCount(*frontend) == refused_before,
            "Reset reactivated a moved-from CUDA session");

    Fill(input, c, 1);
    before = CudaSpatialDispatchCount(*frontend);
    const auto second = moved.Encode(input.data(), input.size(), c.input_stride_bytes);
    Equal(second, scalar.Encode(input.data(), input.size(), c.input_stride_bytes), false);
    Dispatch(before, CudaSpatialDispatchCount(*frontend), second);
    Require(DiagnosticIdentity(second) == DiagnosticIdentity(first) &&
            DiagnosticSerial(second) == DiagnosticSerial(first) + 1u,
            "move construction changed the diagnostic session identity or serial");

    EncoderSession target(Config(256, 256, true), device);
    const auto replaced = target.selection().frontend;
    Require(target.active() && replaced && replaced != frontend &&
            target.config().diagnostic == DiagnosticMode::CoefficientFnv64,
            "move-assignment target was not an independent live CUDA session");
    target = std::move(moved);
    CheckInactiveCudaSession(moved);
    Require(InactiveEncodeRefused(moved, input, c),
            "move-assigned CUDA source answered Encode");
    Require(target.active() && target.selection().frontend == frontend &&
            target.selection().effective.effective_backend == SessionBackend::Cuda &&
            target.selection().fallback == ScalarFallbackReason::None &&
            target.config().backend == SessionBackend::Cuda &&
            target.config().diagnostic == DiagnosticMode::None &&
            target.config().quality == c.quality &&
            target.config().width == c.width && target.config().height == c.height &&
            target.geometry().width == geometry.width &&
            target.geometry().height == geometry.height &&
            target.geometry().sample_capacity_bytes == geometry.sample_capacity_bytes,
            "move assignment lost or mixed the CUDA frontend, profile or geometry");

    Fill(input, c, 2);
    before = CudaSpatialDispatchCount(*frontend);
    const auto third = target.Encode(input.data(), input.size(), c.input_stride_bytes);
    Equal(third, scalar.Encode(input.data(), input.size(), c.input_stride_bytes), false);
    Dispatch(before, CudaSpatialDispatchCount(*frontend), third);
    Require(DiagnosticIdentity(third) == DiagnosticIdentity(first) &&
            DiagnosticSerial(third) == DiagnosticSerial(second) + 1u,
            "move assignment changed the diagnostic session identity or serial");

    auto& self = target;
    target = std::move(self);
    Require(target.active() && target.selection().frontend == frontend &&
            target.config().diagnostic == DiagnosticMode::None &&
            target.geometry().sample_capacity_bytes == geometry.sample_capacity_bytes,
            "self-move deactivated or altered the CUDA session");
    Fill(input, c, 3);
    before = CudaSpatialDispatchCount(*frontend);
    const auto fourth = target.Encode(input.data(), input.size(), c.input_stride_bytes);
    Equal(fourth, scalar.Encode(input.data(), input.size(), c.input_stride_bytes), false);
    Dispatch(before, CudaSpatialDispatchCount(*frontend), fourth);
    Require(DiagnosticIdentity(fourth) == DiagnosticIdentity(first) &&
            DiagnosticSerial(fourth) == DiagnosticSerial(third) + 1u,
            "self-move changed the diagnostic session identity or serial");
    std::cout << "PASS CUDA session move construction/assignment, moved-from refusal, Reset and self-move\n";
}

void CompareCg709Planes(const Planes& expected, const Planes& actual, const char* context) {
    for (int c = 0; c < 3; ++c) {
        const auto& a = expected[static_cast<std::size_t>(c)];
        const auto& b = actual[static_cast<std::size_t>(c)];
        Require(a.width == b.width && a.height == b.height, "CUDA CG709 plane dimensions differ");
        for (int y = 0; y < a.height; ++y) {
            const auto* row_a = a.pixels.data() + static_cast<std::size_t>(y) * a.stride;
            const auto* row_b = b.pixels.data() + static_cast<std::size_t>(y) * b.stride;
            for (int x = 0; x < a.width; ++x) {
                if (row_a[x] != row_b[x]) {
                    throw std::runtime_error(
                        std::string(context) + " CUDA CG709 mismatch channel=" +
                        std::to_string(c) + " x=" + std::to_string(x) + " y=" +
                        std::to_string(y) + " scalar=" + std::to_string(row_a[x]) +
                        " cuda=" + std::to_string(row_b[x]));
                }
            }
        }
    }
}

void CheckCudaCg709ColorConversion(bool exhaustive_rgb_cube) {
    // 1. Frozen 8 RGB-cube corner codes + bottom-up row flip + odd-pixel decimation
    //    origin + poisoned row padding + strict input validation before any launch.
    {
        constexpr int16_t kCornerCodes[8][3] = {
            {64, 512, 512},  {250, 959, 409}, {690, 105, 167}, {876, 552, 64},
            {127, 471, 959}, {313, 918, 856}, {753, 64, 614},  {939, 511, 511}};
        constexpr int w = 128, h = 24;
        const std::size_t stride = static_cast<std::size_t>(w) * 4u + 48u;
        AlignedVector<std::uint8_t> bgra(stride * (h - 1) + static_cast<std::size_t>(w) * 4u, 0xa5u);
        const auto stripe = [](int x, int source_y) { return (x / 8 + source_y) % 8; };
        for (int y = 0; y < h; ++y) {
            for (int x = 0; x < w; ++x) {
                const int code = stripe(x, y) ^ ((x & 1) ? 7 : 0);
                auto* p = bgra.data() + static_cast<std::size_t>(y) * stride + 4u * static_cast<std::size_t>(x);
                p[0] = (code & 4) ? 255u : 0u;
                p[1] = (code & 2) ? 255u : 0u;
                p[2] = (code & 1) ? 255u : 0u;
                p[3] = static_cast<std::uint8_t>((x * 13 + y * 29) & 255);
            }
        }
        auto frontend = CudaSessionFrontend({w, h});
        const auto color_before = CudaColorDispatchCount(*frontend);
        const auto spatial_before = CudaSpatialDispatchCount(*frontend);
        const auto reject = [&](auto call, const char* message) {
            bool threw = false;
            try { (void)call(); } catch (const std::invalid_argument&) { threw = true; }
            Require(threw, message);
        };
        reject([&] { return frontend->Convert(nullptr, bgra.size(), w, h, stride); },
               "CUDA CG709 accepted null BGRA");
        reject([&] { return frontend->Convert(bgra.data() + 1, bgra.size() - 1, w, h, stride); },
               "CUDA CG709 accepted unaligned BGRA");
        reject([&] { return frontend->Convert(bgra.data(), bgra.size() - 1, w, h, stride); },
               "CUDA CG709 accepted truncated BGRA");
        reject([&] { return frontend->Convert(bgra.data(), bgra.size(), w, h, stride - 1); },
               "CUDA CG709 accepted unaligned BGRA stride");
        reject([&] { return frontend->Convert(bgra.data(), bgra.size(), w, h, static_cast<std::size_t>(w) * 4u - 16u); },
               "CUDA CG709 accepted short BGRA stride");
        const auto overflow_stride = std::numeric_limits<std::size_t>::max() & ~std::size_t{15};
        reject([&] { return frontend->Convert(bgra.data(), bgra.size(), w, h, overflow_stride); },
               "CUDA CG709 accepted overflowing BGRA stride");
        reject([&] { return frontend->Convert(bgra.data(), bgra.size(), w - 2, h, stride); },
               "CUDA CG709 accepted invalid frame width");
        Require(CudaColorDispatchCount(*frontend) == color_before &&
                CudaSpatialDispatchCount(*frontend) == spatial_before,
                "invalid BGRA inputs reached CUDA CG709 or spatial kernels");

        const auto proc_color_before = ProcessCudaColorDispatchTotal();
        const auto actual = frontend->Convert(bgra.data(), bgra.size(), w, h, stride);
        Require(CudaColorDispatchCount(*frontend) == color_before + 1u &&
                ProcessCudaColorDispatchTotal() >= proc_color_before + 1u &&
                CudaSpatialDispatchCount(*frontend) == spatial_before,
                "Convert did not record exactly one CUDA CG709 dispatch and zero spatial dispatches");
        const auto expected = ConvertFilmScan3Bgra(bgra.data(), bgra.size(), w, h, stride);
        CompareCg709Planes(expected, actual, "stripes");
        for (int c = 0; c < 3; ++c) {
            for (int y = 0; y < actual[static_cast<std::size_t>(c)].height; ++y) {
                for (int x = 0; x < actual[static_cast<std::size_t>(c)].width; ++x) {
                    const int src_x = c == 0 ? x : (x * 2);
                    const int code = stripe(src_x, h - 1 - y) ^ ((src_x & 1) ? 7 : 0);
                    Require(actual[static_cast<std::size_t>(c)].pixels[
                                static_cast<std::size_t>(y) * actual[static_cast<std::size_t>(c)].stride + x] ==
                                kCornerCodes[code][c],
                            "CUDA CG709 corner code differed from frozen table");
                }
            }
        }

        // Verify Transform(audit=true) populates audit.color bit-identically and
        // records +1 color dispatch and +6 spatial dispatches, while TransformPlanes
        // records +0 color dispatches and +6 spatial dispatches.
        const auto c_before_audit = CudaColorDispatchCount(*frontend);
        const auto s_before_audit = CudaSpatialDispatchCount(*frontend);
        const auto gpu_audit = frontend->Transform(bgra.data(), bgra.size(), w, h, stride, true);
        Require(CudaColorDispatchCount(*frontend) == c_before_audit + 1u &&
                CudaSpatialDispatchCount(*frontend) == s_before_audit + 6u,
                "Transform(audit=true) did not record 1 color and 6 spatial dispatches");
        CompareCg709Planes(expected, gpu_audit.color, "Transform(audit=true)");

        const auto c_before_planes = CudaColorDispatchCount(*frontend);
        const auto s_before_planes = CudaSpatialDispatchCount(*frontend);
        (void)frontend->TransformPlanes(expected, false);
        Require(CudaColorDispatchCount(*frontend) == c_before_planes &&
                CudaSpatialDispatchCount(*frontend) == s_before_planes + 6u,
                "TransformPlanes unexpectedly dispatched CUDA CG709 color conversion");
    }

    // 2. Seeded 1080p padded BGRA8 direct Convert parity (seed 0x1337BEEF).
    {
        constexpr int w = 1920, h = 1080;
        const std::size_t stride = static_cast<std::size_t>(w) * 4u + 80u;
        AlignedVector<std::uint8_t> bgra(stride * h, 0xf3u);
        std::uint32_t rng = 0x1337BEEFu;
        for (int y = 0; y < h; ++y) {
            auto* row = bgra.data() + static_cast<std::size_t>(y) * stride;
            for (int x = 0; x < w; ++x) {
                rng = rng * 1664525u + 1013904223u;
                row[4 * x + 0] = static_cast<std::uint8_t>(rng);
                row[4 * x + 1] = static_cast<std::uint8_t>(rng >> 8);
                row[4 * x + 2] = static_cast<std::uint8_t>(rng >> 16);
                row[4 * x + 3] = static_cast<std::uint8_t>(rng >> 24);
            }
        }
        auto frontend = CudaSessionFrontend({w, h});
        CompareCg709Planes(
            ConvertFilmScan3Bgra(bgra.data(), bgra.size(), w, h, stride),
            frontend->Convert(bgra.data(), bgra.size(), w, h, stride),
            "1080p seeded padded BGRA");
    }

    // 3. Exhaustive 2^24 (16,777,216) 24-bit RGB-cube proof across 8 tiles of 2048x2048.
    //    Every possible (R, G, B) triple in [0..255]^3 is tested at a chroma-bearing
    //    even pixel while odd pixels carry complementary (R^255, G^255, B^255).
    if (exhaustive_rgb_cube) {
        constexpr int tile_w = 2048, tile_h = 2048;
        const std::size_t stride = static_cast<std::size_t>(tile_w) * 4u + 32u;
        AlignedVector<std::uint8_t> tile(stride * tile_h, 0x5au);
        auto frontend = CudaSessionFrontend({tile_w, tile_h});
        constexpr std::uint32_t kRgbCount = 1u << 24;
        std::uint32_t rgb = 0;
        while (rgb < kRgbCount) {
            for (int y = 0; y < tile_h; ++y) {
                auto* row = tile.data() + static_cast<std::size_t>(y) * stride;
                for (int x = 0; x < tile_w; x += 2, ++rgb) {
                    auto* p = row + 4u * static_cast<std::size_t>(x);
                    p[0] = static_cast<std::uint8_t>(rgb);
                    p[1] = static_cast<std::uint8_t>(rgb >> 8);
                    p[2] = static_cast<std::uint8_t>(rgb >> 16);
                    p[3] = static_cast<std::uint8_t>(x);
                    p[4] = static_cast<std::uint8_t>(p[0] ^ 255u);
                    p[5] = static_cast<std::uint8_t>(p[1] ^ 255u);
                    p[6] = static_cast<std::uint8_t>(p[2] ^ 255u);
                    p[7] = static_cast<std::uint8_t>(y);
                }
            }
            const auto before = CudaColorDispatchCount(*frontend);
            const auto actual = frontend->Convert(tile.data(), tile.size(), tile_w, tile_h, stride);
            Require(CudaColorDispatchCount(*frontend) == before + 1u,
                    "RGB-cube tile did not dispatch CUDA CG709");
            const auto expected = ConvertFilmScan3Bgra(tile.data(), tile.size(), tile_w, tile_h, stride);
            CompareCg709Planes(expected, actual, "full 2^24 RGB cube");
        }
        Require(rgb == kRgbCount, "incomplete 2^24 RGB-cube sweep");
        std::cout << "PASS CUDA CG709 exhaustive 16777216 RGB triples + padded/corner/audit/counter contract\n";
    } else {
        std::cout << "PASS CUDA CG709 padded/corner/audit/counter contract (memcheck slice)\n";
    }
}
}  // namespace

int main(int argc, char** argv) try {
    CheckDiagnosticOffComparator();
    Require(!CoversOverbitrateRecovery({0, 1, 1, 0}),
            "direct jump to zero falsely counted as positive overbitrate decay");
    Require(CoversOverbitrateRecovery({0, 2, 1, 0}),
            "decreasing positive overbitrate followed by zero was not recognized");
    if (argc != 1 && argc != 2)
        throw std::invalid_argument(
            "expected an optional packet dump directory, --require-two-devices, --cg709-only, or --cg709-memcheck");
    const std::string dump = argc == 2 ? argv[1] : "";
    const bool require_two = dump == "--require-two-devices";
    const bool cg709_only = dump == "--cg709-only";
    const bool cg709_memcheck = dump == "--cg709-memcheck";
    if (cg709_only || cg709_memcheck) {
        CheckCudaCg709ColorConversion(cg709_only);
        return 0;
    }
    CheckDeviceBinding(require_two);
    if (require_two) return 0;
    const auto device = ProbeCudaEncoderDevice();
    Require(device.cuda_available && device.cuda_hardware_observed &&
            device.cuda_total_global_memory_bytes != 0,
            "real CUDA device facts unavailable");
    std::cout << "Required CUDA device memory: " << device.cuda_total_global_memory_bytes
              << " bytes; frontend: " << CudaSessionFrontend({128, 24})->DeviceName() << '\n';
    CheckCudaCg709ColorConversion(true);
    for (const auto quality : kProfiles) ProfileDiagnosticOff(quality);
    Profiles(128, 24, 2);
    Profiles(256, 256, 2);
    Profiles(1920, 1080, 24);
    for (auto size : {std::pair<int, int>{128, 24}, {256, 256}, {1280, 720}, {1920, 1080},
                      {2048, 1080}, {3840, 2160}})
        Run(size.first, size.second, 1, true, device, {}, dump);
    MoveSession(device);
    std::promise<void> start;
    const auto ready = start.get_future().share();
    std::promise<void> on_prepared, off_prepared;
    auto on_ready = on_prepared.get_future(), off_ready = off_prepared.get_future();
    const auto prepared_run = [&](int w, int h, bool hashes, std::promise<void>& prepared) {
        try { Run(w, h, 16, hashes, device, ready, "", &prepared); }
        catch (...) {
            try { prepared.set_exception(std::current_exception()); }
            catch (const std::future_error&) {}  // Already prepared: failure occurred during Encode.
            throw;
        }
    };
    auto on = std::async(std::launch::async, [&] { prepared_run(1280, 720, true, on_prepared); });
    auto off = std::async(std::launch::async, [&] { prepared_run(256, 256, false, off_prepared); });
    // Both sessions finish construction before either enters the encode loop.
    // Unblock the peer before propagating a construction failure.
    try { on_ready.get(); off_ready.get(); }
    catch (...) { start.set_value(); throw; }
    start.set_value(); on.get(); off.get();
    std::cout << "PASS six qualified geometries and two concurrent opposite-policy ordered CUDA sessions\n";
    return 0;
} catch (const std::exception& e) {
    std::cerr << "FAIL " << e.what() << '\n';
    return 1;
}
