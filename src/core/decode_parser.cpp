// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

#include "hypercine/decode_entropy_cuda.h"
#include "decode_cpu.h"
#include <cstring>
#include <sstream>

namespace HyperCine {

namespace {

inline uint16_t ReadBE16(const uint8_t* p) {
    return static_cast<uint16_t>((static_cast<uint16_t>(p[0]) << 8) | static_cast<uint16_t>(p[1]));
}

inline uint32_t ReadBE32(const uint8_t* p) {
    return (uint32_t(ReadBE16(p)) << 16) | ReadBE16(p + 2);
}

inline uint32_t ReadLE32(const uint8_t* p) {
    return static_cast<uint32_t>(p[0]) |
           (static_cast<uint32_t>(p[1]) << 8) |
           (static_cast<uint32_t>(p[2]) << 16) |
           (static_cast<uint32_t>(p[3]) << 24);
}

// CineForm tag definitions
constexpr uint16_t TAG_ZERO = 0;
constexpr uint16_t TAG_SAMPLE = 1;
constexpr uint16_t TAG_INDEX = 2;
constexpr uint16_t TAG_MARKER = 4;
constexpr uint16_t TAG_TRANSFORM_TYPE = 10;
constexpr uint16_t TAG_NUM_FRAMES = 11;
constexpr uint16_t TAG_NUM_CHANNELS = 12;
constexpr uint16_t TAG_NUM_WAVELETS = 13;
constexpr uint16_t TAG_NUM_SUBBANDS = 14;
constexpr uint16_t TAG_NUM_SPATIAL = 15;
constexpr uint16_t TAG_FIRST_WAVELET = 16;
constexpr uint16_t TAG_GROUP_TRAILER = 18;
constexpr uint16_t TAG_FRAME_TYPE = 19;
constexpr uint16_t TAG_FRAME_WIDTH = 20;
constexpr uint16_t TAG_FRAME_HEIGHT = 21;
constexpr uint16_t TAG_FRAME_FORMAT = 22;
constexpr uint16_t TAG_FRAME_TRAILER = 24;
constexpr uint16_t TAG_LOWPASS_SUBBAND = 25;
constexpr uint16_t TAG_NUM_LEVELS = 26;
constexpr uint16_t TAG_LOWPASS_WIDTH = 27;
constexpr uint16_t TAG_LOWPASS_HEIGHT = 28;
constexpr uint16_t TAG_MARGIN_TOP = 29;
constexpr uint16_t TAG_MARGIN_RIGHT = 32;
constexpr uint16_t TAG_PIXEL_OFFSET = 33;
constexpr uint16_t TAG_QUANTIZATION = 34;
constexpr uint16_t TAG_PIXEL_DEPTH = 35;
constexpr uint16_t TAG_LOWPASS_TRAILER = 36;
constexpr uint16_t TAG_WAVELET_TYPE = 37;
constexpr uint16_t TAG_WAVELET_NUMBER = 38;
constexpr uint16_t TAG_WAVELET_LEVEL = 39;
constexpr uint16_t TAG_NUM_BANDS = 40;
constexpr uint16_t TAG_HIGHPASS_WIDTH = 41;
constexpr uint16_t TAG_HIGHPASS_HEIGHT = 42;
constexpr uint16_t TAG_LOWPASS_BORDER = 43;
constexpr uint16_t TAG_HIGHPASS_BORDER = 44;
constexpr uint16_t TAG_LOWPASS_SCALE = 45;
constexpr uint16_t TAG_LOWPASS_DIVISOR = 46;
constexpr uint16_t TAG_BAND_NUMBER = 48;
constexpr uint16_t TAG_BAND_WIDTH = 49;
constexpr uint16_t TAG_BAND_HEIGHT = 50;
constexpr uint16_t TAG_BAND_SUBBAND = 51;
constexpr uint16_t TAG_BAND_ENCODING = 52;
constexpr uint16_t TAG_BAND_QUANTIZATION = 53;
constexpr uint16_t TAG_BAND_SCALE = 54;
constexpr uint16_t TAG_BAND_HEADER = 55;
constexpr uint16_t TAG_BAND_TRAILER = 56;
constexpr uint16_t TAG_CHANNEL = 62;
constexpr uint16_t TAG_INTERLACED_FLAGS = 63;
constexpr uint16_t TAG_PROTECTION_FLAGS = 64;
constexpr uint16_t TAG_PICTURE_ASPECT_X = 65;
constexpr uint16_t TAG_PICTURE_ASPECT_Y = 66;
constexpr uint16_t TAG_SAMPLE_FLAGS = 68;
constexpr uint16_t TAG_FRAME_NUMBER = 69;
constexpr uint16_t TAG_PRECISION = 70;
constexpr uint16_t TAG_INPUT_FORMAT = 71;
constexpr uint16_t TAG_VERSION = 79;
constexpr uint16_t TAG_QUALITY_L = 80;
constexpr uint16_t TAG_QUALITY_H = 81;
constexpr uint16_t TAG_PRESCALE = 83;
constexpr uint16_t TAG_ENCODED_FORMAT = 84;
constexpr uint16_t TAG_DISPLAY_HEIGHT = 85;
constexpr uint16_t TAG_ENCODED_COLORSPACE = 91;
constexpr uint16_t TAG_ENCODED_CHANNELS = 92;
constexpr uint16_t TAG_ENCODED_CHANNEL_NUMBER = 93;
constexpr uint16_t TAG_BAND_CODING_FLAGS = 72;
constexpr uint16_t TAG_PEAK_LEVEL = 74;
constexpr uint16_t TAG_PEAK_TABLE_OFFSET_L = 75;
constexpr uint16_t TAG_PEAK_TABLE_OFFSET_H = 76;
constexpr uint16_t TAG_PEAK_TABLE = 0x4001;
constexpr uint16_t TAG_METADATA = 0x4002;
constexpr uint16_t TAG_SUBBAND_SIZE = 0x2000;
constexpr uint16_t TAG_LEVEL_SIZE = 0x2100;
constexpr uint16_t TAG_SAMPLE_SIZE = 0x2200;
constexpr uint16_t TAG_UNCOMPRESS = 0x2300;
constexpr uint16_t TAG_CHUNK = 0x4000;
constexpr uint16_t TAG_CUSTOM_CHUNK24BIT = 0x6000;
constexpr uint16_t TAG_METADATA_LARGE = 0x6000;

constexpr uint16_t MARKER_LOWPASS_START = 0x0F0F;
constexpr uint16_t MARKER_LOWPASS_HEADER = 0x1A4A;
constexpr uint16_t MARKER_LEVEL_HEADER = 0x0D0D;
constexpr uint16_t MARKER_BAND_HEADER = 0x0E0E;
constexpr uint16_t SAMPLE_GROUP = 9; // Legacy GOP1 intra group framing.
constexpr uint16_t SAMPLE_CHANNEL = 3;
// Upstream color.h writes the positive input-format tag for formats >= 100.
constexpr uint16_t INPUT_FORMAT_TAG_REQUIRED = 100;
constexpr unsigned CPU_LOWPASS_FIELDS = (1u << (TAG_PIXEL_DEPTH - TAG_LOWPASS_SUBBAND + 1)) - 1;
constexpr unsigned CPU_STAGE_FIELDS = (1u << (TAG_LOWPASS_DIVISOR - TAG_WAVELET_TYPE + 1)) - 1;
constexpr uint32_t LOWPASS_TRAILER_WORD = 0x4B1B0400;
constexpr uint32_t HIGHPASS_TRAILER_WORD = 0x00003800;

} // anonymous namespace

static bool ParseSample(
    const uint8_t* compressed_data,
    size_t compressed_size,
    int pixel_format_channeloffset,
    std::vector<GpuEntropyBandDescriptor>& out_bands,
    std::string* out_error,
    bool strict,
    DecodeError* status = nullptr,
    bool cpu_host = false
) {
    out_bands.clear();
    if (status) *status = DecodeError::InvalidSample;

    if (!compressed_data || compressed_size < 32) {
        if (out_error) *out_error = "compressed sample is null or too small";
        return false;
    }

    size_t pos = 0;

    int frame_width = 0;
    int frame_height = 0;
    int frame_channels = 3;
    int precision = 10;
    bool is_progressive = !strict;

    auto reject = [&](const char* message, DecodeError error = DecodeError::InvalidSample) {
        if (status) *status = error;
        if (out_error) *out_error = message;
        return false;
    };
    std::array<bool, 96> cpu_seen{};
    int display_height = 0;
    bool cpu_sample_extent = false;
    bool cpu_frame_trailer = false;
    std::array<uint32_t, 3> cpu_channel_sizes{};
    size_t cpu_channel_end = 0;
    unsigned lowpass_fields = 0;
    unsigned stage_fields = 0;
    int highpass_fields = 0;
    int level_end_band = 0;
    size_t cpu_level_end = 0;
    bool cpu_encoded_channels = false;
    bool cpu_encoded_channel_number = false;
    int cpu_encoded_channel_count = 0;
    int cpu_encoded_channel_index = -1;

    int current_channel = 0;
    int current_level = 2;
    int current_band = 0;
    int current_subband = 0;

    int lowpass_width = 0;
    int lowpass_height = 0;
    int highpass_width = 0;
    int highpass_height = 0;

    int band_width = 0;
    int band_height = 0;
    int band_quant = 1;
    int band_encoding = 3; // BAND_ENCODING_RUNLENGTHS = 3

    int active_codebook = 0;
    bool diff_coding = false;

    bool has_peak_table = false;
    uint32_t peak_offset = 0;
    size_t peak_base = 0;
    int peak_level = 0;

    while (pos + 4 <= compressed_size) {
        const size_t tag_pos = pos;
        uint16_t raw_tag = ReadBE16(compressed_data + pos);
        uint16_t val = ReadBE16(compressed_data + pos + 2);
        pos += 4;

        int16_t stag = static_cast<int16_t>(raw_tag);
        uint16_t tag = (stag < 0) ? static_cast<uint16_t>(-stag) : static_cast<uint16_t>(stag);

        if (cpu_host) {
            constexpr auto unsupported = DecodeError::UnsupportedEncodingMode;
            const auto one = [&](uint16_t t) {
                if (cpu_seen[t] || !out_bands.empty()) return false;
                cpu_seen[t] = true;
                return true;
            };
            if (tag_pos == 0 && (raw_tag != TAG_SAMPLE || val != SAMPLE_GROUP))
                return reject("expected mandatory legacy CFHD group sample", unsupported);
            if (tag_pos == 4 && raw_tag != TAG_INDEX) return reject("expected mandatory CPU channel index");
            if (cpu_frame_trailer) return reject("bytes after CPU frame trailer");

            // Channel index entries are BE byte lengths of the channel bodies:
            // from the lowpass header (including its marker, when present) through
            // the final level trailer. Neither inter-channel header word counts.
            if (cpu_channel_end && tag_pos >= cpu_channel_end) {
                const bool next = current_channel < 2;
                if (out_bands.size() != size_t(current_channel + 1) * 10 || cpu_level_end ||
                    (tag_pos == cpu_channel_end
                        ? raw_tag != (next ? TAG_SAMPLE : TAG_FRAME_TRAILER)
                        : !next || tag_pos - cpu_channel_end != 4 || raw_tag != TAG_CHANNEL))
                    return reject("CPU channel extent does not match packet boundary");
            }
            const auto open_channel = [&](size_t start, size_t channel) {
                const size_t bytes = cpu_channel_sizes[channel];
                if (!bytes || bytes > compressed_size - start) return false;
                cpu_channel_end = start + bytes;
                return true;
            };
            const auto at_stage_header = [&](size_t bands) {
                const size_t subbands = bands % 10;
                return !cpu_level_end && (subbands == 1 || subbands == 4 || subbands == 7);
            };
            const size_t parsed = out_bands.size();
            if (tag >= TAG_LOWPASS_SUBBAND && tag <= TAG_PIXEL_DEPTH) {
                const unsigned bit = 1u << (tag - TAG_LOWPASS_SUBBAND);
                if (raw_tag != tag || (lowpass_fields & bit) || parsed % 10 ||
                    (!lowpass_fields && tag != TAG_LOWPASS_SUBBAND) ||
                    (tag == TAG_NUM_LEVELS && val != 3) ||
                    (tag == TAG_QUANTIZATION && val != 1) || (tag == TAG_PIXEL_DEPTH && val != 16) ||
                    ((tag == TAG_LOWPASS_SUBBAND || tag == TAG_PIXEL_OFFSET ||
                      (tag >= TAG_MARGIN_TOP && tag <= TAG_MARGIN_RIGHT)) && val != 0))
                    return reject("invalid CPU lowpass fields");
                if (!cpu_channel_end && !open_channel(tag_pos, 0)) return reject("invalid first CPU channel extent");
                lowpass_fields |= bit;
            } else if (tag >= TAG_WAVELET_TYPE && tag <= TAG_LOWPASS_DIVISOR) {
                const unsigned bit = 1u << (tag - TAG_WAVELET_TYPE);
                if (raw_tag != tag || !at_stage_header(parsed) || (stage_fields & bit))
                    return reject("missing context or duplicate CPU stage declaration");
                const int level = 3 - int((parsed % 10 - 1) / 3);
                unsigned expected = 0;
                switch (tag) {
                    case TAG_WAVELET_TYPE: expected = level == 1 ? 5 : 3; break;
                    case TAG_WAVELET_NUMBER:
                    case TAG_WAVELET_LEVEL: expected = level; break;
                    case TAG_NUM_BANDS: expected = 4; break; // LL plus three highpass bands.
                    case TAG_HIGHPASS_WIDTH:
                        expected = (current_channel == 0 ? frame_width : frame_width / 2) >> level;
                        break;
                    case TAG_HIGHPASS_HEIGHT: expected = frame_height >> level; break;
                    default: break; // No borders or alternate LL divisor in this profile.
                }
                // The required LL scale field is legacy bookkeeping, not a reconstruction
                // parameter for this p10 inverse (which uses the validated prescale table).
                if ((tag != TAG_LOWPASS_SCALE && val != expected) ||
                    ((tag == TAG_HIGHPASS_WIDTH || tag == TAG_HIGHPASS_HEIGHT) && !val))
                    return reject("contradictory CPU stage declaration");
                stage_fields |= bit;
            } else switch (tag) {
                case TAG_SAMPLE:
                    if (tag_pos && (raw_tag != TAG_SAMPLE || val != SAMPLE_CHANNEL || !cpu_channel_end ||
                                    tag_pos != cpu_channel_end || current_channel >= 2))
                        return reject("invalid CPU channel sample tag");
                    break;
                case TAG_INDEX:
                    if (tag_pos != 4 || val != cpu_channel_sizes.size() || !one(tag) ||
                        cpu_channel_sizes.size() * 4 > compressed_size - pos)
                        return reject("invalid CPU channel index");
                    for (size_t i = 0; i < cpu_channel_sizes.size(); ++i) {
                        const auto bytes = ReadBE32(compressed_data + pos + i * 4);
                        if (!bytes || (bytes & 3) || bytes > compressed_size)
                            return reject("invalid CPU channel index length");
                        cpu_channel_sizes[i] = bytes;
                    }
                    break;
                case TAG_FRAME_WIDTH:
                case TAG_FRAME_HEIGHT:
                    if (cpu_channel_end || raw_tag != tag || !one(tag)) return reject("invalid CPU geometry tag");
                    break;
                case TAG_FRAME_FORMAT:
                    if (cpu_channel_end || raw_tag != tag || !one(tag) || val != 2)
                        return reject("unsupported legacy CPU frame format", unsupported);
                    break;
                case TAG_DISPLAY_HEIGHT:
                    if (cpu_channel_end || !one(tag)) return reject("duplicate or late CPU display height");
                    display_height = val;
                    break;
                case TAG_TRANSFORM_TYPE:
                case TAG_NUM_FRAMES:
                case TAG_NUM_CHANNELS:
                case TAG_NUM_WAVELETS:
                case TAG_NUM_SUBBANDS:
                case TAG_NUM_SPATIAL:
                case TAG_FIRST_WAVELET:
                case TAG_SAMPLE_FLAGS:
                case TAG_PRECISION:
                case TAG_ENCODED_FORMAT:
                case TAG_PRESCALE: {
                    const unsigned expected = tag == TAG_TRANSFORM_TYPE ? 0u :
                        tag == TAG_NUM_SUBBANDS || tag == TAG_PRECISION ? 10u :
                        tag == TAG_NUM_SPATIAL ? 2u : tag == TAG_PRESCALE ? 0x2000u :
                        tag == TAG_NUM_CHANNELS || tag == TAG_NUM_WAVELETS || tag == TAG_FIRST_WAVELET ? 3u : 1u;
                    // The pinned GoPro encoder writes the prescale table as an optional tag.
                    if (cpu_channel_end || (tag != TAG_PRESCALE && raw_tag != tag) || val != expected || !one(tag))
                        return reject("unsupported CPU picture profile", unsupported);
                    break;
                }
                case TAG_CHANNEL:
                    if (raw_tag != tag || !cpu_channel_end || tag_pos != cpu_channel_end + 4 ||
                        val != current_channel + 1 || val > 2 || !open_channel(pos, val))
                        return reject("invalid CPU channel boundary");
                    break;
                case TAG_MARKER:
                    if (raw_tag != tag) return reject("optional CPU marker");
                    if (val == MARKER_LOWPASS_HEADER && !lowpass_fields && !(parsed % 10)) {
                        if (!cpu_channel_end && !open_channel(tag_pos, 0))
                            return reject("invalid first CPU channel extent");
                    } else if (!(val == MARKER_LEVEL_HEADER && at_stage_header(parsed) && !stage_fields) &&
                               !(val == MARKER_BAND_HEADER && cpu_level_end && !highpass_fields)) {
                        return reject("unexpected CPU debug marker");
                    }
                    break;
                case TAG_BAND_NUMBER:
                case TAG_BAND_SUBBAND:
                case TAG_BAND_WIDTH:
                case TAG_BAND_HEIGHT:
                case TAG_BAND_ENCODING:
                case TAG_BAND_QUANTIZATION:
                case TAG_BAND_CODING_FLAGS: {
                    const int bit = 1 << (tag == TAG_BAND_CODING_FLAGS ? 6 : tag - TAG_BAND_NUMBER);
                    if (raw_tag != tag || !cpu_level_end || (highpass_fields & bit))
                        return reject("invalid CPU highpass field");
                    if ((tag == TAG_BAND_ENCODING && val != 3) || (tag == TAG_BAND_CODING_FLAGS && val != 1))
                        return reject("unsupported CPU highpass fields", unsupported);
                    highpass_fields |= bit;
                    break;
                }
                case TAG_BAND_SCALE:
                    // Advisory legacy band scale (54): optional, value unused; band
                    // quantization is the p10 dequantization input.
                    if (raw_tag != tag || !cpu_level_end || !highpass_fields)
                        return reject("out-of-context CPU band scale");
                    break;
                case TAG_INTERLACED_FLAGS:
                    // Optional interlaced flags (63): only progressive (zero) is in profile.
                    if (cpu_channel_end || !one(tag) || val)
                        return reject("unsupported CPU interlaced flags", unsupported);
                    break;
                case TAG_PROTECTION_FLAGS:     // 64: copy protection bits
                case TAG_PICTURE_ASPECT_X:     // 65: picture aspect numerator
                case TAG_PICTURE_ASPECT_Y:     // 66: picture aspect denominator
                case TAG_FRAME_NUMBER:         // 69: display-order number
                case TAG_VERSION:              // 79: encoder version
                case TAG_QUALITY_L:            // 80: requested quality
                case TAG_QUALITY_H:            // 81: requested quality flags
                case TAG_ENCODED_COLORSPACE:   // 91: display colorspace hint
                    // Optional-signed sample metadata before the channels. Values do
                    // not affect coded, unconverted Y/Cb/Cr samples; an unsigned or
                    // in-channel occurrence is not silently ignored.
                    if (cpu_channel_end || raw_tag == tag) return reject("invalid CPU advisory tag");
                    continue;
                case TAG_INPUT_FORMAT:         // 71: external input format hint
                    // Optional-signed, except the upstream writer makes this tag
                    // positive (required) for input formats at or above 100. The
                    // profile still requires the encoded format (+84) to be 1.
                    if (cpu_channel_end || (raw_tag == tag && val < INPUT_FORMAT_TAG_REQUIRED))
                        return reject("invalid CPU advisory tag");
                    continue;
                case TAG_ENCODED_CHANNELS:      // 92: encoded video channel count
                case TAG_ENCODED_CHANNEL_NUMBER: // 93: encoded video channel index
                    // Optional-signed channel metadata before the channels only.
                    // Values are advisory; the decoder does not expose channel identity.
                    if (cpu_channel_end || raw_tag == tag)
                        return reject("invalid CPU channel metadata tag");
                    if (tag == TAG_ENCODED_CHANNELS) {
                        if (cpu_encoded_channels || val < 1 || val > 2)
                            return reject("invalid CPU channel metadata tag");
                        cpu_encoded_channels = true;
                        cpu_encoded_channel_count = val;
                    } else {
                        if (cpu_encoded_channel_number || val > 1)
                            return reject("invalid CPU channel metadata tag");
                        cpu_encoded_channel_number = true;
                        cpu_encoded_channel_index = val;
                    }
                    continue;
                case TAG_FRAME_TRAILER:
                    if (raw_tag != tag || val || parsed != 30 || pos != compressed_size || tag_pos != cpu_channel_end)
                        return reject("invalid CPU frame trailer");
                    cpu_frame_trailer = true;
                    break;
                default: {
                    const size_t words = (size_t(tag & 0xff) << 16) | val;
                    switch (tag & 0xff00) {
                        case TAG_SAMPLE_SIZE:
                            if (cpu_sample_extent || cpu_channel_end || words * 4 != compressed_size - pos)
                                return reject("invalid CPU sample extent");
                            cpu_sample_extent = true;
                            break;
                        case TAG_LEVEL_SIZE:
                            if (!at_stage_header(parsed) || stage_fields != CPU_STAGE_FIELDS ||
                                !words || !cpu_channel_end || pos > cpu_channel_end || words * 4 > cpu_channel_end - pos)
                                return reject("invalid CPU level extent or incomplete stage declaration");
                            cpu_level_end = pos + words * 4;
                            level_end_band = int(parsed) + 3;
                            stage_fields = 0;
                            break;
                        case TAG_SUBBAND_SIZE:
                            break; // Parsed below, including its payload and trailer.
                        default: {
                            // Optional-signed opaque metadata chunks: 0x4002 (16-bit
                            // size field) and 0x60xx (24-bit size field), in 4-byte
                            // words. The payload is advisory, but the extent must
                            // stay in bounds.
                            if (raw_tag == tag || cpu_channel_end ||
                                (tag != TAG_METADATA && (tag & 0xff00) != TAG_METADATA_LARGE))
                                return reject("unsupported CPU packet tag", unsupported);
                            const size_t bytes = (tag == TAG_METADATA ? size_t(val) : words) * 4;
                            if (bytes > compressed_size - pos) return reject("invalid CPU metadata extent");
                            pos += bytes;
                            continue;
                        }
                    }
                }
            }
            if (cpu_level_end && pos > cpu_level_end) return reject("CPU level extent exceeded");
        }

        // Check for chunk tags
        if (tag == TAG_INDEX) {
            size_t n = static_cast<size_t>(val) * 4;
            if (pos + n > compressed_size) {
                if (out_error) *out_error = "TAG_INDEX size exceeds sample bounds";
                return false;
            }
            pos += n;
            continue;
        }

        // Subband size chunk tag
        if ((tag & 0xff00) == TAG_SUBBAND_SIZE) {
            size_t chunk_bytes = ((static_cast<size_t>(tag & 0xff) << 16) | val) * 4;
            if (chunk_bytes < 4 || chunk_bytes > compressed_size - pos) {
                if (out_error) *out_error = "TAG_SUBBAND_SIZE exceeds sample bounds";
                return false;
            }

            if (cpu_host) {
                const size_t limit = cpu_level_end ? cpu_level_end : cpu_channel_end;
                if (pos > limit || chunk_bytes > limit - pos) return reject("CPU subband exceeds level or channel");
            }

            // Immediately following TAG_SUBBAND_SIZE is the tag for the subband header
            if (pos + 4 > compressed_size) {
                if (out_error) *out_error = "truncated subband header";
                return false;
            }

            uint16_t sub_raw_tag = ReadBE16(compressed_data + pos);
            uint16_t sub_val = ReadBE16(compressed_data + pos + 2);
            pos += 4;

            int16_t sub_stag = static_cast<int16_t>(sub_raw_tag);
            uint16_t sub_tag = (sub_stag < 0) ? static_cast<uint16_t>(-sub_stag) : static_cast<uint16_t>(sub_stag);

            if (cpu_host && out_bands.size() >= 30) return reject("too many CPU bands");
            if (sub_tag == TAG_MARKER && sub_val == MARKER_LOWPASS_START) {
                // Lowpass band (deepest LL, subband 0)
                if (cpu_host && (lowpass_width < 1 || lowpass_height < 1 ||
                                 lowpass_width > CpuHostMaximumWidth / 8 || lowpass_height > CpuHostMaximumHeight / 8))
                    return reject("CPU lowpass geometry exceeds bounds");
                GpuEntropyBandDescriptor desc{};
                desc.payload_offset = pos;
                desc.channel = current_channel;
                desc.level = 2; // Deepest LL is Level 2
                desc.band = 0;  // LL band
                desc.subband = 0;
                desc.width = lowpass_width;
                desc.height = lowpass_height;
                desc.pitch_bytes = (static_cast<size_t>(lowpass_width) * sizeof(int16_t) + 15) & ~size_t(15);
                desc.pitch_samples = desc.pitch_bytes / sizeof(int16_t);
                desc.coefficient_count = static_cast<size_t>(lowpass_height) * desc.pitch_samples;

                size_t expected_ll_bytes = static_cast<size_t>(lowpass_width) * lowpass_height * sizeof(int16_t);
                if (strict && expected_ll_bytes > chunk_bytes - 4) {
                    if (out_error) *out_error = "lowpass dimensions exceed declared chunk";
                    return false;
                }
                if (cpu_host) {
                    // Tightly packed words, then one zero word only for an
                    // odd sample count. Keep it outside the LL descriptor.
                    const size_t padded = (expected_ll_bytes + 3) & ~size_t(3);
                    if (lowpass_fields != CPU_LOWPASS_FIELDS || out_bands.size() % 10 ||
                        cpu_level_end || highpass_fields || sub_raw_tag != TAG_MARKER ||
                        padded + 8 != chunk_bytes ||
                        (padded != expected_ll_bytes && ReadBE16(compressed_data + pos + expected_ll_bytes) != 0) ||
                        ReadLE32(compressed_data + pos + padded) != LOWPASS_TRAILER_WORD)
                        return reject("invalid CPU lowpass framing");
                }
                lowpass_fields = 0;
                desc.payload_bytes = static_cast<uint32_t>(expected_ll_bytes);
                desc.safe_upper_bound = static_cast<uint32_t>(chunk_bytes - 4);
                desc.method = BandEncodingMethod::LowPass16S;
                desc.precision = precision;
                desc.prescale = 0;
                desc.channel_offset = cpu_host ? CpuHostLowpassBias(lowpass_width) : pixel_format_channeloffset;
                desc.quantization = 1;

                if (pos + desc.payload_bytes > compressed_size) {
                    if (out_error) *out_error = "lowpass payload extends beyond sample buffer";
                    return false;
                }

                out_bands.push_back(desc);
                current_subband = 1;
                pos += (chunk_bytes - 4);
            }
            else if (sub_tag == TAG_BAND_HEADER) {
                if (strict && band_encoding != 3) {
                    if (out_error) *out_error = "unsupported highpass encoding";
                    return false;
                }
                // Highpass VLC band (subband 1..9)
                if (chunk_bytes < 8) {
                    if (out_error) *out_error = "subband chunk size too small for highpass band";
                    return false;
                }

                uint32_t vlc_payload_bytes = static_cast<uint32_t>(chunk_bytes - 8);
                size_t trailer_pos = pos + vlc_payload_bytes;

                if (trailer_pos + 4 > compressed_size) {
                    if (out_error) *out_error = "highpass payload trailer exceeds sample buffer";
                    return false;
                }

                uint32_t trailer_word = ReadLE32(compressed_data + trailer_pos);
                if (trailer_word != HIGHPASS_TRAILER_WORD) {
                    if (out_error) {
                        std::ostringstream ss;
                        ss << "highpass band " << current_subband << " trailer mismatch: 0x"
                           << std::hex << trailer_word << " expected 0x" << HIGHPASS_TRAILER_WORD;
                        *out_error = ss.str();
                    }
                    return false;
                }

                // Standard CineForm subband mapping for 3-level spatial wavelet:
                // Subbands 0..3: Level 2 (bands 0, 1, 2, 3)
                // Subbands 4..6: Level 1 (bands 1, 2, 3)
                // Subbands 7..9: Level 0 (bands 1, 2, 3)
                static const int kSubbandWaveletIndex[10] = {2, 2, 2, 2, 1, 1, 1, 0, 0, 0};
                static const int kSubbandBandIndex[10]    = {0, 1, 2, 3, 1, 2, 3, 1, 2, 3};

                int sb = current_subband;
                if (cpu_host && (sub_raw_tag != TAG_BAND_HEADER || sub_val != 0 || !cpu_level_end ||
                                 highpass_fields != 0x7f || sb <= 0 || sb >= 10 ||
                                 band_width < 1 || band_width > CpuHostMaximumWidth / 2 ||
                                 band_height < 1 || band_height > CpuHostMaximumHeight / 2 ||
                                 current_band != kSubbandBandIndex[sb] || current_level != kSubbandWaveletIndex[sb] + 1 ||
                                 pos + chunk_bytes - 4 > cpu_level_end))
                    return reject("invalid CPU highpass framing");
                highpass_fields = 0;
                int band_lvl = (sb >= 0 && sb < 10) ? kSubbandWaveletIndex[sb] : current_level;
                int band_idx = (sb >= 0 && sb < 10) ? kSubbandBandIndex[sb] : current_band;

                GpuEntropyBandDescriptor desc{};
                desc.payload_offset = pos;
                desc.payload_bytes = vlc_payload_bytes;
                desc.safe_upper_bound = vlc_payload_bytes;
                desc.trailer_word = HIGHPASS_TRAILER_WORD;

                desc.channel = current_channel;
                desc.level = band_lvl;
                desc.band = band_idx;
                desc.subband = current_subband;
                desc.width = band_width;
                desc.height = band_height;
                desc.pitch_bytes = (static_cast<size_t>(band_width) * sizeof(int16_t) + 15) & ~size_t(15);
                desc.pitch_samples = desc.pitch_bytes / sizeof(int16_t);
                desc.coefficient_count = static_cast<size_t>(band_height) * desc.pitch_samples;

                desc.method = BandEncodingMethod::RunLengthVLC;
                desc.codebook_id = active_codebook;
                desc.initial_fsm_state = 0;
                desc.quantization = band_quant;

                if (active_codebook == 1) {
                    desc.companding = CompandingPolicy::Cubic;
                } else if (active_codebook == 2) {
                    desc.companding = CompandingPolicy::PiecewiseLinear;
                } else {
                    desc.companding = CompandingPolicy::None;
                }

                desc.precision = precision;
                desc.prescale = (band_lvl == 1) ? 2 : 0;
                desc.channel_offset = 0;
                desc.difference_coding = diff_coding;

                desc.has_peaks = has_peak_table;
                desc.peak_offset = 0;
                desc.peak_level = peak_level;
                if (has_peak_table && peak_level > 0) {
                    if (peak_base > compressed_size || peak_offset > compressed_size - peak_base) {
                        if (out_error) *out_error = "peak table offset outside sample";
                        return false;
                    }
                    const size_t peak_data = peak_base + peak_offset;
                    const auto peak_raw = peak_data >= 4 && peak_data <= compressed_size ? int16_t(ReadBE16(compressed_data + peak_data - 4)) : int16_t(0);
                    const auto peak_tag = uint16_t(peak_raw < 0 ? -int(peak_raw) : int(peak_raw));
                    if (peak_data < 4 || peak_data > compressed_size || peak_tag != TAG_PEAK_TABLE) {
                        if (out_error) *out_error = "invalid peak table header";
                        return false;
                    }
                    const size_t peak_bytes = size_t(ReadBE16(compressed_data + peak_data - 2)) * 4;
                    if (!peak_bytes || peak_bytes > compressed_size - peak_data) {
                        if (out_error) *out_error = "peak table size outside sample";
                        return false;
                    }
                    desc.peak_offset = peak_data;
                    desc.peak_count = int(peak_bytes / 2);
                }

                out_bands.push_back(desc);
                current_subband++;
                if (cpu_host && out_bands.size() == size_t(level_end_band)) {
                    // The declared level includes its 0x0c0c trailer tag.
                    if (cpu_level_end != pos + chunk_bytes ||
                        ReadLE32(compressed_data + cpu_level_end - 4) != 0x0c0c0400u)
                        return reject("invalid CPU level trailer");
                    if (out_bands.size() % 10 == 0 && cpu_level_end != cpu_channel_end)
                        return reject("CPU channel length differs from parsed extent");
                    cpu_level_end = 0;
                    pos += 4; // Consume the mandatory level trailer checked above.
                }

                // Reset per-band transient state
                active_codebook = 0;
                diff_coding = false;
                has_peak_table = false;
                peak_level = 0;

                pos += (chunk_bytes - 4);
            }
            else {
                if (cpu_host) return reject("unrecognized CPU subband chunk header");
                // Non-standard subband header - skip
                pos += (chunk_bytes - 4);
            }
            continue;
        }

        // Custom chunks with size
        if (tag >= TAG_CHUNK && tag < TAG_CUSTOM_CHUNK24BIT) {
            size_t n = static_cast<size_t>(val) * 4;
            if (pos + n > compressed_size) {
                if (out_error) *out_error = "custom chunk size exceeds sample bounds";
                return false;
            }
            pos += n;
            continue;
        }

        // Parse individual tags
        switch (tag) {
        case TAG_TRANSFORM_TYPE:
        case TAG_NUM_FRAMES:
            if (strict && ((tag == TAG_TRANSFORM_TYPE && val != 0) || (tag == TAG_NUM_FRAMES && val != 1))) {
                if (status) *status = DecodeError::UnsupportedEncodingMode;
                if (out_error) *out_error = "unsupported temporal/field transform";
                return false;
            }
            break;
        case TAG_NUM_CHANNELS:
            frame_channels = val;
            break;
        case TAG_FRAME_FORMAT:
            if (strict && val != 2) {
                if (out_error) *out_error = "unsupported frame format";
                return false;
            }
            break;
        case TAG_SAMPLE_FLAGS:
            is_progressive = (val & 0x0001) != 0;
            if (!is_progressive) {
                if (status) *status = DecodeError::UnsupportedEncodingMode;
                if (out_error) *out_error = "unsupported interlaced output reconstruction";
                return false;
            }
            break;

        case TAG_FRAME_WIDTH:
            frame_width = val;
            break;

        case TAG_FRAME_HEIGHT:
            frame_height = val;
            break;

        case TAG_PRECISION:
            precision = val;
            break;

        case TAG_CHANNEL:
            current_channel = val;
            current_subband = 0;
            break;

        case TAG_LOWPASS_WIDTH:
            lowpass_width = val;
            break;

        case TAG_LOWPASS_HEIGHT:
            lowpass_height = val;
            break;

        case TAG_WAVELET_LEVEL:
            current_level = val;
            break;

        case TAG_BAND_NUMBER:
            current_band = val;
            break;

        case TAG_BAND_SUBBAND:
            current_subband = val;
            break;

        case TAG_HIGHPASS_WIDTH:
            if (cpu_host) break; // Checked independently against frame geometry above.
            [[fallthrough]];
        case TAG_BAND_WIDTH:
            band_width = val;
            break;

        case TAG_HIGHPASS_HEIGHT:
            if (cpu_host) break;
            [[fallthrough]];
        case TAG_BAND_HEIGHT:
            band_height = val;
            break;

        case TAG_BAND_QUANTIZATION:
            band_quant = val;
            break;

        case TAG_BAND_ENCODING:
            band_encoding = val;
            break;

        case TAG_BAND_CODING_FLAGS:
            if (strict && (val & ~0x001fu)) {
                if (out_error) *out_error = "invalid band coding flags";
                return false;
            }
            active_codebook = val & 0x0f;
            diff_coding = ((val >> 4) & 1) != 0;
            break;

        case TAG_PEAK_TABLE_OFFSET_L:
            peak_base = pos;
            peak_offset = (peak_offset & ~0xffffu) | static_cast<uint32_t>(val);
            break;

        case TAG_PEAK_TABLE_OFFSET_H:
            peak_offset = (peak_offset & 0xffffu) | (static_cast<uint32_t>(val) << 16);
            break;

        case TAG_PEAK_LEVEL:
            peak_level = val;
            has_peak_table = true;
            break;

        case TAG_FRAME_TRAILER:
        case TAG_GROUP_TRAILER:
            // End of frame/group reached
            break;

        default:
            break;
        }
    }

    if (cpu_host) {
        if (cpu_encoded_channels && cpu_encoded_channel_number &&
            cpu_encoded_channel_index >= cpu_encoded_channel_count)
            return reject("CPU encoded channel index outside count");
        for (auto tag : {TAG_INDEX, TAG_TRANSFORM_TYPE, TAG_NUM_FRAMES, TAG_NUM_CHANNELS,
                         TAG_NUM_WAVELETS, TAG_NUM_SUBBANDS, TAG_NUM_SPATIAL, TAG_FIRST_WAVELET,
                         TAG_FRAME_WIDTH, TAG_FRAME_HEIGHT, TAG_SAMPLE_FLAGS, TAG_PRECISION,
                         TAG_PRESCALE, TAG_ENCODED_FORMAT})
            if (!cpu_seen[tag]) return reject("missing CPU picture profile tag");
        if (!cpu_sample_extent || !cpu_frame_trailer || cpu_level_end || lowpass_fields || stage_fields || highpass_fields)
            return reject("incomplete CPU picture framing");
        if ((cpu_seen[TAG_DISPLAY_HEIGHT] && display_height != frame_height) ||
            frame_width > CpuHostMaximumWidth || frame_height > CpuHostMaximumHeight)
            return reject("CPU picture uses cropped or over-budget geometry", DecodeError::UnsupportedEncodingMode);
    }

    if (out_bands.size() != 30) {
        if (out_error) {
            std::ostringstream ss;
            ss << "expected 30 bands for YUV422 progressive frame, but parsed " << out_bands.size();
            *out_error = ss.str();
        }
        return false;
    }

    if (strict) {
        if (!is_progressive) {
            if (status) *status = DecodeError::UnsupportedEncodingMode;
            if (out_error) *out_error = "unsupported interlaced output reconstruction";
            return false;
        }
        auto reject = [&] (const char* message) {
            if (out_error) *out_error = message;
            return false;
        };
        if (pos != compressed_size || frame_channels != 3 || precision != 10 ||
            frame_width < 64 || frame_height < 64 || frame_width > 7680 || frame_height > 4320 ||
            (frame_width % 16) || (frame_height % 8))
            return reject("unsupported or inconsistent frame geometry/precision");
        static constexpr int levels[10] = {2,2,2,2,1,1,1,0,0,0};
        static constexpr int bands[10] = {0,1,2,3,1,2,3,1,2,3};
        for (size_t i = 0; i < out_bands.size(); ++i) {
            const auto& d = out_bands[i];
            const int ch = int(i / 10), sb = int(i % 10);
            const int divisor = 1 << (levels[sb] + 1);
            const int w = (ch == 0 ? frame_width : frame_width / 2) / divisor;
            if (d.channel != ch || d.subband != sb || d.level != levels[sb] || d.band != bands[sb] ||
                d.width != w || d.height != frame_height / divisor ||
                d.precision != 10 || d.quantization <= 0 || d.codebook_id < 0 || d.codebook_id > 2 ||
                !d.payload_bytes || d.payload_offset > compressed_size ||
                d.payload_bytes > compressed_size - d.payload_offset)
                return reject("invalid or unsupported band descriptor");
        }
    }
    if (status) *status = DecodeError::None;
    return true;
}

bool ParseCineFormSample(const uint8_t* p, size_t n, int offset,
    std::vector<GpuEntropyBandDescriptor>& bands, std::string* error) {
    return ParseSample(p, n, offset, bands, error, false);
}
bool ParseCineFormSampleValidated(const uint8_t* p, size_t n, int offset,
    std::vector<GpuEntropyBandDescriptor>& bands, std::string* error, DecodeError* status) {
    return ParseSample(p, n, offset, bands, error, true, status);
}

bool ParseCineFormCpuHostSample(const uint8_t* p, size_t n,
    std::vector<GpuEntropyBandDescriptor>& bands, DecodeError* status) {
    // The CPU picture profile derives the offset per LL band.
    return ParseSample(p, n, 0, bands, nullptr, true, status, true);
}

} // namespace HyperCine
