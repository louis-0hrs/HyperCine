// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once
#include "hypercine/standalone.h"
#include "hypercine/quality_state.h"
#include <memory>
#include <vector>

namespace hypercine { namespace standalone {
// Separate from the legacy fixed-Q2 profile. This initial profile is restricted
// to BGRA8 -> progressive YUV422 p10, GOP1. Existing constructors remain 1080p.
// Explicit CPU session geometry. Fixed for the session, including across Reset.
// 4K is experimental pending original-SDK reference qualification; 8K rejected.
struct FilmScan3Geometry {
    int width = 1920, height = 1080;
    // Zero selects the geometric bound; nonzero may only reduce that bound.
    std::size_t sample_capacity_bytes = 0;
};
// Geometric sample capacity: 8 bytes per pixel + 16384-byte header.
// Precondition: `pixels` is an already-admitted width*height from
// ValidateFilmScan3Geometry (bounded by the build's kMaxPlaneElements), so the
// unchecked 8*pixels product and size_t conversion cannot wrap or truncate.
// This is not a general unbounded-capacity API.
constexpr std::size_t FilmScan3SampleCapacity(std::uint64_t pixels) {
    return static_cast<std::size_t>(8 * pixels + 16384);
}
void ValidateFilmScan3Geometry(FilmScan3Geometry geometry);
struct FilmScan3Tables { std::array<unsigned,36> quant{}, scale{}; };
struct FilmScan3State {
    unsigned frame_index = 0;
    int fs_rate_limiter = 4;
    std::size_t previous_sample_bytes = 0;
    // Rate-control hysteresis token for Low/Medium/High. The shared calculator
    // returns it, and it feeds the *next* frame's choice between a profile's
    // own table and the midpoint table between that profile and the one below.
    // Dropping it would make the encoder leave the overrate table as soon as the
    // bitrate fell back under the ceiling, instead of holding it across the
    // 80%..100% band. Zero for the FilmScan profiles, which have no such table.
    int fs_overbitrate = 0;
};
// Optional explicit variable metadata injection. The encoder always constructs
// its own records, tags, padding and UFRM. No reference sample/header is accepted.
struct FilmScan3Metadata {
    std::array<uint8_t,16> guid{{0x13,0x37,0xbe,0xef,0x20,0x26,0x40,0x20,0x8a,0xfe,0xba,0xbe,0x43,0x46,0x48,0x44}};
    std::array<char,10> date{{'2','0','2','6','-','0','1','-','0','1'}};
    std::array<char,8> time{{'0','0',':','0','0',':','0','0'}};
    std::array<char,11> timecode{{'0','0',':','0','0',':','0','0',':','0','0'}};
};
// Diagnostic side channel only. These 30 FNV-64 values are not written into
// the CFHD sample and do not feed rate control. Absent is the default of a
// frame that Encode did not produce. Full means every slot was hashed.
// DiagnosticOff means this session explicitly skipped hashing: the array then
// holds nonzero tombstones, never a silent all-zero fingerprint.
enum class FilmScan3CoefficientHash : uint8_t { Absent = 0, Full = 1, DiagnosticOff = 2 };
struct FilmScan3Frame {
    std::vector<uint8_t> sample;
    FilmScan3Tables tables;
    FilmScan3State state; // state used for this frame, before completion
    std::array<uint64_t,30> coefficient_fnv64{};
    FilmScan3CoefficientHash coefficient_hash = FilmScan3CoefficientHash::Absent;
};
// Bit-exact gates must call this. Equal zero arrays, or equal tombstones, are
// not a pass: both sides have to declare Full before the 30 values are compared.
inline bool FilmScan3FullCoefficientHashesEqual(const FilmScan3Frame& a, const FilmScan3Frame& b) noexcept {
    return a.coefficient_hash == FilmScan3CoefficientHash::Full
        && b.coefficient_hash == FilmScan3CoefficientHash::Full
        && a.coefficient_fnv64 == b.coefficient_fnv64;
}
inline const char* FilmScan3CoefficientHashName(FilmScan3CoefficientHash hash) noexcept {
    switch (hash) {
    case FilmScan3CoefficientHash::Full: return "full";
    case FilmScan3CoefficientHash::DiagnosticOff: return "diagnostic_off";
    case FilmScan3CoefficientHash::Absent: return "absent";
    }
    return "absent";
}
// Independently callable CPU mathematics for stage tests/future backends.
Planes ConvertFilmScan3Bgra(const uint8_t* data, std::size_t bytes, int width, int height, std::size_t stride);
// Native Y, Cr, Cb 10-bit planes for Encode(planes, ...). Refuses shapes or
// storage the converted path cannot produce and samples outside [0,1024].
void ValidateFilmScan3Planes(const Planes& planes, FilmScan3Geometry geometry);
int16_t QuantizeFilmScan3(int16_t value, unsigned divisor);
// Quantizes a contiguous coefficient block with the same scalar rounding rule.
// NEON vectorization is an execution optimization, not a new codec profile.
void QuantizeFilmScan3Block(int16_t* data, std::size_t count, unsigned divisor);
FilmScan3Tables ComputeFilmScan3Tables(int fs_rate_limiter);
// Metal requires an enabled Apple build and fails if device/pipeline creation fails.
// MetalOrCpu falls back only during initialization; dispatch failures propagate.
enum class FilmScan3Backend { Cpu, Metal, MetalOrCpu };
namespace detail { struct Frontend; struct FrontendAccess; struct FrontendFrame; }
// A stateful session has one owner. Copying would share a mutable GPU frontend
// while duplicating rate state and diagnostic identity, so only moves are legal.
// Concurrent operations on the same encoder (including moves) are unsupported;
// independent sessions may be used concurrently.
class FilmScan3Encoder {
    friend struct detail::FrontendAccess;
    std::shared_ptr<detail::Frontend> frontend_;
    FilmScan3State state_;
public:
    FilmScan3Encoder() = default; // scalar CPU remains the default
    FilmScan3Encoder(const FilmScan3Encoder&) = delete;
    FilmScan3Encoder& operator=(const FilmScan3Encoder&) = delete;
    FilmScan3Encoder(FilmScan3Encoder&&) noexcept;
    FilmScan3Encoder& operator=(FilmScan3Encoder&&) noexcept;
    explicit FilmScan3Encoder(FilmScan3Backend backend);
    explicit FilmScan3Encoder(FilmScan3Geometry geometry); // CPU only
    // Explicit backend *and* geometry. An explicitly requested Metal backend is
    // not allowed to fall back to CPU; only MetalOrCpu may, and only during
    // initialization, in which case the CPU fallback keeps this geometry.
    FilmScan3Encoder(FilmScan3Backend backend, FilmScan3Geometry geometry);
    // CPU session with an ISA policy. Explicit ISA requests are resolved
    // once at construction and remain pinned for this session, independently of
    // changes to the process-wide default. Auto intentionally keeps the historical
    // dynamic behaviour: each later forward dispatch reads the global preference.
    // Unavailable or unbuilt vector requests throw std::invalid_argument.
    FilmScan3Encoder(FilmScan3Geometry geometry, WaveletIsa isa);
    // A move transfers the complete session; its source becomes inactive.
    // An inactive encoder reports 0x0 geometry, Auto ISA and default state,
    // quality and hashing policy. Encode/SetSessionQuality refuse it. Reset and
    // SetCoefficientHashing are harmless no-ops and cannot reactivate it. It may
    // be destroyed or receive another session by move assignment. Self-move is
    // a no-op; moving an inactive encoder produces another inactive encoder.
    bool active() const noexcept { return active_; }
    FilmScan3Geometry geometry() const noexcept;
    // Effective CPU ISA when queried. For explicit ISA sessions this is
    // fixed; for Auto it is a snapshot of the current global preference, not a
    // guarantee that a subsequent encode uses the same kernel if the flag changes.
    WaveletIsa wavelet_isa() const noexcept;
    FilmScan3Frame Encode(const uint8_t* data, std::size_t bytes, std::size_t stride);
    FilmScan3Frame Encode(const uint8_t* data, std::size_t bytes, std::size_t stride,
                         const FilmScan3Metadata& metadata);
    // Native planes-domain entry. Same session, rate state, tables, writer and
    // metadata contract as the BGRA overload; only the color conversion is
    // skipped. The planes must already be the canonical Y, Cr, Cb order of this
    // session (Planes is Y, Cr, Cb): Y is width x height, both chroma planes are
    // width/2 x height. Samples are 10-bit codes in [0,1024]; 1024 is reachable
    // through the documented CG709 conversion, so it is accepted rather than
    // silently clipped. Out-of-range or incomplete storage is refused.
    // The default Frontend refuses this entry, so a backend that cannot consume
    // native planes never reinterprets BGRA storage as planes.
    FilmScan3Frame Encode(const Planes& planes);
    FilmScan3Frame Encode(const Planes& planes, const FilmScan3Metadata& metadata);
    // Pulls frames in order. pull returns false at the end. The bytes it
    // exposes must stay readable and unchanged after pull returns until the
    // next pull or until EncodeSequence exits, whichever comes first. Metal
    // copies them before the next pull. On failure, already packed frames
    // have advanced session state even though no vector is returned. A
    // prefetched frame may have been pulled but not packed. Each sample,
    // limiter state and coefficient hash
    // matches Encode() on the same bytes. On Metal, the wavelet command for
    // frame N+1 is submitted before the CPU packs frame N. Other backends
    // stay serial. on_slot may be null. It is called with frame < 0 and the
    // fill time once the first wavelet has been read back, then once per
    // packed frame with that frame's index. The per-frame time excludes pull
    // and excludes the first frame's own GPU wait. The last frame has no
    // following wavelet, so its time is the pack only.
    std::vector<FilmScan3Frame> EncodeSequence(
        bool (*pull)(void* context, const uint8_t*& data, std::size_t& bytes, std::size_t& stride),
        void* context,
        void (*on_slot)(void* context, int frame, double slot_ms) = nullptr,
        void* slot_context = nullptr);
    // Session quality profile. Any of the six regular profiles is accepted; an
    // invalid enum throws std::invalid_argument.
    //
    // The profile is fixed for the session, including across Reset(). It may be
    // chosen until the first frame has been encoded successfully, and not
    // afterwards: rate limiter, hysteresis token and previous sample size all
    // belong to the profile that produced them, so switching mid-session would
    // carry one profile's rate state into another profile's tables. Re-asserting
    // the profile already in force stays allowed, because it changes nothing.
    // A rejected Encode does not lock the session: the first *successful* frame
    // does.
    void SetSessionQuality(EncodingQuality quality);
    EncodingQuality session_quality() const noexcept { return quality_; }
    const FilmScan3State& state() const noexcept { return state_; }
    void Reset() noexcept { if (active_) state_ = FilmScan3State{}; }
    // Per session, not process-global. Default is full hashing so existing
    // bit-exact gates keep real fingerprints. false skips the 30 hashes for
    // later frames and marks them DiagnosticOff. Sample bytes, quantization,
    // entropy, rate state and metadata are unchanged. DiagnosticOff is stamped
    // only after the sample is finalized, so a failed Encode does not consume
    // a tombstone serial or mint a hash session.
    void SetCoefficientHashing(bool enabled) noexcept;
    bool coefficient_hashing() const noexcept { return coefficient_hashing_; }
private:
    FilmScan3Frame EncodePrepared(std::shared_ptr<detail::Frontend> selected,
                                  detail::FrontendFrame&& pyramid,
                                  const FilmScan3Metadata& metadata);
    void StampDiagnosticOff(FilmScan3Frame& result);
    bool coefficient_hashing_ = true;
    // Set once a frame has been encoded successfully; Reset() deliberately does
    // not clear it, because the profile stays fixed across a rate-state reset.
    bool quality_locked_ = false;
    EncodingQuality quality_ = EncodingQuality::FilmScan3;
    uint32_t hash_session_ = 0;
    uint32_t diagnostic_serial_ = 1;
    bool active_ = true;
};
}}
