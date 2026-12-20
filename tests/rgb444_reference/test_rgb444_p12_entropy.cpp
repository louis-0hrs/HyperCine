// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #17 S3: deterministic evidence for the research-only RGB444 p12
// entropy frontend on the frozen public sample. It checks framing, complete
// payload consumption, band-end alignment, the 720 band coefficient hashes and
// the byte-exact round trip through the independent legacy writer oracle.
// No inverse transform, pixel oracle, SDK comparison or production path is run.
#include "rgb444_p12_entropy.h"

#include "../entropy_legacy.h"
#include "hypercine/standalone.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iostream>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

using hypercine::rgb444::reference::DecodeEntropyBand;
using hypercine::rgb444::reference::DecodedBand;
using hypercine::rgb444::reference::EntropyBand;
using hypercine::rgb444::reference::SampleScan;
using hypercine::rgb444::reference::ScanRgb444Sample;
using hypercine::rgb444::reference::Sha256Hex;

constexpr std::size_t kSampleBytes = 9558660;
constexpr const char* kSampleSha =
    "ce018f56f9b1aa29d8844722be506315837d948eaa5da3d5c7e4cbd53818c5ea";
constexpr int kPackets = 24;
constexpr int kBandTotal = 720;
constexpr int kLowpassTotal = 72;
constexpr int kHighpassTotal = 648;
constexpr int kBandsPerPacket = 30;
constexpr int kChannels = 3;
constexpr int kSubbands = 10;

int checks = 0;

void Require(bool condition, const std::string& message) {
    ++checks;
    if (!condition) throw std::runtime_error(message);
}

template <class Error, class Function>
void Reject(Function action, const char* expected, const std::string& message) {
    std::string got;
    try {
        action();
    } catch (const Error& error) {
        got = error.what();
    }
    Require(got.find(expected) != std::string::npos,
            message + " (got: " + (got.empty() ? std::string("no exception") : got) + ")");
}

std::vector<std::uint8_t> ReadBytes(const char* path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) throw std::runtime_error("cannot open sample");
    return std::vector<std::uint8_t>(std::istreambuf_iterator<char>(in),
                                     std::istreambuf_iterator<char>());
}

std::string ReadText(const char* path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) throw std::runtime_error("cannot open entropy report");
    return std::string(std::istreambuf_iterator<char>(in),
                       std::istreambuf_iterator<char>());
}

void WriteText(const char* path, const std::string& text) {
    std::ofstream out(path, std::ios::binary);
    if (!out) throw std::runtime_error("cannot create entropy report");
    out.write(text.data(), static_cast<std::streamsize>(text.size()));
    if (!out) throw std::runtime_error("cannot write entropy report");
}

// Generated reports always use LF; a Windows checkout may rewrite LF to CRLF.
std::string NormalizeLineEndings(std::string text) {
    text.erase(std::remove(text.begin(), text.end(), '\r'), text.end());
    return text;
}

// --- Result records -----------------------------------------------------------

struct BandResult {
    EntropyBand band;
    std::string payload_sha;
    std::string coefficient_sha;
    std::size_t consumed_bytes = 0;
    std::size_t alignment_bytes = 0;
    int nonzero_coefficients = 0;
    bool roundtrip_match = false;
};

bool FullyConsumed(const BandResult& result) {
    if (result.band.lowpass)
        return result.consumed_bytes == result.band.payload_bytes &&
               result.alignment_bytes == result.band.payload_bytes;
    return result.alignment_bytes == result.band.payload_bytes &&
           result.consumed_bytes > 0 &&
           result.consumed_bytes <= result.band.payload_bytes;
}

struct PacketResult {
    std::size_t bytes = 0;
    std::string sha;
    std::vector<BandResult> bands;
};

std::vector<BandResult> RunBands(const SampleScan& scan) {
    std::vector<BandResult> results;
    results.reserve(scan.bands.size());
    for (const EntropyBand& band : scan.bands) {
        const std::vector<std::uint8_t>& packet =
            scan.packets[static_cast<std::size_t>(band.packet)];
        if (band.payload_offset > packet.size() ||
            band.payload_bytes > packet.size() - band.payload_offset)
            throw std::runtime_error("band payload outside packet");
        const std::uint8_t* payload = packet.data() + band.payload_offset;
        const std::size_t payload_bytes = band.payload_bytes;
        const DecodedBand decoded = DecodeEntropyBand(payload, payload_bytes, band);

        BandResult result;
        result.band = band;
        result.payload_sha = Sha256Hex(payload, payload_bytes);
        result.coefficient_sha =
            Sha256Hex(decoded.coefficients.data(), decoded.coefficients.size());
        result.consumed_bytes = decoded.consumed_bytes;
        result.alignment_bytes = decoded.alignment_bytes;
        result.nonzero_coefficients = decoded.nonzero_coefficients;

        const std::size_t expected = static_cast<std::size_t>(band.width) *
                                     static_cast<std::size_t>(band.height);
        Require(decoded.coefficients.size() == expected,
                "decoded band does not hold width*height coefficients");
        if (band.lowpass) {
            Require(!decoded.band_end, "lowpass band reported a band end code");
            Require(FullyConsumed(result), "lowpass payload not fully consumed");
            // Raw big-endian int16 reserialization closes the lowpass payload.
            std::vector<std::uint8_t> bytes(expected * 2u);
            for (std::size_t i = 0; i < expected; ++i) {
                const std::uint16_t value =
                    static_cast<std::uint16_t>(decoded.coefficients[i]);
                bytes[i * 2u] = static_cast<std::uint8_t>(value >> 8);
                bytes[i * 2u + 1u] = static_cast<std::uint8_t>(value & 0xFFu);
            }
            Require(bytes.size() == payload_bytes &&
                    std::memcmp(bytes.data(), payload, payload_bytes) == 0,
                    "lowpass payload does not reserialize byte-identically");
            result.roundtrip_match = true;
        } else {
            Require(decoded.band_end, "highpass band did not reach the band end code");
            Require(FullyConsumed(result),
                    "highpass payload not consumed to the 4-byte band trailer");
            // Every dequantized coefficient returns to the companded symbol
            // exactly in this sample (no int16 storage wrap); re-encoding
            // through the independent legacy writer must reproduce the payload.
            const int quantization = band.quantization;
            hypercine::standalone::Plane plane(band.width, band.height);
            bool divisible = true;
            for (std::size_t i = 0; i < expected; ++i) {
                const int coefficient = decoded.coefficients[i];
                if (coefficient % quantization != 0) divisible = false;
                plane.pixels[i] = static_cast<std::int16_t>(coefficient / quantization);
            }
            Require(divisible,
                    "dequantized coefficient is not a quantization multiple");
            const std::vector<std::uint8_t> packed =
                hypercine::standalone::legacy::PackHighpass(plane, payload_bytes + 64u);
            Require(packed.size() == payload_bytes &&
                    std::memcmp(packed.data(), payload, payload_bytes) == 0,
                    "highpass band does not round trip byte-identically");
            result.roundtrip_match = true;
        }
        results.push_back(result);
    }
    return results;
}

std::vector<PacketResult> RunPackets(const SampleScan& scan,
                                     const std::vector<BandResult>& bands) {
    std::vector<PacketResult> packets(scan.packets.size());
    for (std::size_t i = 0; i < scan.packets.size(); ++i) {
        packets[i].bytes = scan.packets[i].size();
        packets[i].sha = Sha256Hex(scan.packets[i].data(), scan.packets[i].size());
    }
    for (const BandResult& band : bands) {
        Require(band.band.packet >= 0 &&
                static_cast<std::size_t>(band.band.packet) < packets.size(),
                "band packet index out of range");
        packets[static_cast<std::size_t>(band.band.packet)].bands.push_back(band);
    }
    return packets;
}

void CheckScan(const SampleScan& scan) {
    Require(scan.packets.size() == static_cast<std::size_t>(kPackets),
            "failed packet count");
    Require(scan.bands.size() == static_cast<std::size_t>(kBandTotal),
            "failed band count");
    int lowpass = 0, highpass = 0;
    std::set<int> quantizations;
    std::array<int, kPackets> per_packet{};
    for (const EntropyBand& band : scan.bands) {
        if (band.packet < 0 || band.packet >= kPackets)
            throw std::runtime_error("packet index out of range");
        ++per_packet[static_cast<std::size_t>(band.packet)];
        if (band.channel < 0 || band.channel >= kChannels)
            throw std::runtime_error("channel index out of range");
        if (band.lowpass) {
            ++lowpass;
            Require(band.subband == 0 && band.level == 0 && band.band == 0 &&
                    band.encoding == 0 && band.quantization == 0 &&
                    band.coding_flags == 0,
                    "lowpass descriptor carries highpass fields");
            Require(band.width == 240 && band.height == 135,
                    "unexpected lowpass geometry");
            Require(band.payload_bytes ==
                        static_cast<std::size_t>(band.width) *
                        static_cast<std::size_t>(band.height) * 2u,
                    "lowpass storage length mismatch");
        } else {
            ++highpass;
            Require(band.encoding == 3, "highpass band is not runlength coded");
            Require(band.coding_flags == 1,
                    "highpass coding flags differ from codebook set 17");
            Require(band.quantization >= 1, "invalid highpass quantization");
            Require(band.scale > 0, "invalid highpass scale");
            Require(band.band >= 1 && band.band <= 3, "invalid wavelet orientation");
            Require(band.level >= 1 && band.level <= 3, "invalid wavelet level");
            Require(band.subband >= 1 && band.subband < kSubbands,
                    "invalid highpass subband");
            Require(band.payload_bytes % 4u == 0 && band.payload_bytes > 0,
                    "highpass payload is not word aligned");
            quantizations.insert(band.quantization);
        }
        Require(band.chunk_offset + 8 <= band.payload_offset &&
                band.payload_offset + band.payload_bytes == band.trailer_offset &&
                band.trailer_offset + 4 <=
                    scan.packets[static_cast<std::size_t>(band.packet)].size(),
                "band offsets outside packet");
    }
    for (int count : per_packet)
        Require(count == kBandsPerPacket, "per-packet band count differs");
    Require(lowpass == kLowpassTotal, "lowpass band count differs");
    Require(highpass == kHighpassTotal, "highpass band count differs");
    const std::set<int> expected_quantizations{32, 48, 256, 384, 512, 768};
    Require(quantizations == expected_quantizations,
            "highpass quantization set differs from the frozen sample");
}

// --- Band refusal controls ----------------------------------------------------

void CheckBandRefusals(const SampleScan& scan) {
    const EntropyBand* low = nullptr;
    const EntropyBand* high = nullptr;
    for (const EntropyBand& band : scan.bands) {
        if (band.packet != 0) continue;
        if (band.lowpass && !low) low = &band;
        if (!band.lowpass && !high) high = &band;
    }
    Require(low && high, "missing packet 0 bands for refusal controls");
    const std::vector<std::uint8_t>& packet = scan.packets[0];
    const std::uint8_t* hp = packet.data() + high->payload_offset;
    const std::size_t hb = high->payload_bytes;
    const std::uint8_t* lp = packet.data() + low->payload_offset;
    const std::size_t lb = low->payload_bytes;
    // The unmodified descriptors decode first, so each refusal is meaningful.
    (void)DecodeEntropyBand(hp, hb, *high);
    (void)DecodeEntropyBand(lp, lb, *low);

    // The band-end code is cut off with the truncated payload.
    {
        EntropyBand band = *high;
        band.payload_bytes = hb - 4u;
        Reject<std::invalid_argument>([&] { DecodeEntropyBand(hp, hb - 4u, band); },
            "truncated entropy", "truncated highpass payload must be refused");
    }
    // Four extra zero bytes leave the trailer boundary unconsumed.
    {
        std::vector<std::uint8_t> extended(hp, hp + hb);
        extended.insert(extended.end(), 4u, 0);
        EntropyBand band = *high;
        band.payload_bytes += 4u;
        Reject<std::invalid_argument>(
            [&] { DecodeEntropyBand(extended.data(), extended.size(), band); },
            "not consumed", "extended highpass payload must be refused");
    }
    // Descriptor fields outside the frozen encoding contract.
    {
        EntropyBand band = *high;
        band.quantization = 0;
        Reject<std::invalid_argument>([&] { DecodeEntropyBand(hp, hb, band); },
            "invalid band quantization", "zero quantization must be refused");
    }
    {
        EntropyBand band = *high;
        band.coding_flags = 0x11;
        Reject<std::invalid_argument>([&] { DecodeEntropyBand(hp, hb, band); },
            "difference coding", "difference coding must be refused");
    }
    for (int set : {0, 2, 3}) {
        EntropyBand band = *high;
        band.coding_flags = set;
        Reject<std::invalid_argument>([&] { DecodeEntropyBand(hp, hb, band); },
            "codebook set", "foreign codebook set must be refused");
    }
    {
        EntropyBand band = *high;
        band.encoding = 4;
        Reject<std::invalid_argument>([&] { DecodeEntropyBand(hp, hb, band); },
            "not runlengths", "16-bit highpass encoding must be refused");
    }
    {
        EntropyBand band = *high;
        band.width += 1;
        Reject<std::invalid_argument>([&] { DecodeEntropyBand(hp, hb, band); },
            "coefficient count", "geometry that cannot hold the decoded band must be refused");
    }
    {
        EntropyBand band = *high;
        band.payload_bytes -= 4u;
        Reject<std::invalid_argument>([&] { DecodeEntropyBand(hp, hb, band); },
            "payload length mismatch", "declared payload length mismatch must be refused");
    }
    {
        EntropyBand band = *low;
        band.payload_bytes = lb - 2u;
        Reject<std::invalid_argument>([&] { DecodeEntropyBand(lp, lb - 2u, band); },
            "lowpass payload length", "truncated lowpass payload must be refused");
    }
    {
        EntropyBand band = *low;
        band.width += 1;
        Reject<std::invalid_argument>([&] { DecodeEntropyBand(lp, lb, band); },
            "lowpass payload length", "mismatched lowpass geometry must be refused");
    }
}

// --- Synthetic container and framing mutations -------------------------------

void AppendLe32(std::vector<std::uint8_t>* out, std::uint32_t value) {
    for (int i = 0; i < 4; ++i)
        out->push_back(static_cast<std::uint8_t>(value >> (i * 8)));
}

void AppendText(std::vector<std::uint8_t>* out, const char* text) {
    out->insert(out->end(), text, text + 4);
}

std::vector<std::uint8_t> BuildAvi(
    const std::vector<std::vector<std::uint8_t>>& packets) {
    std::vector<std::uint8_t> body;
    AppendText(&body, "movi");
    for (const std::vector<std::uint8_t>& packet : packets) {
        AppendText(&body, "00dc");
        AppendLe32(&body, static_cast<std::uint32_t>(packet.size()));
        body.insert(body.end(), packet.begin(), packet.end());
        if (packet.size() & 1u) body.push_back(0);
    }
    std::vector<std::uint8_t> out;
    AppendText(&out, "RIFF");
    AppendLe32(&out, static_cast<std::uint32_t>(4 + 8 + body.size()));
    AppendText(&out, "AVI ");
    AppendText(&out, "LIST");
    AppendLe32(&out, static_cast<std::uint32_t>(body.size()));
    out.insert(out.end(), body.begin(), body.end());
    return out;
}

std::size_t FindTag(const std::vector<std::uint8_t>& packet, std::size_t from,
                    std::size_t to, int tag, unsigned value) {
    for (std::size_t at = from; at + 4 <= to && at + 4 <= packet.size(); at += 4) {
        const int got_tag = static_cast<std::int16_t>(
            (static_cast<unsigned>(packet[at]) << 8) | packet[at + 1]);
        const unsigned got_value =
            (static_cast<unsigned>(packet[at + 2]) << 8) | packet[at + 3];
        if (got_tag == tag && got_value == value) return at;
    }
    throw std::runtime_error("framing tag not found for mutation");
}

void SetPair(std::vector<std::uint8_t>* packet, std::size_t at, int tag,
             unsigned value) {
    const unsigned encoded = static_cast<unsigned>(static_cast<std::int16_t>(tag)) & 0xFFFFu;
    (*packet)[at] = static_cast<std::uint8_t>(encoded >> 8);
    (*packet)[at + 1] = static_cast<std::uint8_t>(encoded & 0xFFu);
    (*packet)[at + 2] = static_cast<std::uint8_t>((value >> 8) & 0xFFu);
    (*packet)[at + 3] = static_cast<std::uint8_t>(value & 0xFFu);
}

void CheckFramingMutations(const SampleScan& scan) {
    const std::vector<std::uint8_t> container = BuildAvi({scan.packets[0]});
    const SampleScan ok = ScanRgb444Sample(container.data(), container.size());
    Require(ok.packets.size() == 1 &&
            ok.bands.size() == static_cast<std::size_t>(kBandsPerPacket),
            "synthetic container baseline does not scan");
    const EntropyBand* high = nullptr;
    const EntropyBand* second_channel_low = nullptr;
    for (const EntropyBand& band : ok.bands) {
        if (!band.lowpass && !high) high = &band;
        if (band.lowpass && band.channel == 1 && !second_channel_low)
            second_channel_low = &band;
    }
    Require(high && second_channel_low,
            "synthetic scan did not find the expected bands");
    const std::vector<std::uint8_t> base = ok.packets[0];
    const std::size_t chunk = high->chunk_offset;
    const std::size_t window = chunk > 64u ? chunk - 64u : 0u;

    auto expect_reject = [&](const std::vector<std::uint8_t>& mutated,
                             const char* expected, const char* message) {
        const std::vector<std::uint8_t> avi = BuildAvi({mutated});
        Reject<std::invalid_argument>(
            [&] { (void)ScanRgb444Sample(avi.data(), avi.size()); }, expected, message);
    };

    {
        auto mutated = base;
        SetPair(&mutated, high->trailer_offset, 57, 0);
        expect_reject(mutated, "unexpected band header/trailer", "band trailer tag must be checked");
    }
    {
        auto mutated = base;
        SetPair(&mutated, high->payload_offset - 4u, 55, 1);
        expect_reject(mutated, "unexpected band header/trailer", "band header tag must be checked");
    }
    {
        auto mutated = base;
        const std::size_t at = FindTag(base, window, chunk, 72, 1);
        SetPair(&mutated, at, 72, 0x11);
        expect_reject(mutated, "outside the frozen encoding contract", "framing coding flags must be checked");
    }
    {
        auto mutated = base;
        const std::size_t at = FindTag(base, window, chunk, 52, 3);
        SetPair(&mutated, at, 52, 4);
        expect_reject(mutated, "outside the frozen encoding contract", "framing band encoding must be checked");
    }
    {
        auto mutated = base;
        const std::size_t at = FindTag(base, window, chunk, 51,
                                       static_cast<unsigned>(high->subband));
        SetPair(&mutated, at, 51, 2);
        expect_reject(mutated, "not 1..N-1", "duplicate highpass subband must be refused");
    }
    {
        auto mutated = base;
        const std::size_t at = FindTag(base, window, chunk, 49,
                                       static_cast<unsigned>(high->width));
        SetPair(&mutated, at, 49, static_cast<unsigned>(high->width * 2));
        expect_reject(mutated, "level orientation geometry differs", "inconsistent level geometry must be refused");
    }
    {
        auto mutated = base;
        const std::size_t low_chunk = second_channel_low->chunk_offset;
        const std::size_t from = low_chunk > 64u ? low_chunk - 64u : 0u;
        const std::size_t at = FindTag(base, from, low_chunk, 62, 1);
        SetPair(&mutated, at, 62, 0);
        expect_reject(mutated, "duplicate lowpass band", "duplicate channel index must be refused");
    }
    {
        auto mutated = base;
        const std::size_t at = FindTag(base, 0, ok.bands[0].chunk_offset,
                                      20, 1920);
        SetPair(&mutated, at, 20, 1280);
        expect_reject(mutated, "band width outside the frame geometry", "frame width outside the band geometry must be refused");
    }
    {
        auto mutated = base;
        mutated.resize(mutated.size() / 2u);
        expect_reject(mutated, "exceeds parent", "truncated packet must be refused");
    }
    {
        std::vector<std::uint8_t> avi = container;
        avi.resize(avi.size() - 8u);
        Reject<std::invalid_argument>(
            [&] { (void)ScanRgb444Sample(avi.data(), avi.size()); },
            "truncated RIFF", "truncated RIFF container must be refused");
    }
    {
        const std::vector<std::uint8_t> junk(16, 0);
        Reject<std::invalid_argument>(
            [&] { (void)ScanRgb444Sample(junk.data(), junk.size()); },
            "RIFF/AVI", "non-RIFF buffer must be refused");
    }
}

// --- Committed report ---------------------------------------------------------

std::string BuildReport(const std::vector<PacketResult>& packets) {
    int band_count = 0, lowpass_count = 0, highpass_count = 0;
    int band_end_count = 0, consumed_count = 0, roundtrip_count = 0;
    std::set<int> quantizations;
    for (const PacketResult& packet : packets) {
        for (const BandResult& band : packet.bands) {
            ++band_count;
            if (band.band.lowpass) ++lowpass_count;
            else {
                ++highpass_count;
                ++band_end_count;
                quantizations.insert(band.band.quantization);
            }
            if (FullyConsumed(band)) ++consumed_count;
            if (band.roundtrip_match) ++roundtrip_count;
        }
    }
    std::ostringstream out;
    out << "{\n";
    out << "  \"copyright\": \"Copyright (c) 2026 HyperCine Contributors.\",\n";
    out << "  \"license\": \"MIT OR Apache-2.0\",\n";
    out << "  \"issue\": 17,\n";
    out << "  \"slice\": \"S3\",\n";
    out << "  \"status\": \"RESEARCH_ENTROPY_REFERENCE_ONLY\",\n";
    out << "  \"scope\": \"Entropy frontend for the frozen public RGB444 p12 intra packets: runlength-coded highpass bands with codebook set 17 and raw big-endian int16 lowpass bands to dequantized int16 band coefficients. No inverse transform, pixel reconstruction, SDK comparison or production result.\",\n";
    out << "  \"model\": \"rgb444_p12_entropy_v1\",\n";
    out << "  \"hash_domain\": \"coefficient: width*height little-endian int16 band samples in row-major order after cubic-companded magnitude times band quantization, stored as int16; payload: CFHD subband payload bytes without the band header and band trailer tags\",\n";
    out << "  \"sample\": {\"path\": \"upstream/Example/videos/CFHDsample444.AVI\", \"bytes\": "
        << kSampleBytes << ", \"sha256\": \"" << kSampleSha << "\"},\n";
    out << "  \"codebook\": {\"set\": 1, \"source\": \"upstream/Common/table17.inc\", \"magnitude_codes\": 256, \"run_codes\": 8, \"band_end_size\": 26, \"band_end_bits\": \"0x03114ba3\", \"companding\": \"cubic\"},\n";
    out << "  \"roundtrip\": {\"lowpass\": \"raw big-endian int16 reserialization\", \"highpass\": \"independent legacy writer oracle tests/entropy_legacy.h\"},\n";
    out << "  \"packet_count\": " << packets.size() << ",\n";
    out << "  \"band_count\": " << band_count << ",\n";
    out << "  \"lowpass_band_count\": " << lowpass_count << ",\n";
    out << "  \"highpass_band_count\": " << highpass_count << ",\n";
    out << "  \"band_end_code_count\": " << band_end_count << ",\n";
    out << "  \"bands_fully_consumed\": " << consumed_count << ",\n";
    out << "  \"coefficient_hash_count\": " << band_count << ",\n";
    out << "  \"roundtrip_byte_match_count\": " << roundtrip_count << ",\n";
    out << "  \"highpass_quantization_values\": [";
    bool first_quant = true;
    for (int quant : quantizations) {
        out << (first_quant ? "" : ", ") << quant;
        first_quant = false;
    }
    out << "],\n";
    out << "  \"packets\": [\n";
    for (std::size_t p = 0; p < packets.size(); ++p) {
        const PacketResult& packet = packets[p];
        out << "    {\n";
        out << "      \"index\": " << p << ",\n";
        out << "      \"bytes\": " << packet.bytes << ",\n";
        out << "      \"sha256\": \"" << packet.sha << "\",\n";
        out << "      \"band_count\": " << packet.bands.size() << ",\n";
        out << "      \"bands\": [\n";
        for (std::size_t b = 0; b < packet.bands.size(); ++b) {
            const BandResult& band = packet.bands[b];
            out << "        {\"channel\": " << band.band.channel
                << ", \"lowpass\": " << (band.band.lowpass ? "true" : "false")
                << ", \"level\": " << band.band.level
                << ", \"band\": " << band.band.band
                << ", \"subband\": " << band.band.subband
                << ", \"width\": " << band.band.width
                << ", \"height\": " << band.band.height
                << ", \"encoding\": " << band.band.encoding
                << ", \"quantization\": " << band.band.quantization
                << ", \"scale\": " << band.band.scale
                << ", \"coding_flags\": " << band.band.coding_flags
                << ", \"payload_bytes\": " << band.band.payload_bytes
                << ", \"consumed_bytes\": " << band.consumed_bytes
                << ", \"alignment_bytes\": " << band.alignment_bytes
                << ", \"payload_sha256\": \"" << band.payload_sha << "\""
                << ", \"coefficient_sha256\": \"" << band.coefficient_sha << "\""
                << ", \"nonzero_coefficients\": " << band.nonzero_coefficients
                << ", \"roundtrip_match\": " << (band.roundtrip_match ? "true" : "false")
                << "}" << (b + 1 < packet.bands.size() ? "," : "") << "\n";
        }
        out << "      ]\n";
        out << "    }" << (p + 1 < packets.size() ? "," : "") << "\n";
    }
    out << "  ]\n";
    out << "}\n";
    return out.str();
}

} // namespace

int main(int argc, char** argv) {
    try {
        const char* sample_path = nullptr;
        const char* report_path = nullptr;
        const char* emit_path = nullptr;
        if (argc == 4 && std::string(argv[2]) == "--emit-report") {
            sample_path = argv[1];
            emit_path = argv[3];
        } else if (argc == 3) {
            sample_path = argv[1];
            report_path = argv[2];
        } else {
            throw std::invalid_argument(
                "usage: test_rgb444_p12_entropy sample.avi [--emit-report path | report.json]");
        }

        const std::vector<std::uint8_t> sample = ReadBytes(sample_path);
        Require(sample.size() == kSampleBytes, "frozen sample size differs");
        Require(Sha256Hex(sample.data(), sample.size()) == kSampleSha,
                "frozen sample hash differs from the pin");

        const SampleScan scan = ScanRgb444Sample(sample.data(), sample.size());
        CheckScan(scan);
        const std::vector<BandResult> bands = RunBands(scan);
        const std::vector<PacketResult> packets = RunPackets(scan, bands);
        Require(bands.size() == static_cast<std::size_t>(kBandTotal),
                "decoded band count differs");
        int consumed = 0, band_ends = 0, roundtrips = 0;
        for (const BandResult& band : bands) {
            Require(FullyConsumed(band), "band payload was not fully consumed");
            Require(band.roundtrip_match, "band round trip differs");
            ++consumed;
            if (!band.band.lowpass) ++band_ends;
            ++roundtrips;
        }
        Require(consumed == kBandTotal, "fully consumed band count differs");
        Require(band_ends == kHighpassTotal, "band end code count differs");
        Require(roundtrips == kBandTotal, "roundtrip byte match count differs");

        const std::string report = BuildReport(packets);
        // A second independent pass must produce the identical report.
        const SampleScan second_scan = ScanRgb444Sample(sample.data(), sample.size());
        const std::string second_report =
            BuildReport(RunPackets(second_scan, RunBands(second_scan)));
        Require(report == second_report, "entropy report is not deterministic");

        CheckBandRefusals(scan);
        CheckFramingMutations(scan);

        if (emit_path) {
            WriteText(emit_path, report);
            std::cout << "rgb444 p12 entropy model: report emitted\n";
            return 0;
        }
        const std::string expected = ReadText(report_path);
        Require(NormalizeLineEndings(report) == NormalizeLineEndings(expected),
                "entropy model report drifted from the committed hash pins");
        std::cout << "rgb444 p12 entropy model: " << checks << " checks passed\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "rgb444 p12 entropy model failed: " << error.what() << "\n";
        return 1;
    }
}
