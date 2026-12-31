// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace hypercine { namespace rgb444 { namespace reference {

// Issue #17 S3: research-only entropy frontend for the frozen progressive intra
// RGB444 p12 sample. It reads only the frozen public AVI and the frozen codebook
// set 17 (upstream/Common/table17.inc); it links no upstream code, calls no SDK,
// runs no inverse wavelet and reconstructs no pixels.
//
// The frontend binds the sample to the declared RGB444 p12 contract:
//   * RIFF/AVI video chunks (00dc/00db) and CFHD sample/group/subband framing;
//   * exactly three full-resolution channels in stream order G, R, B;
//   * one lowpass band and subbands 1..9 per channel (30 bands per packet);
//   * highpass encoding 3 (runlengths), coding flags codebook set 1 (cs17) with
//     difference coding off, and the band-end code 0x03114BA3;
//   * lowpass payloads are raw big-endian signed 16-bit samples.
//
// Highpass coefficients are the dequantized int16 values the frozen decoder
// places in the band: the cubic-companded magnitude from the codebook, signed by
// the following sign bit, times the band quantization, stored as signed 16-bit.
// The sample has no difference coding, and no decoded coefficient in this
// sample reaches the int16 storage wrap.

inline constexpr int kEntropyChannels = 3;
inline constexpr int kEntropySubbands = 10;
inline constexpr int kEntropyBandsPerPacket = 30;

// One subband descriptor from a packet's CFHD framing. Offsets are byte offsets
// relative to the start of the packet.
struct EntropyBand {
    int packet = 0;      // 0-based video packet index
    int channel = 0;     // 0=G, 1=R, 2=B (frozen stream order)
    bool lowpass = false;
    int level = 0;       // wavelet level 1..3; 0 for lowpass
    int band = 0;        // orientation 1=LH, 2=HL, 3=HH; 0 for lowpass
    int subband = 0;     // 0 lowpass, 1..9 highpass
    int width = 0;
    int height = 0;
    int encoding = 0;    // BAND_ENCODING_RUNLENGTHS = 3 for highpass
    int quantization = 0;
    int scale = 0;
    int coding_flags = 0;
    std::size_t chunk_offset = 0;    // 0x2000 subband chunk header
    std::size_t payload_offset = 0;  // first payload byte
    std::size_t payload_bytes = 0;   // payload length in bytes
    std::size_t trailer_offset = 0;  // 4-byte band trailer tag
};

struct SampleScan {
    std::vector<std::vector<std::uint8_t>> packets;
    std::vector<EntropyBand> bands;
};

// Validates the frozen sample framing and returns the per-packet band
// descriptors. Throws std::invalid_argument on any out-of-contract framing,
// geometry, tag or subband layout.
SampleScan ScanRgb444Sample(const std::uint8_t* data, std::size_t size);

struct DecodedBand {
    std::vector<std::int16_t> coefficients;  // width*height, row-major
    std::size_t consumed_bytes = 0;          // payload bytes consumed so far
    std::size_t alignment_bytes = 0;         // highpass: 4-byte boundary of the trailer
    int nonzero_coefficients = 0;
    bool band_end = false;                   // highpass: band-end code closed the band
};

// Decodes one band payload. Lowpass reads width*height big-endian int16
// samples. Highpass decodes the runlength stream with codebook set 17 until the
// band-end code; the byte holding the band end must close the payload on its
// 4-byte trailer boundary and the band must hold exactly width*height
// coefficients. Throws std::invalid_argument on any refusal.
DecodedBand DecodeEntropyBand(const std::uint8_t* payload, std::size_t payload_bytes,
                              const EntropyBand& band);

// Lower-case SHA-256 over the given bytes, or over little-endian int16 samples.
std::string Sha256Hex(const std::uint8_t* data, std::size_t size);
std::string Sha256Hex(const std::int16_t* samples, std::size_t count);

}}} // namespace hypercine::rgb444::reference
