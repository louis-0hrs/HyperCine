// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "../core/decode_cpu.h"
#include "../core/decode_spatial_geometry.h"
#include "../core/standalone_codebook.h"
#include <algorithm>
#include <limits>
#include <utility>

namespace HyperCine {
namespace {
namespace book = hypercine::standalone::detail;
struct Symbol {
    enum Kind { Invalid, ZeroRun, Coefficient, End } kind = Invalid;
    int value = 0;
};
// Fixed binary prefix tree built from the same immutable table-17 data as the
// encoder. No SDK code, generated FSM, or per-packet table allocation.
struct Table17 {
    struct Node { std::array<unsigned, 2> child{}; Symbol symbol; };
    std::array<Node, 1037> nodes{};
    unsigned next = 1;
    bool valid = true;
    constexpr void Add(uint32_t bits, unsigned count, Symbol sym) {
        unsigned at = 0;
        while (count) {
            if (nodes[at].symbol.kind != Symbol::Invalid) { valid = false; return; }
            auto& target = nodes[at].child[(bits >> --count) & 1u];
            if (!target) {
                if (next == nodes.size()) { valid = false; return; }
                target = next++;
            }
            at = target;
        }
        if (nodes[at].symbol.kind != Symbol::Invalid || nodes[at].child[0] || nodes[at].child[1]) {
            valid = false;
            return;
        }
        nodes[at].symbol = sym;
    }
    constexpr Table17() {
        for (auto r : book::runs17) Add(r.code.bits, r.code.size, {Symbol::ZeroRun, int(r.count)});
        for (int m = 1; m < 256; ++m) {
            const auto code = book::magnitude17[m];
            const int expanded = m + (m * m * m * 3) / 65536; // floor(m^3 * 768 / 256^3)
            Add(code.bits << 1, code.size + 1, {Symbol::Coefficient, expanded});
            Add((code.bits << 1) | 1, code.size + 1, {Symbol::Coefficient, -expanded});
        }
        Add(book::band_end17.bits, book::band_end17.size, {Symbol::End, 0});
    }
};
constexpr Table17 table;
static_assert(table.valid && table.next == table.nodes.size(),
              "unexpected table-17 prefix tree");

struct BitReader {
    const uint8_t* data;
    size_t bytes;
    size_t pos = 0;
    unsigned Bit() {
        const auto value = (data[pos / 8] >> (7 - pos % 8)) & 1u;
        ++pos;
        return value;
    }
    Symbol Read() {
        unsigned node = 0;
        while (pos / 8 < bytes) {
            node = table.nodes[node].child[Bit()];
            if (!node) break;
            const auto symbol = table.nodes[node].symbol;
            if (symbol.kind != Symbol::Invalid) return symbol;
        }
        return {};
    }
    bool EndAndPadding() {
        if (Read().kind != Symbol::End || (pos + 31) / 32 != bytes / 4) return false;
        while (pos / 8 < bytes) if (Bit()) return false;
        return true;
    }
};

inline bool StoreSigned(int value, int16_t& dst) {
    if (static_cast<unsigned>(value + 32768) > 65535u) return false;
    dst = static_cast<int16_t>(value);
    return true;
}

// Exact arithmetic floor division by 2^shift using unsigned operations only
// (zero UB in ISO C++17; compiles to a single arithmetic right shift on x64).
// Equivalent to value / (1 << shift) - (value % (1 << shift) < 0 ? 1 : 0).
template <unsigned Shift>
inline int FloorShift(int value) {
    static_assert(Shift >= 1u && Shift <= 31u, "invalid shift");
    const uint32_t u = static_cast<uint32_t>(value);
    const uint32_t sign_mask = 0u - (u >> 31);
    return static_cast<int>((u >> Shift) | (sign_mask << (32u - Shift)));
}

struct Pair { int even, odd; };
// One inverse 2-6 prediction for boundary or interior samples. Intermediate
// arithmetic is 32-bit; FloorShift<3> implements exact floor division by 8.
inline Pair PredictEdgeStart(int center, int a, int b, int high) {
    return {FloorShift<3>(11 * center - 4 * a + b + 4) + high,
            FloorShift<3>(5 * center + 4 * a - b + 4) - high};
}
inline Pair PredictEdgeEnd(int center, int a, int b, int high) {
    return {FloorShift<3>(5 * center + 4 * a - b + 4) + high,
            FloorShift<3>(11 * center - 4 * a + b + 4) - high};
}
inline Pair PredictInterior(int prev, int center, int next, int high) {
    const int slope = prev - next;
    return {center + FloorShift<3>(slope + 4) + high,
            center + FloorShift<3>(4 - slope) - high};
}

template <bool Descale>
inline bool WriteHorizRow(const int16_t* low, const int16_t* high, int w, int16_t* dst) {
    const Pair p0 = PredictEdgeStart(low[0], low[1], low[2], high[0]);
    const int e0 = Descale ? p0.even * 2 : FloorShift<1>(p0.even);
    const int o0 = Descale ? p0.odd * 2 : FloorShift<1>(p0.odd);
    if (!StoreSigned(e0, dst[0]) || !StoreSigned(o0, dst[1])) return false;
    for (int x = 1; x < w - 1; ++x) {
        const Pair p = PredictInterior(low[x - 1], low[x], low[x + 1], high[x]);
        const int ev = Descale ? p.even * 2 : FloorShift<1>(p.even);
        const int od = Descale ? p.odd * 2 : FloorShift<1>(p.odd);
        if (!StoreSigned(ev, dst[2 * x]) || !StoreSigned(od, dst[2 * x + 1])) return false;
    }
    const int last = w - 1;
    const Pair pe = PredictEdgeEnd(low[last], low[last - 1], low[last - 2], high[last]);
    const int ee = Descale ? pe.even * 2 : FloorShift<1>(pe.even);
    const int oe = Descale ? pe.odd * 2 : FloorShift<1>(pe.odd);
    return StoreSigned(ee, dst[2 * last]) && StoreSigned(oe, dst[2 * last + 1]);
}
} // namespace

void CpuDecodePlane::Allocate(int w, int h) {
    width = w;
    height = h;
    stride = decode_spatial::PitchSamples(size_t(w));
    samples.assign(stride * size_t(h), 0);
}

bool DecodeCpuHostBand(const uint8_t* packet, size_t size, const GpuEntropyBandDescriptor& d,
                       CpuDecodePlane& output) {
    if (!packet || d.payload_offset > size || d.payload_bytes > size - d.payload_offset ||
        !d.payload_bytes || d.width < 3 || d.height < 3 ||
        d.width > CpuHostMaximumWidth / 2 || d.height > CpuHostMaximumHeight / 2) return false;
    const auto* payload = packet + d.payload_offset;
    output.Allocate(d.width, d.height);
    if (d.method == BandEncodingMethod::LowPass16S) {
        const auto count = size_t(d.width) * size_t(d.height);
        if (d.payload_bytes != count * 2 || d.channel_offset != CpuHostLowpassBias(d.width)) return false;
        // Legacy YU64 reads odd-width LL as unsigned single words, even
        // widths as signed pairs. Apply the offset once before any inverse.
        const bool odd_width = (d.width & 1) != 0;
        for (size_t i = 0; i < count; ++i) {
            const int word = (int(payload[2 * i]) << 8) | payload[2 * i + 1];
            const int value = (odd_width || word < 32768) ? word : word - 65536;
            const auto dst = (i / size_t(d.width)) * output.stride + i % size_t(d.width);
            output.samples[dst] = static_cast<int16_t>(std::min(32767, value + d.channel_offset));
        }
        return true;
    }
    if (d.method != BandEncodingMethod::RunLengthVLC || d.payload_bytes % 4 || d.codebook_id != 1 ||
        d.difference_coding || d.has_peaks || d.quantization <= 0 || d.quantization > 65535) return false;
    // Legacy GOP1 highpass runs include the zero gap after every row,
    // including the last (docs/ENTROPY.md). Raw LL above is tightly packed.
    if (d.pitch_samples != output.stride || d.pitch_bytes != output.stride * sizeof(int16_t) ||
        d.coefficient_count != output.samples.size()) return false;
    const auto count = d.coefficient_count;
    BitReader reader{payload, d.payload_bytes};
    for (size_t i = 0; i < count;) {
        const auto symbol = reader.Read();
        if (symbol.kind == Symbol::ZeroRun) {
            if (size_t(symbol.value) > count - i) return false;
            i += size_t(symbol.value);
        } else if (symbol.kind == Symbol::Coefficient) {
            if (i % d.pitch_samples >= size_t(d.width) ||
                !StoreSigned(symbol.value * d.quantization, output.samples[i])) return false;
            ++i;
        } else return false; // Invalid/truncated code or premature end.
    }
    return reader.EndAndPadding();
}

bool InverseCpuHostStage(const CpuDecodePlane& ll, const CpuDecodePlane& lh,
                         const CpuDecodePlane& hl, const CpuDecodePlane& hh,
                         bool descale, CpuDecodePlane& output, CpuVerticalObserver observe, void* context) {
    const int w = ll.width, h = ll.height;
    if (w < 3 || h < 3 || w > CpuHostMaximumWidth / 2 || h > CpuHostMaximumHeight / 2) return false;
    for (const auto* p : {&ll, &lh, &hl, &hh})
        if (p == &output || p->width != w || p->height != h || p->stride < size_t(w) ||
            p->stride > p->samples.size() / size_t(h)) return false;
    output.Allocate(2 * w, 2 * h);
    CpuDecodePlane rows;
    rows.Allocate(w, 4);
    int16_t* const r0 = rows.samples.data();
    int16_t* const r1 = r0 + rows.stride;
    int16_t* const r2 = r1 + rows.stride;
    int16_t* const r3 = r2 + rows.stride;
    for (int y = 0; y < h; ++y) {
        const int16_t* const ll_c = ll.samples.data() + size_t(y) * ll.stride;
        const int16_t* const lh_c = lh.samples.data() + size_t(y) * lh.stride;
        const int16_t* const hl_c = hl.samples.data() + size_t(y) * hl.stride;
        const int16_t* const hh_c = hh.samples.data() + size_t(y) * hh.stride;
        if (y == 0) {
            const int16_t* const ll_1 = ll_c + ll.stride;
            const int16_t* const ll_2 = ll_1 + ll.stride;
            const int16_t* const lh_1 = lh_c + lh.stride;
            const int16_t* const lh_2 = lh_1 + lh.stride;
            for (int x = 0; x < w; ++x) {
                const Pair low = PredictEdgeStart(ll_c[x], ll_1[x], ll_2[x], hl_c[x]);
                const Pair high = PredictEdgeStart(lh_c[x], lh_1[x], lh_2[x], hh_c[x]);
                if (!StoreSigned(FloorShift<1>(low.even), r0[x]) ||
                    !StoreSigned(FloorShift<1>(low.odd), r1[x]) ||
                    !StoreSigned(FloorShift<1>(high.even), r2[x]) ||
                    !StoreSigned(FloorShift<1>(high.odd), r3[x])) return false;
            }
        } else if (y == h - 1) {
            const int16_t* const ll_m1 = ll_c - ll.stride;
            const int16_t* const ll_m2 = ll_m1 - ll.stride;
            const int16_t* const lh_m1 = lh_c - lh.stride;
            const int16_t* const lh_m2 = lh_m1 - lh.stride;
            for (int x = 0; x < w; ++x) {
                const Pair low = PredictEdgeEnd(ll_c[x], ll_m1[x], ll_m2[x], hl_c[x]);
                const Pair high = PredictEdgeEnd(lh_c[x], lh_m1[x], lh_m2[x], hh_c[x]);
                if (!StoreSigned(FloorShift<1>(low.even), r0[x]) ||
                    !StoreSigned(FloorShift<1>(low.odd), r1[x]) ||
                    !StoreSigned(FloorShift<1>(high.even), r2[x]) ||
                    !StoreSigned(FloorShift<1>(high.odd), r3[x])) return false;
            }
        } else {
            const int16_t* const ll_p = ll_c - ll.stride;
            const int16_t* const ll_n = ll_c + ll.stride;
            const int16_t* const lh_p = lh_c - lh.stride;
            const int16_t* const lh_n = lh_c + lh.stride;
            for (int x = 0; x < w; ++x) {
                const Pair low = PredictInterior(ll_p[x], ll_c[x], ll_n[x], hl_c[x]);
                const Pair high = PredictInterior(lh_p[x], lh_c[x], lh_n[x], hh_c[x]);
                if (!StoreSigned(FloorShift<1>(low.even), r0[x]) ||
                    !StoreSigned(FloorShift<1>(low.odd), r1[x]) ||
                    !StoreSigned(FloorShift<1>(high.even), r2[x]) ||
                    !StoreSigned(FloorShift<1>(high.odd), r3[x])) return false;
            }
        }
        if (observe) observe(rows, context);
        int16_t* const dst0 = output.samples.data() + size_t(2 * y) * output.stride;
        int16_t* const dst1 = dst0 + output.stride;
        // The middle stage substitutes *2 for the horizontal /2.
        // A post-transform *4 would discard one bit before scaling.
        if (descale) {
            if (!WriteHorizRow<true>(r0, r2, w, dst0) || !WriteHorizRow<true>(r1, r3, w, dst1)) return false;
        } else {
            if (!WriteHorizRow<false>(r0, r2, w, dst0) || !WriteHorizRow<false>(r1, r3, w, dst1)) return false;
        }
    }
    return true;
}

bool ReconstructCpuHostFrame(const uint8_t* packet, size_t size,
                             const std::vector<GpuEntropyBandDescriptor>& bands,
                             DecodeResolution resolution, CpuDecodedFrame& out, CpuDecodeTrace* trace) {
    using namespace decode_spatial;
    if (trace) *trace = {};
    if (!ValidResolution(resolution) || bands.size() != ChannelCount * SubbandsPerChannel) return false;
    // The strict parser has already validated framing and geometry for all 30
    // descriptors, including bands whose compressed payload won't be read.
    const auto& finest_y = bands[FirstHighpass(0)];
    if (finest_y.width < 32 || finest_y.width > CpuHostMaximumWidth / 2 || finest_y.width % 8 ||
        finest_y.height < 32 || finest_y.height > CpuHostMaximumHeight / 2 || finest_y.height % 4) return false;
    const Plan plan{2 * finest_y.width, 2 * finest_y.height, resolution};
    CpuDecodedFrame frame;
    // Each omitted ordinary inverse supplies a net DC /4; the middle
    // prescale-2 inverse is DC-neutral apart from its integer rounding.
    const unsigned shift = resolution == DecodeResolution::Full ? 0u :
                           resolution == DecodeResolution::Eighth ? 4u : 2u;
    for (int ch = 0; ch < ChannelCount; ++ch) {
        const auto* d = bands.data() + ch * SubbandsPerChannel;
        const auto decode = [&](int sb, CpuDecodePlane& plane) {
            const auto expected = plan.BandPlane(ch, sb);
            if (d[sb].channel != ch || d[sb].subband != sb || d[sb].level != BandLevel(sb) ||
                d[sb].band != BandIndex(sb) || d[sb].width != expected.width || d[sb].height != expected.height ||
                !DecodeCpuHostBand(packet, size, d[sb], plane)) return false;
            if (trace) trace->entropy[ch] |= 1u << sb;
            return true;
        };
        CpuDecodePlane ll;
        if (!decode(0, ll)) return false;
        for (int sb = 1; sb < plan.BandCount(); sb += 3) {
            CpuDecodePlane lh, hl, hh, next;
            if (!decode(sb, lh) || !decode(sb + 1, hl) || !decode(sb + 2, hh) ||
                !InverseCpuHostStage(ll, lh, hl, hh, d[sb].prescale == 2, next)) return false;
            if (trace) trace->inverse[ch] |= 1u << BandLevel(sb);
            ll = std::move(next);
        }
        const auto expected = plan.Output(ch);
        if (ll.width != expected.width || ll.height != expected.height) return false;
        auto& dst = frame.planes[PublicPlaneIndex(ch)];
        dst.width = ll.width;
        dst.height = ll.height;
        dst.stride = ll.stride;
        const size_t n = ll.samples.size();
        dst.samples.resize(n);
        const int16_t* src_p = ll.samples.data();
        uint16_t* dst_p = dst.samples.data();
        // Negative values end up at zero regardless of scale.
        if (shift == 0u) {
            for (size_t i = 0; i < n; ++i) {
                const int v = src_p[i];
                dst_p[i] = static_cast<uint16_t>(v <= 0 ? 0 : (v >= 1023 ? 1023 : v));
            }
        } else if (shift == 2u) {
            for (size_t i = 0; i < n; ++i) {
                const int v = src_p[i] <= 0 ? 0 : (int(src_p[i]) >> 2);
                dst_p[i] = static_cast<uint16_t>(v >= 1023 ? 1023 : v);
            }
        } else {
            for (size_t i = 0; i < n; ++i) {
                const int v = src_p[i] <= 0 ? 0 : (int(src_p[i]) >> shift);
                dst_p[i] = static_cast<uint16_t>(v >= 1023 ? 1023 : v);
            }
        }
    }
    out = std::move(frame);
    return true;
}
} // namespace HyperCine
