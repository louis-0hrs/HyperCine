// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Issue #17 S4: negative controls for the research-only RGB444 p12 reference
// model (S2) and entropy frontend (S3). Six malformed inputs must be refused
// by the code they target: truncated payload, one extra payload byte,
// num_channels=4 on RGB444, precision=10 on RGB444, a wrong subband count and
// a wrong band geometry. The unmodified inputs are accepted first, so each
// refusal is meaningful. No production source, packet writer, SDK comparison
// or pixel parity is involved.
#include "rgb444_p12_entropy.h"
#include "rgb444_p12_reference.h"

#include "hypercine/rgb444.h"
#include "hypercine/rgb444_quality.h"

#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

using hypercine::EncodingQuality;
using hypercine::rgb444::MeasuredProfileContract;
using hypercine::rgb444::ProfileContract;
using hypercine::rgb444::reference::DecodeEntropyBand;
using hypercine::rgb444::reference::DecodedBand;
using hypercine::rgb444::reference::EntropyBand;
using hypercine::rgb444::reference::QuantizedRgb444Frame;
using hypercine::rgb444::reference::SampleScan;
using hypercine::rgb444::reference::ScanRgb444Sample;
using hypercine::rgb444::reference::Sha256Hex;
using hypercine::rgb444::reference::SynthesizeRgb444P12;

constexpr std::size_t kSampleBytes = 9558660;
constexpr const char* kSampleSha =
    "ce018f56f9b1aa29d8844722be506315837d948eaa5da3d5c7e4cbd53818c5ea";
constexpr int kNegativeCases = 6;

int checks = 0;
int cases_rejected = 0;

void Require(bool condition, const std::string& message) {
    ++checks;
    if (!condition) throw std::runtime_error(message);
}

// Requires `action` to throw `Error` whose message contains `expected`.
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

void FinishCase(const char* name) {
    ++cases_rejected;
    std::cout << "REJECTED " << name << "\n";
}

// --- Synthetic RIFF/AVI container for framing negatives -----------------------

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
    const unsigned encoded =
        static_cast<unsigned>(static_cast<std::int16_t>(tag)) & 0xFFFFu;
    (*packet)[at] = static_cast<std::uint8_t>(encoded >> 8);
    (*packet)[at + 1] = static_cast<std::uint8_t>(encoded & 0xFFu);
    (*packet)[at + 2] = static_cast<std::uint8_t>((value >> 8) & 0xFFu);
    (*packet)[at + 3] = static_cast<std::uint8_t>(value & 0xFFu);
}

void ExpectScanRejected(const std::vector<std::uint8_t>& packet,
                        const char* expected, const char* message) {
    const std::vector<std::uint8_t> container = BuildAvi({packet});
    Reject<std::invalid_argument>(
        [&] { (void)ScanRgb444Sample(container.data(), container.size()); },
        expected, message);
}

// --- S2 reference-model baseline input ---------------------------------------

int LocalLevel(int local) {
    if (local == 0) return 0;
    if (local <= 3) return 3;
    if (local <= 6) return 2;
    return 1;
}

int LocalDivisor(int local) {
    const int level = LocalLevel(local);
    return level == 0 ? 8 : (1 << level);
}

QuantizedRgb444Frame MakeBaseInput() {
    QuantizedRgb444Frame input;
    input.width = 64;
    input.height = 64;
    input.quality = EncodingQuality::FilmScan3;
    const ProfileContract contract = MeasuredProfileContract(input.quality);
    for (int index = 0; index < 30; ++index) {
        const int divisor = LocalDivisor(index % 10);
        auto& band = input.bands[static_cast<std::size_t>(index)];
        band.width = input.width / divisor;
        band.height = input.height / divisor;
        band.stride = (band.width + 7) & ~7;
        band.coefficients.assign(
            static_cast<std::size_t>(band.stride) * static_cast<std::size_t>(band.height), 0);
        input.quantization[static_cast<std::size_t>(index)] =
            contract.bands[static_cast<std::size_t>(index)].quantization;
        input.scale[static_cast<std::size_t>(index)] =
            contract.bands[static_cast<std::size_t>(index)].scale;
        for (int y = 0; y < band.height; ++y)
            for (int x = 0; x < band.width; ++x)
                band.coefficients[static_cast<std::size_t>(y) *
                                      static_cast<std::size_t>(band.stride) +
                                  static_cast<std::size_t>(x)] =
                    static_cast<std::int16_t>((index * 7 + y * 3 + x) % 17 - 8);
    }
    input.prescale = {{0, 2, 2}};
    return input;
}

// --- Shared packet-0 band lookup ---------------------------------------------

void FindPacketZeroBands(const SampleScan& scan, const EntropyBand** low,
                         const EntropyBand** high) {
    *low = nullptr;
    *high = nullptr;
    for (const EntropyBand& band : scan.bands) {
        if (band.packet != 0) continue;
        if (band.lowpass && !*low) *low = &band;
        if (!band.lowpass && !*high) *high = &band;
    }
    if (!*low || !*high)
        throw std::runtime_error("missing packet 0 bands for negative controls");
}

// --- Positive baseline: the unmodified inputs are accepted -------------------

void CheckBase(const SampleScan& scan) {
    const QuantizedRgb444Frame input = MakeBaseInput();
    const hypercine::rgb444::Rgb444Frame frame = SynthesizeRgb444P12(input);
    Require(frame.width() == 64 && frame.height() == 64,
            "unmodified reference input must be accepted");
    Require(input.num_channels == 3 && input.precision == 12 &&
                input.num_subbands == 10,
            "unmodified reference input contract differs");

    const EntropyBand* low = nullptr;
    const EntropyBand* high = nullptr;
    FindPacketZeroBands(scan, &low, &high);
    const std::vector<std::uint8_t>& packet = scan.packets[0];
    const DecodedBand decoded_low =
        DecodeEntropyBand(packet.data() + low->payload_offset, low->payload_bytes, *low);
    const DecodedBand decoded_high =
        DecodeEntropyBand(packet.data() + high->payload_offset, high->payload_bytes, *high);
    Require(decoded_low.coefficients.size() ==
                static_cast<std::size_t>(low->width) * static_cast<std::size_t>(low->height),
            "unmodified lowpass band must decode");
    Require(decoded_high.coefficients.size() ==
                static_cast<std::size_t>(high->width) * static_cast<std::size_t>(high->height),
            "unmodified highpass band must decode");
}

// --- 1. Truncated payload ----------------------------------------------------

void CheckTruncatedPayload(const SampleScan& scan) {
    {
        QuantizedRgb444Frame input = MakeBaseInput();
        input.bands[0].coefficients.resize(input.bands[0].coefficients.size() - 1);
        Reject<std::invalid_argument>([&] { (void)SynthesizeRgb444P12(input); },
            "coefficients are truncated",
            "truncated quantized band must be refused by the reference model");
    }
    const EntropyBand* low = nullptr;
    const EntropyBand* high = nullptr;
    FindPacketZeroBands(scan, &low, &high);
    const std::vector<std::uint8_t>& packet = scan.packets[0];
    {
        const std::uint8_t* hp = packet.data() + high->payload_offset;
        EntropyBand band = *high;
        band.payload_bytes = high->payload_bytes - 4u;
        Reject<std::invalid_argument>(
            [&] { (void)DecodeEntropyBand(hp, band.payload_bytes, band); },
            "truncated entropy payload",
            "truncated highpass payload must be refused by the entropy frontend");
    }
    {
        const std::uint8_t* lp = packet.data() + low->payload_offset;
        EntropyBand band = *low;
        band.payload_bytes = low->payload_bytes - 2u;
        Reject<std::invalid_argument>(
            [&] { (void)DecodeEntropyBand(lp, band.payload_bytes, band); },
            "lowpass payload length mismatch",
            "truncated lowpass payload must be refused by the entropy frontend");
    }
    {
        const std::vector<std::uint8_t> short_packet(
            packet.begin(), packet.begin() + packet.size() / 2u);
        ExpectScanRejected(short_packet, "exceeds parent",
                           "truncated packet must be refused by the entropy scan");
    }
    FinishCase("truncated_payload");
}

// --- 2. One extra byte -------------------------------------------------------

void CheckExtraByte(const SampleScan& scan) {
    const EntropyBand* low = nullptr;
    const EntropyBand* high = nullptr;
    FindPacketZeroBands(scan, &low, &high);
    const std::vector<std::uint8_t>& packet = scan.packets[0];
    {
        std::vector<std::uint8_t> extended(
            packet.data() + high->payload_offset,
            packet.data() + high->payload_offset + high->payload_bytes);
        extended.push_back(0);
        EntropyBand band = *high;
        band.payload_bytes += 1u;
        Reject<std::invalid_argument>(
            [&] { (void)DecodeEntropyBand(extended.data(), extended.size(), band); },
            "entropy payload length mismatch",
            "one extra highpass byte must be refused by the entropy frontend");
    }
    {
        std::vector<std::uint8_t> extended(
            packet.data() + high->payload_offset,
            packet.data() + high->payload_offset + high->payload_bytes);
        extended.insert(extended.end(), 4u, 0);
        EntropyBand band = *high;
        band.payload_bytes += 4u;
        Reject<std::invalid_argument>(
            [&] { (void)DecodeEntropyBand(extended.data(), extended.size(), band); },
            "not consumed",
            "four extra highpass bytes must be refused by the entropy frontend");
    }
    {
        std::vector<std::uint8_t> extended(
            packet.data() + low->payload_offset,
            packet.data() + low->payload_offset + low->payload_bytes);
        extended.push_back(0);
        EntropyBand band = *low;
        band.payload_bytes += 1u;
        Reject<std::invalid_argument>(
            [&] { (void)DecodeEntropyBand(extended.data(), extended.size(), band); },
            "lowpass payload length mismatch",
            "one extra lowpass byte must be refused by the entropy frontend");
    }
    {
        std::vector<std::uint8_t> extended = packet;
        extended.push_back(0);
        ExpectScanRejected(extended, "truncated tag",
                           "one extra packet byte must be refused by the entropy scan");
    }
    FinishCase("extra_byte");
}

// --- 3. num_channels=4 on RGB444 ---------------------------------------------

void CheckFourChannels(const SampleScan& scan) {
    {
        QuantizedRgb444Frame input = MakeBaseInput();
        input.num_channels = 4;
        Reject<std::invalid_argument>([&] { (void)SynthesizeRgb444P12(input); },
            "requires 3 channels",
            "four channels must be refused by the reference model");
    }
    {
        std::vector<std::uint8_t> packet = scan.packets[0];
        const std::size_t at =
            FindTag(packet, 0, scan.bands[0].chunk_offset, 12, 3);
        SetPair(&packet, at, 12, 4);
        ExpectScanRejected(packet, "outside the RGB444 p12 contract",
                           "four channels must be refused by the entropy scan");
    }
    FinishCase("num_channels_4");
}

// --- 4. precision=10 on RGB444 -----------------------------------------------

void CheckPrecision10(const SampleScan& scan) {
    {
        QuantizedRgb444Frame input = MakeBaseInput();
        input.precision = 10;
        Reject<std::invalid_argument>([&] { (void)SynthesizeRgb444P12(input); },
            "accepts only p12 precision",
            "p10 precision must be refused by the reference model");
    }
    {
        std::vector<std::uint8_t> packet = scan.packets[0];
        const std::size_t at =
            FindTag(packet, 0, scan.bands[0].chunk_offset, 70, 12);
        SetPair(&packet, at, 70, 10);
        ExpectScanRejected(packet, "outside the RGB444 p12 contract",
                           "p10 precision must be refused by the entropy scan");
    }
    FinishCase("precision_10");
}

// --- 5. Wrong subband count --------------------------------------------------

void CheckWrongSubbandCount(const SampleScan& scan) {
    {
        QuantizedRgb444Frame input = MakeBaseInput();
        input.num_subbands = 9;
        Reject<std::invalid_argument>([&] { (void)SynthesizeRgb444P12(input); },
            "requires 3 channels, 3 levels and 10 subbands",
            "wrong subband count must be refused by the reference model");
    }
    {
        std::vector<std::uint8_t> packet = scan.packets[0];
        const std::size_t at =
            FindTag(packet, 0, scan.bands[0].chunk_offset, 14, 10);
        SetPair(&packet, at, 14, 9);
        ExpectScanRejected(packet, "band count differs from declared channels and subbands",
                           "wrong subband count must be refused by the entropy scan");
    }
    FinishCase("wrong_subband_count");
}

// --- 6. Wrong band geometry --------------------------------------------------

void CheckWrongBandGeometry(const SampleScan& scan) {
    {
        QuantizedRgb444Frame input = MakeBaseInput();
        input.bands[1].width += 1;
        Reject<std::invalid_argument>([&] { (void)SynthesizeRgb444P12(input); },
            "band geometry mismatch",
            "wrong band geometry must be refused by the reference model");
    }
    const EntropyBand* low = nullptr;
    const EntropyBand* high = nullptr;
    FindPacketZeroBands(scan, &low, &high);
    {
        std::vector<std::uint8_t> packet = scan.packets[0];
        const std::size_t chunk = high->chunk_offset;
        const std::size_t window = chunk > 64u ? chunk - 64u : 0u;
        const std::size_t at = FindTag(packet, window, chunk, 49,
                                       static_cast<unsigned>(high->width));
        SetPair(&packet, at, 49, static_cast<unsigned>(high->width * 2));
        ExpectScanRejected(packet, "level orientation geometry differs",
                           "wrong band geometry must be refused by the entropy scan");
    }
    FinishCase("wrong_band_geometry");
}

} // namespace

int main(int argc, char** argv) {
    try {
        if (argc != 2)
            throw std::invalid_argument(
                "usage: test_rgb444_p12_negative CFHDsample444.AVI");
        const std::vector<std::uint8_t> sample = ReadBytes(argv[1]);
        Require(sample.size() == kSampleBytes, "frozen sample size differs");
        Require(Sha256Hex(sample.data(), sample.size()) == kSampleSha,
                "frozen sample hash differs from the pin");
        const SampleScan scan = ScanRgb444Sample(sample.data(), sample.size());

        CheckBase(scan);
        CheckTruncatedPayload(scan);
        CheckExtraByte(scan);
        CheckFourChannels(scan);
        CheckPrecision10(scan);
        CheckWrongSubbandCount(scan);
        CheckWrongBandGeometry(scan);
        Require(cases_rejected == kNegativeCases,
                "six negative cases must be rejected");

        std::cout << "rgb444 p12 negative controls: " << cases_rejected
                  << "/" << kNegativeCases << " rejected (" << checks
                  << " checks passed)\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "rgb444 p12 negative controls failed: " << error.what() << "\n";
        return 1;
    }
}
