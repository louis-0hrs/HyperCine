// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.

// Legacy CFHD, progressive GOP1 p10. Share the strict packet descriptors and
// codebook literals. Read coefficients and synthesize every level here without
// calling the decoder's band reader, inverse stages or output conversion.
#include "../src/core/decoder_backend.h"
#include "../src/core/standalone_codebook.h"
#include "hypercine/filmscan3.h"
#include "hypercine/quality_state.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <unordered_map>
#include <vector>

namespace {
using namespace HyperCine;
namespace hc = hypercine::standalone;
namespace table = hypercine::standalone::detail;
using hypercine::EncodingQuality;
using Bytes = hc::AlignedVector<uint8_t>;

void Require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

hc::Planes Source(int width, int height) {
    hc::Planes input{hc::Plane(width, height), hc::Plane(width / 2, height), hc::Plane(width / 2, height)};
    for (int c = 0; c < 3; ++c) {
        auto& p = input[c];
        p.stride += c == 0 ? 16 : 8;
        p.pixels.assign(size_t(p.stride) * height, -1);
        for (int y = 0; y < height; ++y) {
            for (int x = 0; x < p.width; ++x) {
                const int edge = ((x * 7 / p.width + y * 5 / height + c) & 1) ? 29 : -17;
                const int ramp = c == 0 ? 120 + x * 490 / width + y * 147 / height + (x ^ y) % 13
                               : c == 1 ? 625 + x * 204 / p.width - y * 102 / height
                                        : 191 + y * 243 / height + x * 72 / p.width;
                p.pixels[y * p.stride + x] = int16_t(ramp + edge);
            }
        }
    }
    return input;
}

// The extra leading bit preserves the code length, including leading zeroes.
// Negative symbols denote zero runs and zero denotes the band terminator.
std::unordered_map<uint32_t, int> Symbols() {
    std::unordered_map<uint32_t, int> result;
    auto add = [&](table::Code code, int value) {
        Require(code.size > 0 && code.size <= 26, "invalid code size");
        Require(result.emplace((1u << code.size) | code.bits, value).second, "duplicate code");
    };
    for (const auto& run : table::runs17) add(run.code, -int(run.count));
    for (int i = 1; i < 256; ++i) add(table::magnitude17[i], i);
    add(table::band_end17, 0);
    return result;
}

hc::Plane ReadBand(const Bytes& packet, const GpuEntropyBandDescriptor& d,
                   int width, int height, int subband, size_t& nonzero) {
    Require(d.subband == subband && d.width == width && d.height == height &&
            d.payload_offset <= packet.size() && d.payload_bytes <= packet.size() - d.payload_offset,
            "band descriptor");
    const auto* data = packet.data() + d.payload_offset;
    hc::Plane result(width, height);
    // All six encoder geometries have deepest chroma widths divisible by eight.
    Require(result.stride == width && width % 8 == 0, "unexpected band pitch");
    if (subband == 0) {
        Require(d.payload_bytes == 2 * result.pixels.size(), "LL extent");
        for (size_t i = 0; i < result.pixels.size(); ++i) {
            int value = data[2 * i] * 256 + data[2 * i + 1];
            if (value >= 32768) value -= 65536;
            result.pixels[i] = int16_t(std::min(value + 4, 32767));
        }
        return result;
    }

    static const auto symbols = Symbols();
    Require(d.quantization > 0 && d.quantization <= 65535 && d.payload_bytes % 4 == 0, "VLC descriptor");
    const size_t bits = size_t(d.payload_bytes) * 8;
    size_t pos = 0, index = 0;
    auto bit = [&]() {
        Require(pos < bits, "truncated VLC");
        const size_t i = pos++;
        return (data[i / 8] >> (7 - i % 8)) & 1;
    };
    for (;;) {
        uint32_t key = 1;
        auto found = symbols.end();
        do {
            Require(key < (1u << 26), "unknown VLC");
            key = 2 * key + bit();
            found = symbols.find(key);
        } while (found == symbols.end());
        const int m = found->second;
        if (!m) break;
        if (m < 0) {
            index += size_t(-m);
            Require(index <= result.pixels.size(), "long zero run");
        } else {
            const int magnitude = m + 3 * m * m * m / 65536;
            const int value = (bit() ? -magnitude : magnitude) * d.quantization;
            Require(index < result.pixels.size() && value >= -32768 && value <= 32767, "detail range");
            result.pixels[index++] = int16_t(value);
            ++nonzero;
        }
    }
    Require(index == result.pixels.size() && bits - pos < 32, "VLC extent");
    while (pos < bits) Require(bit() == 0, "nonzero VLC fill");
    return result;
}

// Gather one output at a time. Eighths and halves of these bounded integers
// are exact in double, so floor also checks negative rounding independently.
hc::Plane Expand(const hc::Plane& low, const hc::Plane& high, bool horizontal, bool prescale) {
    hc::Plane dst(horizontal ? 2 * low.width : low.width, horizontal ? low.height : 2 * low.height);
    const int count = horizontal ? low.width : low.height;
    Require(count >= 3 && low.width == high.width && low.height == high.height, "inverse shape");
    for (int y = 0; y < dst.height; ++y) {
        for (int x = 0; x < dst.width; ++x) {
            const int i = horizontal ? x : y, k = i / 2, sign = (i & 1) ? -1 : 1;
            auto at = [&](int p) { return low.pixels[horizontal ? y * low.stride + p : p * low.stride + x]; };
            const int detail = high.pixels[horizontal ? y * high.stride + k : k * high.stride + x];
            int delta;
            if (k == 0) delta = 3 * at(0) - 4 * at(1) + at(2);
            else if (k == count - 1) delta = -3 * at(k) + 4 * at(k - 1) - at(k - 2);
            else delta = at(k - 1) - at(k + 1);
            const double value = std::floor(at(k) + 0.5 + sign * delta / 8.0) + sign * detail;
            const int code = int(std::floor(value * (prescale ? 2.0 : 0.5)));
            Require(code >= -32768 && code <= 32767, "inverse range");
            dst.pixels[y * dst.stride + x] = int16_t(code);
        }
    }
    return dst;
}

struct Counts {
    int packets = 0, outputs = 0, psnr_planes = 0;
    size_t nonzero = 0;
    std::array<size_t, 4> samples{};
    double min_psnr = std::numeric_limits<double>::infinity();
};

void Compare(const HostOutput& out, const hc::Planes& reference, const hc::Planes& input,
             int level, EncodingQuality quality, Counts& counts) {
    constexpr int channel[] = {0, 2, 1}; // Public Y, Cb, Cr to wire Y, Cr, Cb.
    constexpr int divisor[] = {1, 4, 4, 16};
    for (int p = 0; p < 3; ++p) {
        const auto& want = reference[channel[p]];
        const auto& source = input[channel[p]];
        const auto& plane = out.planes[p];
        Require(plane.width == want.width && plane.height == want.height && plane.samples &&
                uintptr_t(plane.samples) % 16 == 0 && plane.pitch_bytes == ((size_t(want.width) * 2 + 15) / 16) * 16,
                "output plane layout");
        const bool measure = level == 0 && quality == EncodingQuality::FilmScan3;
        double sse = 0;
        for (int y = 0; y < want.height; ++y) {
            for (int x = 0; x < want.width; ++x) {
                const int code = plane.samples[y * (plane.pitch_bytes / 2) + x];
                const int expected = std::clamp(want.pixels[y * want.stride + x] / divisor[level], 0, 1023);
                if (code != expected) {
                    std::cerr << "level=" << level << " plane=" << p << " x=" << x << " y=" << y
                              << " actual=" << code << " expected=" << expected << '\n';
                    throw std::runtime_error("independent p10 comparison");
                }
                if (measure) {
                    const double error = code - source.pixels[y * source.stride + x];
                    sse += error * error;
                }
            }
        }
        const size_t active = size_t(want.width) * want.height;
        counts.samples[level] += active;
        if (measure) {
            const double psnr = sse == 0 ? std::numeric_limits<double>::infinity()
                                         : 10 * std::log10(1023.0 * 1023 * active / sse);
            Require(psnr > 35, "FilmScan3 source PSNR");
            counts.min_psnr = std::min(counts.min_psnr, psnr);
            ++counts.psnr_planes;
        }
    }
    ++counts.outputs;
}

// The pixel reference follows the packet's quantizers. Also bind this writer's
// first-frame packet to the requested quality before either reader uses them.
void CheckProfile(const Bytes& packet, const std::vector<GpuEntropyBandDescriptor>& bands,
                  int width, int height, EncodingQuality quality) {
    // The strict parse checked the group, index and three channel lengths.
    // Read only the header before the first sized chunk, never the coefficients.
    int stamps = 0, frames = 0;
    for (size_t i = (2 + 3) * 4; i + 4 <= packet.size(); i += 4) {
        int tag = (packet[i] << 8) | packet[i + 1];
        if (tag >= 0x8000) tag -= 0x10000;
        if (tag <= -0x2000) break;
        const int value = (packet[i + 2] << 8) | packet[i + 3];
        if (tag == -80) {
            Require(value == int(quality), "packet quality stamp");
            ++stamps;
        }
        if (tag == -69) {
            Require(value == 1, "first packet frame number");
            ++frames;
        }
    }
    Require(stamps == 1 && frames == 1, "missing or duplicate packet stamp");

    hypercine::QualityStateInput fresh;
    fresh.quality = quality;
    fresh.coding_width = width;
    fresh.coding_height = height;
    fresh.previous_fs_rate_limiter = hc::FilmScan3State{}.fs_rate_limiter;
    const auto expected = hypercine::CalculateQualityState(fresh);
    Require(expected.ok, "frame-zero quality state");
    // Wire order is coarsest first. The calculator stores finest first.
    for (int c = 0; c < 3; ++c) {
        for (int i = 0; i < 9; ++i) {
            const int slot = 12 * c + 4 * (2 - i / 3) + 1 + i % 3;
            Require(bands[10 * c + 1 + i].quantization == expected.quant[slot],
                    "packet quantizer differs from requested profile");
        }
    }
}

// Change one column per chroma ramp. A +1 changes only the three reduced
// pictures. A -2 changes only Full. Keep the original detailed luma.
struct RampCheck {
    int step = 0;
    std::array<hc::AlignedVector<uint16_t>, 4> luma;

    void Check(const HostOutput& out, int level) {
        const auto& y = out.planes[0];
        Require(y.pitch_bytes == size_t(y.width) * 2, "tight ramp luma");
        const auto end = y.samples + size_t(y.width) * y.height;
        if (step == 0) luma[level].assign(y.samples, end);
        else Require(std::equal(y.samples, end, luma[level].begin(), luma[level].end()),
                     "chroma step changed luma");

        // A unit ramp yields the lower midpoint of each group. The edge
        // LL changes by +4 or -4 around 16 * base + 60 (including bias).
        // The inverse rounds that step differently at each resolution.
        const int scale = 1 << level;
        for (int p : {1, 2}) {
            const auto& plane = out.planes[p];
            for (int row = 0; row < plane.height; ++row) {
                for (int x = 0; x < plane.width; ++x) {
                    const int col = p == 1 ? x : plane.width - 1 - x;
                    int want = (p == 1 ? 128 : 704) + col * scale + (scale - 1) / 2;
                    if (step == 1 && level > 0 && col < (level == 1 ? 2 : 1)) ++want;
                    if (step == -2 && level == 0 && col < 4) --want;
                    Require(plane.samples[row * (plane.pitch_bytes / 2) + x] == want,
                            "chroma ramp edge");
                }
            }
        }
    }
};

void CheckPacket(hc::FilmScan3Geometry size, const hc::Planes& input, EncodingQuality quality,
                 Counts& counts, RampCheck* ramp = nullptr) {
    hc::FilmScan3Encoder encoder(size, hc::WaveletIsa::Scalar);
    encoder.SetSessionQuality(quality);
    const auto frame = encoder.Encode(input);
    Require(encoder.session_quality() == quality && encoder.wavelet_isa() == hc::WaveletIsa::Scalar &&
            frame.state.frame_index == 0 && frame.state.previous_sample_bytes == 0, "fresh quality session");
    const Bytes packet(frame.sample.begin(), frame.sample.end());

    std::vector<GpuEntropyBandDescriptor> bands;
    DecodeError err{};
    Require(ParseCineFormCpuHostSample(packet.data(), packet.size(), bands, &err) && bands.size() == 30,
            "strict CPU packet parse");
    const int width = input[0].width, height = input[0].height;
    CheckProfile(packet, bands, width, height, quality);
    auto ll = [&](int c) {
        return ReadBand(packet, bands[10 * c], input[c].width / 8, height / 8, 0, counts.nonzero);
    };
    hc::Planes reference{ll(0), ll(1), ll(2)};
    DecoderConfig cfg;
    cfg.backend = DecodeBackend::CpuHost;
    cfg.maximum_width = width;
    cfg.maximum_height = height;
    cfg.slot_count = 1;
    cfg.host_worker_count = 1;
    Decoder decoder(cfg);
    Require(decoder.Initialize() == DecodeError::None, "CPU initialization");
    constexpr DecodeResolution levels[] = {DecodeResolution::Full, DecodeResolution::Half,
                                           DecodeResolution::Quarter, DecodeResolution::Eighth};
    for (int level = 3; level >= 0; --level) {
        if (level < 3) {
            const size_t before = counts.nonzero;
            for (int c = 0; c < 3; ++c) {
                auto& coarse = reference[c];
                auto detail = [&](int band) {
                    const int subband = band + 3 * (2 - level);
                    return ReadBand(packet, bands[10 * c + subband], coarse.width, coarse.height,
                                    subband, counts.nonzero);
                };
                const auto low = Expand(coarse, detail(2), false, false);
                const auto high = Expand(detail(1), detail(3), false, false);
                coarse = Expand(low, high, true, level == 1);
            }
            Require(counts.nonzero > before, "missing detail in encoder level");
        }
        DecodeRequest req;
        req.resolution = levels[level];
        req.orientation = DecodeOrientation::TopDown;
        req.range = DecodeRange::VideoSystems;
        req.format = DecodePixelFormat::HostYUV422P10;
        const auto ticket = decoder.QueueDecode(packet.data(), packet.size(), req, &err);
        Require(ticket && err == DecodeError::None && decoder.WaitForDecode(ticket).state == DecodeState::Ready,
                "CPU decode");
        HostOutput out{};
        Require(decoder.GetHostOutput(ticket, &out) && out.width == width / (1 << level) &&
                out.height == height / (1 << level) && out.plane_count == 3 && out.precision == 10 &&
                out.resolution == req.resolution && out.ticket.owner == ticket.owner && out.ticket.value == ticket.value,
                "host descriptor");
        Compare(out, reference, input, level, quality, counts);
        if (ramp) ramp->Check(out, level);
        Require(decoder.ReleaseOutput(ticket), "release ticket");
    }
    ++counts.packets;
}

void CheckRampTriplet(EncodingQuality quality, Counts& counts) {
    RampCheck ramp;
    for (int step : {0, 1, -2}) {
        auto input = Source(128, 72);
        for (int row = 0; row < 72; ++row) {
            for (int x = 0; x < 64; ++x) {
                const int code = x + (x == 0 ? step : 0);
                input[1].pixels[row * input[1].stride + 63 - x] = int16_t(704 + code); // Cr
                input[2].pixels[row * input[2].stride + x] = int16_t(128 + code);     // Cb
            }
        }
        ramp.step = step;
        CheckPacket({128, 72}, input, quality, counts, &ramp);
    }
}
} // namespace

int main() try {
    constexpr hc::FilmScan3Geometry sizes[] = {
        {128, 128}, {384, 216}, {1280, 720}, {1920, 1080}, {128, 72}, {1920, 1088}};
    constexpr EncodingQuality qualities[] = {
        EncodingQuality::Low, EncodingQuality::Medium, EncodingQuality::High,
        EncodingQuality::FilmScan1, EncodingQuality::FilmScan2, EncodingQuality::FilmScan3};
    Counts counts;
    for (const auto& size : sizes) {
        const auto input = Source(size.width, size.height);
        for (const auto quality : qualities) {
            std::cout << size.width << 'x' << size.height << " q=" << int(quality) << std::endl;
            CheckPacket(size, input, quality, counts);
        }
    }
    constexpr std::array<size_t, 4> expected{62312448, 15578112, 3894528, 973632};
    Require(counts.packets == 36 && counts.outputs == 144 && counts.psnr_planes == 18 &&
            counts.samples == expected, "packet matrix coverage");
    std::cout << "PASS packets=" << counts.packets << " outputs=" << counts.outputs
              << " nonzero=" << counts.nonzero << " minimum FilmScan3 PSNR=" << counts.min_psnr
              << " dB, exact Full/Half/Quarter/Eighth";
    for (auto n : counts.samples) std::cout << ' ' << n;
    std::cout << '\n';

    Counts ramps;
    for (const auto quality : qualities) CheckRampTriplet(quality, ramps);
    constexpr std::array<size_t, 4> ramp_samples{331776, 82944, 20736, 5184};
    Require(ramps.packets == 18 && ramps.outputs == 72 && ramps.psnr_planes == 9 &&
            ramps.samples == ramp_samples, "ramp triplet coverage");
    std::cout << "PASS chroma ramps packets=" << ramps.packets << " outputs=" << ramps.outputs
              << " minimum FilmScan3 PSNR=" << ramps.min_psnr << " dB\n";
    return 0;
} catch (const std::exception& e) {
    std::cerr << "FAIL " << e.what() << '\n';
    return 1;
}
