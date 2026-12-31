// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "rgb444_p12_entropy.h"

// Frozen codebook set 17 (table17m magnitudes, table17z runs, table17s band
// end). The header carries the GoPro data attribution and no runtime code.
#include "../../src/core/standalone_codebook.h"

#include <algorithm>
#include <array>
#include <cstring>
#include <stdexcept>

namespace hypercine { namespace rgb444 { namespace reference {
namespace {

using hypercine::standalone::detail::Code;
using hypercine::standalone::detail::runs17;
using hypercine::standalone::detail::magnitude17;
using hypercine::standalone::detail::band_end17;

std::uint16_t ReadBe16(const std::uint8_t* p) {
    return static_cast<std::uint16_t>((static_cast<unsigned>(p[0]) << 8) | p[1]);
}

std::int16_t Signed16(std::uint32_t value) {
    const std::uint32_t low = value & 0xFFFFu;
    return static_cast<std::int16_t>(low >= 0x8000u
        ? static_cast<std::int32_t>(low) - 0x10000 : static_cast<std::int32_t>(low));
}

// The frozen decoder multiplies each magnitude into a signed 16-bit FSM entry,
// so the stored band sample is the truncated 16-bit product. Every decoded
// coefficient in this sample stays inside the int16 range, so the truncation is
// recorded for fidelity and never observed.
std::int16_t ScaleToCoefficient(std::int32_t symbol, int quantization) {
    return Signed16(static_cast<std::uint32_t>(symbol * quantization));
}

// --- CFHD framing scan -------------------------------------------------------

enum WireTag {
    kSampleType = 1, kIndex = 2, kIndexEntry = 3, kMarker = 4,
    kTransformType = 10, kFrameCount = 11, kChannelCount = 12,
    kWaveletCount = 13, kSubbandCount = 14, kSpatialCount = 15,
    kFirstWavelet = 16, kFrameWidth = 20, kFrameHeight = 21,
    kLowpassSubband = 25, kLevelCount = 26, kLowpassWidth = 27,
    kLowpassHeight = 28, kWaveletType = 37, kWaveletNumber = 38,
    kWaveletLevel = 39, kHighpassWidth = 41, kHighpassHeight = 42,
    kBandNumber = 48, kBandWidth = 49, kBandHeight = 50, kBandSubband = 51,
    kBandEncoding = 52, kBandQuantization = 53, kBandScale = 54,
    kBandHeader = 55, kBandTrailer = 56, kChannel = 62, kPrecision = 70,
    kInputFormat = 71, kCodingFlags = 72, kEncodedFormat = 84,
    kSubbandChunk = 0x2000, kLevelChunk = 0x2100, kSampleChunk = 0x2200,
    kMetadataChunk = 0x4002, kMaxTag = 127
};

constexpr int kSampleTypeIntra = 9;
constexpr int kTransformSpatial = 0;
constexpr int kEncodedFormatRgb444 = 3;
constexpr int kPrecisionP12 = 12;
constexpr int kChannelOrder = 3;
constexpr int kBandEncodingRunlengths = 3;
constexpr int kCodebookSet17 = 1;
constexpr int kOrientationCount = 3;
constexpr std::uint16_t kLowpassStartMarker = 0x0F0F;
constexpr std::uint16_t kLowpassEndMarker = 0x1B4B;

bool IsHeaderTag(int code) {
    switch (code) {
    case kSampleType: case kTransformType: case kFrameCount:
    case kChannelCount: case kWaveletCount: case kSubbandCount:
    case kSpatialCount: case kFirstWavelet: case kFrameWidth:
    case kFrameHeight: case kPrecision: case kInputFormat:
    case kEncodedFormat:
        return true;
    default:
        return false;
    }
}

bool IsBandTag(int code) {
    switch (code) {
    case kLevelCount: case kLowpassWidth: case kLowpassHeight:
    case kWaveletType: case kWaveletNumber: case kWaveletLevel:
    case kHighpassWidth: case kHighpassHeight: case kBandNumber:
    case kBandWidth: case kBandHeight: case kBandSubband:
    case kBandEncoding: case kBandQuantization: case kBandScale:
    case kCodingFlags:
        return true;
    default:
        return false;
    }
}

void ClearBandTags(std::array<bool, kMaxTag + 1>* seen) {
    for (int tag : {kLowpassWidth, kLowpassHeight, kBandNumber, kBandWidth,
                    kBandHeight, kBandSubband, kBandEncoding,
                    kBandQuantization, kBandScale, kCodingFlags}) {
        (*seen)[tag] = false;
    }
}

struct BandHeaderState {
    std::array<int, kMaxTag + 1> value{};
    std::array<bool, kMaxTag + 1> seen{};
    int channel = 0;
    bool lowpass = false;
};

void ConsumeSubband(const std::uint8_t* data, std::size_t begin, std::size_t end,
                    int packet_index, BandHeaderState* state,
                    std::vector<EntropyBand>* out) {
    if (end - begin < 12) throw std::invalid_argument("short subband chunk");
    if (state->lowpass) {
        if (ReadBe16(data + begin + 4) != kMarker ||
            ReadBe16(data + begin + 6) != kLowpassStartMarker ||
            ReadBe16(data + end - 4) != kMarker ||
            ReadBe16(data + end - 2) != kLowpassEndMarker)
            throw std::invalid_argument("unexpected lowpass band marker");
        if (!state->seen[kLowpassWidth] || !state->seen[kLowpassHeight])
            throw std::invalid_argument("missing lowpass geometry");
        EntropyBand band;
        band.packet = packet_index;
        band.channel = state->channel;
        band.lowpass = true;
        band.width = state->value[kLowpassWidth];
        band.height = state->value[kLowpassHeight];
        band.chunk_offset = begin;
        band.payload_offset = begin + 8;
        band.payload_bytes = end - begin - 12;
        band.trailer_offset = end - 4;
        if (band.width <= 0 || band.height <= 0 ||
            band.payload_bytes != static_cast<std::size_t>(band.width) *
                                     static_cast<std::size_t>(band.height) * 2u)
            throw std::invalid_argument("lowpass storage length mismatch");
        out->push_back(band);
    } else {
        if (ReadBe16(data + begin + 4) != kBandHeader ||
            ReadBe16(data + begin + 6) != 0 ||
            ReadBe16(data + end - 4) != kBandTrailer ||
            ReadBe16(data + end - 2) != 0)
            throw std::invalid_argument("unexpected band header/trailer");
        for (int tag : {kBandNumber, kBandWidth, kBandHeight, kBandSubband,
                        kBandEncoding, kBandQuantization, kBandScale,
                        kCodingFlags}) {
            if (!state->seen[tag])
                throw std::invalid_argument("missing highpass band header tag");
        }
        EntropyBand band;
        band.packet = packet_index;
        band.channel = state->channel;
        band.lowpass = false;
        band.level = state->seen[kWaveletLevel] ? state->value[kWaveletLevel] : 0;
        band.band = state->value[kBandNumber];
        band.subband = state->value[kBandSubband];
        band.width = state->value[kBandWidth];
        band.height = state->value[kBandHeight];
        band.encoding = state->value[kBandEncoding];
        band.quantization = state->value[kBandQuantization];
        band.scale = state->value[kBandScale];
        band.coding_flags = state->value[kCodingFlags];
        band.chunk_offset = begin;
        band.payload_offset = begin + 8;
        band.payload_bytes = end - begin - 12;
        band.trailer_offset = end - 4;
        if (band.width <= 0 || band.height <= 0 || band.band < 1 ||
            band.band > kOrientationCount || band.level < 1 ||
            band.encoding != kBandEncodingRunlengths ||
            band.quantization < 1 ||
            (band.coding_flags & 0xF) != kCodebookSet17 ||
            ((band.coding_flags >> 4) & 1) != 0 ||
            (band.payload_bytes % 4u) != 0)
            throw std::invalid_argument("highpass band outside the frozen encoding contract");
        out->push_back(band);
    }
    ClearBandTags(&state->seen);
}

struct PacketHeader {
    std::array<int, kMaxTag + 1> value{};
    std::array<bool, kMaxTag + 1> seen{};
};

void WalkTags(const std::uint8_t* data, std::size_t begin, std::size_t end,
              int depth, int packet_index, PacketHeader* header,
              BandHeaderState* state, std::vector<EntropyBand>* out) {
    if (depth > 5) throw std::invalid_argument("excessive chunk nesting");
    std::size_t at = begin;
    while (at < end) {
        if (end - at < 4) throw std::invalid_argument("truncated tag");
        const std::int16_t raw_tag = Signed16(ReadBe16(data + at));
        const unsigned value = ReadBe16(data + at + 2);
        const int tag = raw_tag < 0 ? -static_cast<int>(raw_tag) : static_cast<int>(raw_tag);
        const int group = tag & 0xFF00;
        if (raw_tag < 0 && (group == kSubbandChunk || group == kLevelChunk ||
                            group == kSampleChunk)) {
            const std::uint64_t words =
                (static_cast<std::uint64_t>(tag & 0xFF) << 16) | value;
            const std::uint64_t limit = static_cast<std::uint64_t>(at) + 4 + words * 4;
            if (limit > end || limit < at + 4)
                throw std::invalid_argument("size chunk exceeds parent");
            if (group == kSubbandChunk)
                ConsumeSubband(data, at, static_cast<std::size_t>(limit),
                               packet_index, state, out);
            else
                WalkTags(data, at + 4, static_cast<std::size_t>(limit), depth + 1,
                         packet_index, header, state, out);
            at = static_cast<std::size_t>(limit);
            continue;
        }
        if (raw_tag == -kMetadataChunk) {
            const std::uint64_t limit = static_cast<std::uint64_t>(at) + 4 +
                                        static_cast<std::uint64_t>(value) * 4;
            if (limit > end) throw std::invalid_argument("metadata chunk exceeds parent");
            at = static_cast<std::size_t>(limit);
            continue;
        }
        if (depth == 0 && raw_tag == kIndex) {
            if (value != static_cast<unsigned>(kChannelOrder) ||
                at + 4 + 4 * value > end)
                throw std::invalid_argument("invalid three-channel index");
            at += 4 + 4 * value;
            continue;
        }
        if (depth == 0 && IsHeaderTag(tag)) {
            header->value[tag] = static_cast<int>(value);
            header->seen[tag] = true;
        }
        if (tag <= kMaxTag) {
            if (IsBandTag(tag)) state->value[tag] = static_cast<int>(value);
            state->seen[tag] = true;
        }
        if (tag == kChannel) state->channel = static_cast<int>(value);
        else if (tag == kLowpassSubband) state->lowpass = true;
        else if (tag == kBandNumber) state->lowpass = false;
        at += 4;
    }
}

void RequireHeader(const PacketHeader& header, std::vector<EntropyBand>* bands) {
    for (int tag : {kSampleType, kTransformType, kFrameCount, kChannelCount,
                    kWaveletCount, kSubbandCount, kFrameWidth, kFrameHeight,
                    kPrecision, kEncodedFormat}) {
        if (!header.seen[tag]) throw std::invalid_argument("missing sample header tag");
    }
    if (header.value[kSampleType] != kSampleTypeIntra ||
        header.value[kTransformType] != kTransformSpatial ||
        header.value[kFrameCount] != 1 ||
        header.value[kEncodedFormat] != kEncodedFormatRgb444 ||
        header.value[kChannelCount] != kChannelOrder ||
        header.value[kPrecision] != kPrecisionP12 ||
        header.value[kFrameWidth] <= 0 || header.value[kFrameHeight] <= 0 ||
        header.value[kWaveletCount] <= 0 ||
        header.value[kSubbandCount] < 2)
        throw std::invalid_argument("sample outside the RGB444 p12 contract");
    const int frame_width = header.value[kFrameWidth];
    const int frame_height = header.value[kFrameHeight];
    const int num_channels = header.value[kChannelCount];
    const int num_wavelets = header.value[kWaveletCount];
    const int num_subbands = header.value[kSubbandCount];
    if (num_wavelets > 4)
        throw std::invalid_argument("wavelet count outside the spatial contract");
    if (static_cast<int>(bands->size()) != num_channels * num_subbands)
        throw std::invalid_argument("band count differs from declared channels and subbands");

    // Channel layout: each channel has one lowpass and subbands 1..N-1.
    std::vector<std::vector<const EntropyBand*>> by_channel(
        static_cast<std::size_t>(num_channels));
    for (const EntropyBand& band : *bands) {
        if (band.channel < 0 || band.channel >= num_channels)
            throw std::invalid_argument("channel index outside declared channel count");
        by_channel[static_cast<std::size_t>(band.channel)].push_back(&band);
        if (band.lowpass) continue;
        if (band.width != 0 && (frame_width % band.width != 0 ||
                                frame_width / band.width > 16))
            throw std::invalid_argument("band width outside the frame geometry");
        if (band.height != 0 && (frame_height % band.height != 0 ||
                                 frame_height / band.height > 16))
            throw std::invalid_argument("band height outside the frame geometry");
        if (band.level > num_wavelets)
            throw std::invalid_argument("wavelet level outside declared count");
        if (band.subband < 1 || band.subband >= num_subbands)
            throw std::invalid_argument("subband outside declared count");
    }

    // Sorted (level, orientation, subband) mapping and geometry of channel 0.
    using Mapping = std::array<int, 3>;
    std::vector<Mapping> reference_map;
    int reference_lowpass_width = 0, reference_lowpass_height = 0;
    std::array<std::pair<int, int>, 5> reference_level_geometry{};
    for (int channel = 0; channel < num_channels; ++channel) {
        const std::vector<const EntropyBand*>& items =
            by_channel[static_cast<std::size_t>(channel)];
        const EntropyBand* low = nullptr;
        std::vector<const EntropyBand*> high;
        for (const EntropyBand* item : items) {
            if (item->lowpass) {
                if (low) throw std::invalid_argument("duplicate lowpass band");
                low = item;
            } else {
                high.push_back(item);
            }
        }
        if (!low) throw std::invalid_argument("channel lacks its lowpass band");
        if (static_cast<int>(high.size()) != num_subbands - 1)
            throw std::invalid_argument("channel highpass band count mismatch");
        std::vector<int> subbands;
        for (const EntropyBand* item : high) subbands.push_back(item->subband);
        std::sort(subbands.begin(), subbands.end());
        for (int i = 0; i < num_subbands - 1; ++i) {
            if (subbands[static_cast<std::size_t>(i)] != i + 1)
                throw std::invalid_argument("channel highpass subbands are not 1..N-1");
        }
        std::vector<Mapping> mapping;
        std::array<std::array<int, kOrientationCount + 1>, 5> seen_orientation{};
        std::array<std::pair<int, int>, 5> level_geometry{};
        for (const EntropyBand* item : high) {
            int& seen = seen_orientation[static_cast<std::size_t>(item->level)]
                                        [static_cast<std::size_t>(item->band)];
            if (seen) throw std::invalid_argument("duplicate level/orientation in channel");
            seen = 1;
            mapping.push_back(Mapping{{item->level, item->band, item->subband}});
            const std::pair<int, int> geometry(item->width, item->height);
            std::pair<int, int>& stored =
                level_geometry[static_cast<std::size_t>(item->level)];
            if (stored.first == 0) stored = geometry;
            else if (stored != geometry)
                throw std::invalid_argument("level orientation geometry differs");
        }
        for (int level = 1; level <= num_wavelets; ++level) {
            for (int band = 1; band <= kOrientationCount; ++band) {
                if (!seen_orientation[static_cast<std::size_t>(level)]
                                     [static_cast<std::size_t>(band)])
                    throw std::invalid_argument("level lacks LH/HL/HH orientation");
            }
        }
        std::sort(mapping.begin(), mapping.end());
        if (channel == 0) {
            reference_map = mapping;
            reference_lowpass_width = low->width;
            reference_lowpass_height = low->height;
            reference_level_geometry = level_geometry;
        } else {
            if (mapping != reference_map)
                throw std::invalid_argument("level/band/subband mapping differs between channels");
            if (low->width != reference_lowpass_width ||
                low->height != reference_lowpass_height)
                throw std::invalid_argument("channel lowpass geometry differs (not RGB444)");
            if (level_geometry != reference_level_geometry)
                throw std::invalid_argument("channel level geometry differs");
        }
    }
}

// --- Entropy codebook set 17 -------------------------------------------------

struct CodebookEntry {
    std::uint16_t run = 0;      // zero-run length (kind 0)
    std::int32_t magnitude = 0; // codebook magnitude (kind 1)
    std::int8_t kind = 0;       // 0=run, 1=magnitude, 2=band end
};

struct TrieNode {
    std::int32_t child[2];
    std::int32_t leaf;
};

struct Codebook {
    std::vector<TrieNode> nodes;
    std::vector<CodebookEntry> entries;
};

void InsertCode(Codebook* book, Code code, CodebookEntry entry) {
    if (code.size < 1 || code.size > 31 ||
        (code.size < 32 && (code.bits >> code.size) != 0))
        throw std::logic_error("invalid entropy codebook code");
    std::int32_t node = 0;
    for (int i = static_cast<int>(code.size) - 1; i >= 0; --i) {
        if (book->nodes[static_cast<std::size_t>(node)].leaf >= 0)
            throw std::logic_error("entropy codebook prefix collision");
        const int bit = static_cast<int>((code.bits >> i) & 1u);
        std::int32_t next = book->nodes[static_cast<std::size_t>(node)].child[bit];
        if (next < 0) {
            next = static_cast<std::int32_t>(book->nodes.size());
            book->nodes[static_cast<std::size_t>(node)].child[bit] = next;
            book->nodes.push_back(TrieNode{{-1, -1}, -1});
        }
        node = next;
    }
    if (book->nodes[static_cast<std::size_t>(node)].leaf >= 0 ||
        book->nodes[static_cast<std::size_t>(node)].child[0] >= 0 ||
        book->nodes[static_cast<std::size_t>(node)].child[1] >= 0)
        throw std::logic_error("entropy codebook prefix collision");
    book->nodes[static_cast<std::size_t>(node)].leaf =
        static_cast<std::int32_t>(book->entries.size());
    book->entries.push_back(entry);
}

const Codebook& Codebook17() {
    static const Codebook book = [] {
        Codebook built;
        built.nodes.push_back(TrieNode{{-1, -1}, -1});
        // Table17r carries 256 magnitude codes; index 0 is the one-bit zero
        // code, identical to the z1 run code, so only 1..255 are magnitudes.
        for (int index = 1; index < 256; ++index) {
            CodebookEntry entry;
            entry.kind = 1;
            entry.magnitude = index;
            InsertCode(&built, magnitude17[index], entry);
        }
        for (const auto& run : runs17) {
            CodebookEntry entry;
            entry.kind = 0;
            entry.run = static_cast<std::uint16_t>(run.count);
            InsertCode(&built, run.code, entry);
        }
        CodebookEntry end;
        end.kind = 2;
        InsertCode(&built, band_end17, end);
        if (built.entries.size() != size_t{264})
            throw std::logic_error("unexpected entropy codebook size");
        return built;
    }();
    return book;
}

std::int32_t CompandedMagnitude(std::int32_t magnitude) {
    if (magnitude >= 264) return magnitude;
    std::int32_t expanded = magnitude;
    expanded += static_cast<std::int32_t>(
        (std::int64_t{768} * magnitude * magnitude * magnitude) /
        (std::int64_t{256} * 256 * 256));
    return expanded;
}

struct BitReader {
    const std::uint8_t* data;
    std::size_t bytes;
    std::size_t bit = 0;

    int Next() {
        if (bit >= bytes * 8u) throw std::invalid_argument("truncated entropy payload");
        const int value = (data[bit >> 3] >> (7 - (bit & 7))) & 1;
        ++bit;
        return value;
    }
};

DecodedBand DecodeHighpass(const std::uint8_t* payload, std::size_t payload_bytes,
                           const EntropyBand& band) {
    if (!payload) throw std::invalid_argument("missing entropy payload");
    if (band.width <= 0 || band.height <= 0)
        throw std::invalid_argument("invalid entropy band geometry");
    if (band.payload_bytes != payload_bytes || payload_bytes == 0 ||
        payload_bytes % 4u != 0)
        throw std::invalid_argument("entropy payload length mismatch");
    if (band.encoding != kBandEncodingRunlengths)
        throw std::invalid_argument("highpass band encoding is not runlengths");
    if ((band.coding_flags & 0xF) != kCodebookSet17)
        throw std::invalid_argument("unsupported entropy codebook set");
    if (((band.coding_flags >> 4) & 1) != 0)
        throw std::invalid_argument("difference coding is not supported");
    if (band.quantization < 1)
        throw std::invalid_argument("invalid band quantization");
    const std::size_t total = static_cast<std::size_t>(band.width) *
                              static_cast<std::size_t>(band.height);
    const Codebook& book = Codebook17();
    DecodedBand result;
    result.coefficients.assign(total, 0);
    std::size_t position = 0;
    BitReader reader{payload, payload_bytes, 0};
    for (;;) {
        std::int32_t node = 0;
        while (book.nodes[static_cast<std::size_t>(node)].leaf < 0) {
            const int bit = reader.Next();
            const std::int32_t next =
                book.nodes[static_cast<std::size_t>(node)].child[bit];
            if (next < 0) throw std::invalid_argument("invalid entropy code");
            node = next;
        }
        const CodebookEntry& entry =
            book.entries[static_cast<std::size_t>(book.nodes[static_cast<std::size_t>(node)].leaf)];
        if (entry.kind == 2) {
            result.band_end = true;
            break;
        }
        if (entry.kind == 0) {
            if (entry.run == 0 || position + entry.run > total)
                throw std::invalid_argument("entropy zero run exceeds the band");
            position += entry.run;
            continue;
        }
        const int sign = reader.Next();
        if (position >= total)
            throw std::invalid_argument("entropy magnitude exceeds the band");
        const std::int32_t magnitude = CompandedMagnitude(entry.magnitude);
        const std::int32_t symbol = sign ? -magnitude : magnitude;
        const std::int16_t coefficient = ScaleToCoefficient(symbol, band.quantization);
        result.coefficients[position] = coefficient;
        if (coefficient != 0) ++result.nonzero_coefficients;
        ++position;
    }
    if (position != total)
        throw std::invalid_argument("entropy band coefficient count mismatch");
    // The frozen decoder reads whole bytes and then aligns to the 4-byte
    // boundary before the band trailer tag.
    result.consumed_bytes = (reader.bit + 7u) / 8u;
    result.alignment_bytes =
        (result.consumed_bytes + 3u) & ~static_cast<std::size_t>(3);
    if (result.alignment_bytes != payload_bytes)
        throw std::invalid_argument("entropy payload not consumed to the band trailer");
    return result;
}

DecodedBand DecodeLowpass(const std::uint8_t* payload, std::size_t payload_bytes,
                          const EntropyBand& band) {
    if (!payload) throw std::invalid_argument("missing lowpass payload");
    if (band.width <= 0 || band.height <= 0)
        throw std::invalid_argument("invalid lowpass band geometry");
    const std::size_t total = static_cast<std::size_t>(band.width) *
                              static_cast<std::size_t>(band.height);
    if (band.payload_bytes != payload_bytes || payload_bytes != total * 2u)
        throw std::invalid_argument("lowpass payload length mismatch");
    DecodedBand result;
    result.coefficients.resize(total);
    for (std::size_t i = 0; i < total; ++i) {
        const std::int16_t sample =
            Signed16(ReadBe16(payload + i * 2u));
        result.coefficients[i] = sample;
        if (sample != 0) ++result.nonzero_coefficients;
    }
    result.consumed_bytes = payload_bytes;
    result.alignment_bytes = payload_bytes;
    result.band_end = false;
    return result;
}

// --- SHA-256 ----------------------------------------------------------------

std::uint32_t Rotr(std::uint32_t x, std::uint32_t n) {
    return (x >> n) | (x << (32 - n));
}

std::string Sha256Bytes(const std::uint8_t* data, std::size_t len) {
    static const std::uint32_t K[64] = {
        0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
        0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
        0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
        0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
        0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
        0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
        0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
        0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2};
    std::uint32_t h[8] = {
        0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,
        0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19};
    const std::uint64_t bitlen = static_cast<std::uint64_t>(len) * 8;
    std::vector<std::uint8_t> message(data, data + len);
    message.push_back(0x80);
    while ((message.size() % 64u) != 56u) message.push_back(0);
    for (int i = 7; i >= 0; --i)
        message.push_back(static_cast<std::uint8_t>(bitlen >> (i * 8)));
    for (std::size_t off = 0; off < message.size(); off += 64u) {
        std::uint32_t w[64];
        for (int i = 0; i < 16; ++i)
            w[i] = (static_cast<std::uint32_t>(message[off + 4 * i]) << 24) |
                   (static_cast<std::uint32_t>(message[off + 4 * i + 1]) << 16) |
                   (static_cast<std::uint32_t>(message[off + 4 * i + 2]) << 8) |
                   static_cast<std::uint32_t>(message[off + 4 * i + 3]);
        for (int i = 16; i < 64; ++i) {
            const std::uint32_t s0 =
                Rotr(w[i - 15], 7) ^ Rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
            const std::uint32_t s1 =
                Rotr(w[i - 2], 17) ^ Rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16] + s0 + w[i - 7] + s1;
        }
        std::uint32_t a = h[0], b = h[1], c = h[2], d = h[3];
        std::uint32_t e = h[4], f = h[5], g = h[6], hh = h[7];
        for (int i = 0; i < 64; ++i) {
            const std::uint32_t s1 =
                Rotr(e, 6) ^ Rotr(e, 11) ^ Rotr(e, 25);
            const std::uint32_t ch = (e & f) ^ ((~e) & g);
            const std::uint32_t t1 = hh + s1 + ch + K[i] + w[i];
            const std::uint32_t s0 =
                Rotr(a, 2) ^ Rotr(a, 13) ^ Rotr(a, 22);
            const std::uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
            hh = g; g = f; f = e; e = d + t1;
            d = c; c = b; b = a; a = t1 + s0 + maj;
        }
        h[0] += a; h[1] += b; h[2] += c; h[3] += d;
        h[4] += e; h[5] += f; h[6] += g; h[7] += hh;
    }
    static const char* hex = "0123456789abcdef";
    std::string out(64, '0');
    for (int i = 0; i < 8; ++i)
        for (int shift = 28; shift >= 0; shift -= 4)
            out[static_cast<std::size_t>(i * 8 + (28 - shift) / 4)] =
                hex[(h[i] >> shift) & 15];
    return out;
}

} // namespace

SampleScan ScanRgb444Sample(const std::uint8_t* data, std::size_t size) {
    if (!data || size < 12 || std::memcmp(data, "RIFF", 4) != 0 ||
        std::memcmp(data + 8, "AVI ", 4) != 0)
        throw std::invalid_argument("not a RIFF/AVI file");
    const std::uint64_t riff_end =
        static_cast<std::uint64_t>(8) + (static_cast<unsigned>(data[4]) |
            (static_cast<unsigned>(data[5]) << 8) |
            (static_cast<unsigned>(data[6]) << 16) |
            (static_cast<unsigned>(data[7]) << 24));
    if (riff_end > size || riff_end < 12)
        throw std::invalid_argument("truncated RIFF container");
    SampleScan scan;
    const std::size_t limit = static_cast<std::size_t>(riff_end);

    // Iterative RIFF walk: nested LIST chunks are pushed with their end.
    struct Span { std::size_t begin; std::size_t end; };
    std::vector<Span> stack;
    stack.push_back(Span{12, limit});
    while (!stack.empty()) {
        const std::size_t at = stack.back().begin;
        const std::size_t end = stack.back().end;
        if (at == end) { stack.pop_back(); continue; }
        if (end - at < 8) throw std::invalid_argument("truncated RIFF chunk header");
        const std::uint32_t chunk_size = static_cast<std::uint32_t>(data[at + 4]) |
            (static_cast<std::uint32_t>(data[at + 5]) << 8) |
            (static_cast<std::uint32_t>(data[at + 6]) << 16) |
            (static_cast<std::uint32_t>(data[at + 7]) << 24);
        const std::size_t payload = at + 8;
        if (chunk_size > end - payload)
            throw std::invalid_argument("RIFF chunk exceeds parent");
        const std::size_t next = payload + chunk_size + (chunk_size & 1u);
        stack.back().begin = next > end ? end : next;
        if (std::memcmp(data + at, "LIST", 4) == 0) {
            if (chunk_size < 4) throw std::invalid_argument("short LIST chunk");
            stack.push_back(Span{payload + 4, payload + chunk_size});
        } else if (std::memcmp(data + at, "00dc", 4) == 0 ||
                   std::memcmp(data + at, "00db", 4) == 0) {
            if (chunk_size == 0) throw std::invalid_argument("empty video chunk");
            scan.packets.emplace_back(data + payload, data + payload + chunk_size);
        }
    }
    if (scan.packets.empty())
        throw std::invalid_argument("no compressed video chunk");

    for (std::size_t index = 0; index < scan.packets.size(); ++index) {
        const std::vector<std::uint8_t>& packet = scan.packets[index];
        PacketHeader header;
        BandHeaderState state;
        std::vector<EntropyBand> bands;
        WalkTags(packet.data(), 0, packet.size(), 0, static_cast<int>(index),
                 &header, &state, &bands);
        RequireHeader(header, &bands);
        for (EntropyBand& band : bands) {
            band.packet = static_cast<int>(index);
            scan.bands.push_back(band);
        }
    }
    return scan;
}

DecodedBand DecodeEntropyBand(const std::uint8_t* payload, std::size_t payload_bytes,
                              const EntropyBand& band) {
    if (band.lowpass)
        return DecodeLowpass(payload, payload_bytes, band);
    return DecodeHighpass(payload, payload_bytes, band);
}

std::string Sha256Hex(const std::uint8_t* data, std::size_t size) {
    if (!data && size != 0) throw std::invalid_argument("missing hash data");
    static const std::uint8_t empty = 0;
    return Sha256Bytes(size == 0 ? &empty : data, size);
}

std::string Sha256Hex(const std::int16_t* samples, std::size_t count) {
    if (!samples && count != 0) throw std::invalid_argument("missing hash samples");
    std::vector<std::uint8_t> bytes(count * 2u);
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint16_t value = static_cast<std::uint16_t>(samples[i]);
        bytes[i * 2u] = static_cast<std::uint8_t>(value & 0xFFu);
        bytes[i * 2u + 1u] = static_cast<std::uint8_t>(value >> 8);
    }
    return Sha256Bytes(bytes.data(), bytes.size());
}

}}} // namespace hypercine::rgb444::reference
