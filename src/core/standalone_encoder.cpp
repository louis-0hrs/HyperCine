// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "hypercine/standalone.h"
#include "standalone_codebook.h"
#include "entropy_fast.h"
#include <algorithm>
#include <array>
#include <cstring>
#include <stdexcept>
#include <utility>
#if defined(_MSC_VER)
#include <cstdlib>
#endif

#if defined(_MSC_VER)
#define HYPERCINE_ENTROPY_ALWAYS_INLINE __forceinline
#define HYPERCINE_ENTROPY_NOINLINE __declspec(noinline)
#elif defined(__GNUC__) || defined(__clang__)
#define HYPERCINE_ENTROPY_ALWAYS_INLINE __attribute__((always_inline)) inline
#define HYPERCINE_ENTROPY_NOINLINE __attribute__((noinline, cold))
#else
#define HYPERCINE_ENTROPY_ALWAYS_INLINE inline
#define HYPERCINE_ENTROPY_NOINLINE
#endif

namespace hypercine { namespace standalone {
namespace {
// Wire tags from frozen Codec/codec.h; no SDK declarations enter this target.
enum WireTag {
    kSampleType = 1,
    kIndex = 2,
    kIndexEntry = 3,
    kMarker = 4,
    kTransformType = 10,
    kFrameCount = 11,
    kChannelCount = 12,
    kWaveletCount = 13,
    kSubbandCount = 14,
    kSpatialCount = 15,
    kFirstWavelet = 16,
    kFrameWidth = 20,
    kFrameHeight = 21,
    kFrameTrailer = 24,
    kLowpassSubband = 25,
    kLevelCount = 26,
    kLowpassWidth = 27,
    kLowpassHeight = 28,
    kMarginTop = 29,
    kMarginBottom = 30,
    kMarginLeft = 31,
    kMarginRight = 32,
    kPixelOffset = 33,
    kLowpassQuantization = 34,
    kPixelDepth = 35,
    kWaveletType = 37,
    kWaveletNumber = 38,
    kWaveletLevelTag = 39,
    kBandCount = 40,
    kHighpassWidth = 41,
    kHighpassHeight = 42,
    kLowpassBorder = 43,
    kHighpassBorder = 44,
    kLowpassScale = 45,
    kLowpassDivisor = 46,
    kBandNumber = 48,
    kBandWidth = 49,
    kBandHeight = 50,
    kBandSubband = 51,
    kBandEncoding = 52,
    kBandQuantization = 53,
    kBandScale = 54,
    kBandHeader = 55,
    kBandTrailer = 56,
    kChannel = 62,
    kSampleFlags = 68,
    kFrameNumber = 69,
    kPrecision = 70,
    kCodingFlags = 72,
    kQualityLow = 80,
    kQualityHigh = 81,
    kPrescale = 83,
    kEncodedFormat = 84,
    kDisplayHeight = 85,
    kColorSpace = 91,
    kSubbandSize = 0x2000, kLevelSize = 0x2100, kSampleSize = 0x2200
};
// Inverse of table17's integer cubic decompanding, identical tie policy to
// FillVleTable: largest mapped index <= magnitude, clamped to 1023.
constexpr std::array<unsigned,1024> InverseCubic() {
    std::array<unsigned,1024> cubic{};
    for (unsigned i=1;i<256;++i) {
        const unsigned m=std::min(1023u,i+static_cast<unsigned>((uint64_t{768}*i*i*i)/(256u*256u*256u)));
        cubic[m]=i;
    }
    unsigned previous=0;
    for(auto& x:cubic) { if (x) previous=x; else x=previous; }
    return cubic;
}
inline constexpr auto kInverseCubic=InverseCubic();
class Sample {
    // 27 HP bands contain <2*frame_pixels coefficients, <=4 bytes each.
    // Final LL payload and all headers fit in the remaining conservative bound.
    static constexpr std::size_t kCapacity = 8*kMaxPixels + 16384;
    void Check(std::size_t extra) const {
        if (extra > kCapacity-bytes.size()) throw std::length_error("sample capacity exceeded");
    }
public:
    std::vector<uint8_t> bytes;
    void U16(unsigned x) { Check(2); bytes.push_back(static_cast<uint8_t>(x>>8)); bytes.push_back(static_cast<uint8_t>(x)); }
    void Tag(int tag, unsigned value) {
        if (value>65535) throw std::length_error("wire tag value exceeds 16 bits");
        U16(static_cast<uint16_t>(tag)); U16(value); }
    void Append(const std::vector<uint8_t>& v) { Check(v.size()); bytes.insert(bytes.end(),v.begin(),v.end()); }
    void Patch32(std::size_t at, uint32_t value) {
        if (at > bytes.size() || bytes.size()-at < 4) throw std::out_of_range("sample patch");
        for (unsigned i=0;i<4;++i) bytes[at+i] = static_cast<uint8_t>(value >> (24-i*8));
    }
    std::size_t Begin(unsigned tag) { const auto n=bytes.size(); Tag(tag,0); return n; }
    void End(std::size_t at, unsigned tag) {
        if (bytes.size()%4 || bytes.size()<at+4) throw std::logic_error("unaligned chunk");
        const auto words=(bytes.size()-at-4)/4;
        if (words>0xFFFFFF) throw std::length_error("sample chunk too large");
        Patch32(at,(static_cast<uint32_t>(-static_cast<int>(tag | (words>>16)))<<16) | (words&65535));
    }
};
void Lowpass(Sample& s, const Plane& p) {
    s.Tag(kMarker,0x1A4A); s.Tag(kLowpassSubband,0); s.Tag(kLevelCount,3); s.Tag(kLowpassWidth,p.width); s.Tag(kLowpassHeight,p.height);
    for (int tag : {kMarginLeft,kMarginTop,kMarginRight,kMarginBottom,kPixelOffset}) s.Tag(tag,0);
    s.Tag(kLowpassQuantization,1); s.Tag(kPixelDepth,16);
    const auto start=s.Begin(kSubbandSize);
    s.Tag(kMarker,0x0F0F);
    for(int y=0;y<p.height;++y) for(int x=0;x<p.width;++x) s.U16(static_cast<uint16_t>(p.pixels[y*p.stride+x]));
    s.Tag(kMarker,0x1B4B); s.End(start,kSubbandSize);
}
}
struct FusedCode { uint32_t bits; uint8_t size; };
constexpr std::array<FusedCode,1024> FusedMagnitude() {
    std::array<FusedCode,1024> out{};
    for (unsigned m=0;m<1024;++m) {
        const auto code=detail::magnitude17[kInverseCubic[m]];
        // Sign bit is OR-ed into the vacated low bit. Size already includes it.
        out[m]=FusedCode{code.bits << 1, static_cast<uint8_t>(code.size + 1)};
    }
    return out;
}
inline constexpr auto kFusedMagnitude=FusedMagnitude();
namespace {
[[noreturn]] void EntropyCapacityExceeded() {
    throw std::length_error("entropy capacity exceeded");
}
constexpr uint32_t PortableSwapBytes32(uint32_t word) noexcept {
    return ((word & 0x000000FFu) << 24) | ((word & 0x0000FF00u) << 8) |
           ((word & 0x00FF0000u) >> 8) | ((word & 0xFF000000u) >> 24);
}
static_assert(PortableSwapBytes32(0x01020304u) == 0x04030201u, "big-endian wire byte order");
inline uint32_t SwapBytes32(uint32_t word) {
#if defined(_MSC_VER)
    return static_cast<uint32_t>(_byteswap_ulong(word));
#elif defined(__GNUC__) || defined(__clang__)
    return __builtin_bswap32(word);
#else
    return PortableSwapBytes32(word);
#endif
}
HYPERCINE_ENTROPY_ALWAYS_INLINE void PutLocal(
    uint64_t& cache, unsigned& pending, uint8_t*& out, uint8_t* end,
    uint32_t code, unsigned size) {
    cache = (cache << size) | code;
    pending += size;
    if (pending < 32u) return;
    pending -= 32u;
    if (end - out < 4) EntropyCapacityExceeded();
    const auto word = static_cast<uint32_t>(cache >> pending);
    const uint32_t be = SwapBytes32(word);
    std::memcpy(out, &be, 4);
    out += 4;
}
struct BitState { uint64_t cache; unsigned pending; uint8_t* out; };
HYPERCINE_ENTROPY_NOINLINE
BitState FlushLongRun(BitState s, uint8_t* end, unsigned run) {
    for (const auto& r : detail::runs17) while (run >= r.count) {
        PutLocal(s.cache, s.pending, s.out, end, r.code.bits, r.code.size);
        run -= r.count;
    }
    return s;
}
// Copies into the cold call. The hot cache itself is never addressed, so a
// run below 12 can stay in a register.
HYPERCINE_ENTROPY_ALWAYS_INLINE void FlushRun(
    uint64_t& cache, unsigned& pending, uint8_t*& out, uint8_t* end, unsigned run) {
    if (run < 12u) {
        PutLocal(cache, pending, out, end, 0, run);
        return;
    }
    BitState s = FlushLongRun(BitState{cache, pending, out}, end, run);
    cache = s.cache;
    pending = s.pending;
    out = s.out;
}
struct ReadyCode { uint32_t bits; unsigned size; };
HYPERCINE_ENTROPY_ALWAYS_INLINE ReadyCode PrepCoefficient(int v) {
    const unsigned magnitude = static_cast<unsigned>(v < 0 ? -v : v);
    const auto code = kFusedMagnitude[magnitude < 1024u ? magnitude : 1023u];
    return ReadyCode{code.bits | static_cast<uint32_t>(v < 0), code.size};
}
// Dense FilmScan 1 bands keep almost every nonzero inside -128..127.
// The signed entry already includes the sign bit and the extra size.
constexpr std::array<ReadyCode,256> HotSigned() {
    std::array<ReadyCode,256> out{};
    for (int i=0;i<256;++i) {
        const int v=i-128;
        const unsigned mag=static_cast<unsigned>(v<0 ? -v : v);
        const auto code=kFusedMagnitude[mag];
        out[static_cast<unsigned>(i)]=ReadyCode{code.bits | static_cast<uint32_t>(v<0), code.size};
    }
    return out;
}
inline constexpr auto kHotSigned=HotSigned();
static_assert(kHotSigned[128].bits==0 && kHotSigned[128].size==2);
HYPERCINE_ENTROPY_ALWAYS_INLINE ReadyCode PrepFast(int v) {
    const unsigned idx=static_cast<unsigned>(v+128);
    if (idx<256u) return kHotSigned[idx];
    return PrepCoefficient(v);
}
HYPERCINE_ENTROPY_NOINLINE
std::vector<uint8_t> PackHighpassChecked(const Plane& p, detail::EntropyBits& bits) {
    unsigned run=0;
    auto flush=[&] {
        if(run<12u) {
            if(run) bits.Put(0,run);
            run=0;
            return;
        }
        for(const auto& r:detail::runs17) while(run>=r.count) {
            bits.Put(r.code.bits,r.code.size); run-=r.count;
        }
    };
    for(int y=0;y<p.height;++y) for(int x=0;x<p.width;++x) {
        const int v=p.samples()[y*p.stride+x];
        if (!v) { ++run; continue; }
        if(run) flush();
        const auto magnitude=static_cast<unsigned>(v<0 ? -v:v);
        const auto code=detail::magnitude17[kInverseCubic[std::min(1023u,magnitude)]];
        bits.Put((code.bits<<1) | (v<0 ? 1u:0u),code.size+1);
    }
    flush(); bits.Put(detail::band_end17.bits,detail::band_end17.size); bits.Finish();
    return std::move(bits.bytes);
}
}
std::vector<uint8_t> PackHighpass(const Plane& p, std::size_t capacity) {
    if (p.width<1 || p.width>kMaxDimension || p.width%8 || p.height<1 || p.height>kMaxDimension || p.stride<p.width || p.stride%8 ||
        !PlaneStorageFits(p.stride,p.height) ||
        p.sample_count()<static_cast<std::size_t>(p.stride)*p.height)
        throw std::invalid_argument("invalid entropy plane");
    // <=26 bits per signed coefficient plus the 26-bit end marker and word
    // padding fit in 4*(N+1) bytes: one bounded allocation, no vector growth.
    const std::size_t coefficients=static_cast<std::size_t>(p.width)*static_cast<std::size_t>(p.height);
    const std::size_t bound=4*(coefficients+1);
    // runs17 is greedy and has no length between 1 and 12. A shorter run is
    // only the terminal 1-bit zero repeated, so it can be one shift.
    static_assert(sizeof(detail::runs17)/sizeof(detail::runs17[0])==8);
    static_assert(detail::runs17[6].count==12);
    static_assert(detail::runs17[7].count==1 && detail::runs17[7].code.size==1 && detail::runs17[7].code.bits==0);
    detail::EntropyBits bits(capacity,bound);
    // The checked emitter rejects a short caller capacity. The unchecked emitter
    // is only for a capacity that already covers the proven bound, so it cannot
    // accept a coefficient stream the checked emitter would have refused.
    if (capacity<bound) return PackHighpassChecked(p, bits);
    bits.BeginUnchecked(bound);
    unsigned run=0;
    uint64_t cache=0;
    unsigned pending=0;
    uint8_t* out=bits.UncheckedData();
    uint8_t* const end=out+bound;
    const int width=p.width;
    const int height=p.height;
    const int stride=p.stride;
    const int16_t* base=p.samples();
    // The code for a coefficient does not depend on the bit cache. Load it
    // before flushing the zero run that precedes it, and load the next one
    // before shifting the current one in. A short run never takes the
    // cache's address, so the cache stays in a register across it.
    for(int y=0;y<height;++y) {
        const int16_t* row=base+static_cast<std::size_t>(y)*static_cast<std::size_t>(stride);
        int x=0;
        while(x<width) {
            while(x<width && row[x]==0) { ++run; ++x; }
            if(x==width) break;
            ReadyCode cur=PrepFast(row[x]);
            ++x;
            if(run) { FlushRun(cache, pending, out, end, run); run=0; }
            // The table load is used a few instructions later in the one-ahead
            // loop, so it does not hide. Hold one more code. The puts stay in
            // order. This is not the four-wide unroll: that loaded a group and
            // then shifted with no load in flight.
            if(x<width && row[x]!=0) {
                ReadyCode nxt=PrepFast(row[x]);
                ++x;
                while(x<width && row[x]!=0) {
                    ReadyCode ahead=PrepFast(row[x]);
                    PutLocal(cache, pending, out, end, cur.bits, cur.size);
                    cur=nxt;
                    nxt=ahead;
                    ++x;
                }
                PutLocal(cache, pending, out, end, cur.bits, cur.size);
                cur=nxt;
            }
            PutLocal(cache, pending, out, end, cur.bits, cur.size);
        }
    }
    if(run) { FlushRun(cache, pending, out, end, run); run=0; }
    PutLocal(cache, pending, out, end, detail::band_end17.bits, detail::band_end17.size);
    if(pending) PutLocal(cache, pending, out, end, 0, 32u-pending);
    bits.CommitUnchecked(static_cast<std::size_t>(out-bits.UncheckedData()));
    return std::move(bits.bytes);
}
std::vector<uint8_t> EncodeBgra(const uint8_t* data, std::size_t bytes, int width, int height, std::size_t stride) {
    auto planes=ConvertBgra(data,bytes,width,height,stride);
    Sample s;
    s.Tag(kSampleType,9); s.Tag(kIndex,3);
    const auto index=s.bytes.size(); for(int i=0;i<3;++i) s.Tag(kIndexEntry,i);
    s.Tag(kTransformType,0); s.Tag(kFrameCount,1); s.Tag(kChannelCount,3); s.Tag(kEncodedFormat,1); s.Tag(-kColorSpace,2);
    s.Tag(kWaveletCount,3); s.Tag(kSubbandCount,10); s.Tag(kSpatialCount,2); s.Tag(kFirstWavelet,3);
    s.Tag(kFrameWidth,width); s.Tag(kFrameHeight,height); s.Tag(-kFrameNumber,0); s.Tag(kPrecision,10);
    s.Tag(-kDisplayHeight,height); s.Tag(-kQualityLow,6); s.Tag(-kQualityHigh,0); s.Tag(kPrescale,kSubbandSize); // 10-bit prescale 0,2,0
    const auto sample=s.Begin(kSampleSize);
    s.Tag(kSampleFlags,1); // progressive
    for(int c=0;c<3;++c) {
        if(c) { s.Tag(kSampleType,3); s.Tag(kChannel,c); }
        const auto begin=s.bytes.size();
        auto l1=ForwardLevel(planes[c],0);
        auto l2=ForwardLevel(l1.bands[0],2);
        auto l3=ForwardLevel(l2.bands[0],0);
        Lowpass(s,l3.bands[0]);
        WaveletLevel* levels[]={&l1,&l2,&l3};
        int subband=1;
        for(int lv=2;lv>=0;--lv) {
            auto& bands=levels[lv]->bands;
            const auto& p=bands[0];
            s.Tag(kMarker,0x0D0D); s.Tag(kWaveletType,lv==0?5:3); s.Tag(kWaveletNumber,lv+1); s.Tag(kWaveletLevelTag,lv+1);
            s.Tag(kBandCount,4); s.Tag(kHighpassWidth,p.width); s.Tag(kHighpassHeight,p.height);
            s.Tag(kLowpassBorder,0); s.Tag(kHighpassBorder,0); s.Tag(kLowpassScale,4u<<(2*lv)); s.Tag(kLowpassDivisor,0);
            const auto level=s.Begin(kLevelSize);
            for(int b=1;b<4;++b) {
                auto& band=bands[b];
                // Fixed FS3 initial low-frequency quantization, no rate control.
                constexpr unsigned quant=2;
                for(auto& v:band.pixels) v=Quantize(v,quant);
                const auto coeff=PackHighpass(band,4*(static_cast<std::size_t>(band.width)*band.height+1));
                s.Tag(kMarker,0x0E0E); s.Tag(kBandNumber,b); s.Tag(kCodingFlags,1);
                s.Tag(kBandWidth,band.width); s.Tag(kBandHeight,band.height); s.Tag(kBandSubband,subband++);
                s.Tag(kBandEncoding,3); s.Tag(kBandQuantization,quant); s.Tag(kBandScale,(b==3?1u:2u)<<(2*lv));
                const auto chunk=s.Begin(kSubbandSize); s.Tag(kBandHeader,0);
                s.Append(coeff);
                s.Tag(kBandTrailer,0); s.End(chunk,kSubbandSize);
            }
            s.Tag(kMarker,0x0C0C); s.End(level,kLevelSize);
        }
        s.Patch32(index+4*c,static_cast<uint32_t>(s.bytes.size()-begin));
    }
    s.Tag(kFrameTrailer,0); s.End(sample,kSampleSize);
    return std::move(s.bytes);
}
std::vector<uint8_t> EncodeBgra128(const uint8_t* data, std::size_t bytes, std::size_t stride) {
    return EncodeBgra(data,bytes,128,128,stride);
}
}}
#undef HYPERCINE_ENTROPY_ALWAYS_INLINE
#undef HYPERCINE_ENTROPY_NOINLINE
