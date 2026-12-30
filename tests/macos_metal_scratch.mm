// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Manual Apple Silicon test. The additional blits live only in a test build.
// No extra GPU work goes into a normal library or test executable.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <CommonCrypto/CommonDigest.h>
#include "filmscan3_msl.h"
#include "hypercine/wavelet.h"
#include "metal_audit.h"
#include "reference_frame_generator.h"
#include <algorithm>
#include <array>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string>

namespace scratch {
namespace hc = hypercine::standalone;
namespace api = hc::detail;
void Check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

struct Step {
    id<MTLBuffer> source = nil, low = nil, high = nil;
    int width = 0, height = 0;
};

struct Capture {
    hc::FilmScan3Geometry geometry;
    id<MTLCommandBuffer> command = nil;
    std::array<Step, 9> steps{};
    int count = 0;
    explicit Capture(hc::FilmScan3Geometry g) : geometry(g) {}
};

thread_local Capture* current = nullptr;
struct Scope {
    explicit Scope(Capture& c) {
        Check(!current, "nested capture");
        current = &c;
    }
    Scope(const Scope&) = delete;
    Scope& operator=(const Scope&) = delete;
    ~Scope() { current = nullptr; }
};

constexpr NSUInteger edge = 16;
id<MTLBuffer> Guarded(id<MTLDevice> device, NSUInteger bytes) {
    Check(bytes && bytes <= 3840 * 2160 * 2 && bytes % edge == 0, "capture extent");
    id<MTLBuffer> b = [device newBufferWithLength:bytes+2*edge options:MTLResourceStorageModeShared];
    Check(b && b.contents && b.length == bytes+2*edge, "capture allocation");
    std::memset(b.contents, 0xa5, b.length);
    return b;
}

void Record(id<MTLCommandBuffer> command, int c, int level, int w, int h, int stride,
            id<MTLBuffer> source, int outStride, id<MTLBuffer> low, id<MTLBuffer> high) {
    Check(current && c >= 0 && c < 3 && level >= 0 && level < 3, "unexpected callback");
    auto& a = *current;
    Check(a.count == 3*c + level && command && (!a.command || a.command == command) &&
          command.status == MTLCommandBufferStatusNotEnqueued, "command order");
    Check(w == ((a.geometry.width / (c ? 2 : 1)) >> level) && h == (a.geometry.height >> level) &&
          stride == w && outStride == w/2 && w % 16 == 0, "scratch geometry");
    const NSUInteger bytes = NSUInteger(outStride) * h * 2;
    Check(source && low && high && low != high && source != low && source != high &&
          source.length == 2*bytes && low.length >= bytes && high.length >= bytes, "scratch range");
    a.command = command;
    auto& s = a.steps[a.count++];
    s.width = w;
    s.height = h;
    s.source = source;
    s.low = Guarded(command.device,bytes);
    s.high = Guarded(command.device,bytes);
    id<MTLBlitCommandEncoder> blit = [command blitCommandEncoder];
    Check(blit, "blit allocation");
    [blit copyFromBuffer:low sourceOffset:0 toBuffer:s.low destinationOffset:edge size:bytes];
    [blit copyFromBuffer:high sourceOffset:0 toBuffer:s.high destinationOffset:edge size:bytes];
    [blit endEncoding];
}
} // namespace scratch

#if defined(OBSERVE_PYRAMID)
#include "observed_metal.inc"
#endif

namespace scratch {
std::string Digest(const void* ptr, std::size_t n) {
    unsigned char hash[CC_SHA256_DIGEST_LENGTH];
    Check(ptr && n && n <= UINT32_MAX && CC_SHA256(ptr, static_cast<CC_LONG>(n), hash), "SHA-256");
    std::ostringstream s;
    s << std::hex << std::setfill('0');
    for (auto v : hash) s << std::setw(2) << unsigned(v);
    Check(s.good(), "digest formatting");
    return s.str();
}

const int16_t* Data(id<MTLBuffer> b, std::size_t n) {
    Check(b && b.length == n * 2 + 2*edge && b.contents, "readback length");
    const auto* p = static_cast<const uint8_t*>(b.contents);
    for (NSUInteger i = 0; i < edge; ++i)
        Check(p[i] == 0xa5 && p[b.length-1-i] == 0xa5, "guard changed");
    return reinterpret_cast<const int16_t*>(p + edge);
}
int16_t Quarter(int v) { return static_cast<int16_t>(v / 4 + int(v % 4 > 0)); }
void Compare(id<MTLBuffer> b, const hc::Plane& ref, int c, int level, const char* name, std::ostream& out) {
    const auto* data = Data(b,ref.pixels.size());
    const auto it = std::mismatch(ref.pixels.begin(),ref.pixels.end(),data);
    if (it.first != ref.pixels.end()) {
        const auto i = it.first - ref.pixels.begin();
        std::cerr << "channel=" << c << " level=" << level+1 << " plane=" << name
                  << " x=" << i%ref.width << " y=" << i/ref.width << " byte=" << 2*i
                  << " expected=" << *it.first << " actual=" << *it.second << '\n';
        throw std::runtime_error("signed sample");
    }
    out << ',' << Digest(data,ref.pixels.size()*2);
}
// tap() is inlined in the production shader. Run that same source function
// in a separate pipeline over the retained level-1 LL and all int16 inputs.
// This observes the helper, not the registers of horizontal26.
class TapCheck {
    id<MTLComputePipelineState> kernel_;
    id<MTLCommandQueue> queue_;
public:
    explicit TapCheck(id<MTLDevice> device) {
        const std::string source = std::string(kFilmScan3Msl) + R"(
kernel void check_tap(device const short* p [[buffer(0)]], device short* dst [[buffer(1)]],
                      uint i [[thread_position_in_grid]]) {
    dst[i] = short(tap(p, i, 2));
}
)";
        MTLCompileOptions* options = [MTLCompileOptions new];
        if (@available(macOS 15.0, *)) options.mathMode = MTLMathModeSafe;
        id<MTLLibrary> lib = [device newLibraryWithSource:[NSString stringWithUTF8String:source.c_str()]
                                                    options:options error:nullptr];
        id<MTLFunction> fn = [lib newFunctionWithName:@"check_tap"];
        Check(fn, "tap compilation");
        kernel_ = [device newComputePipelineStateWithFunction:fn error:nullptr];
        queue_ = [device newCommandQueue];
        Check(kernel_ && queue_, "tap pipeline");
    }

    id<MTLBuffer> Run(id<MTLBuffer> input) const {
        Check(input.device == queue_.device && input.length % 2 == 0, "tap input");
        id<MTLBuffer> output = Guarded(queue_.device,input.length);
        id<MTLCommandBuffer> command = [queue_ commandBuffer];
        id<MTLComputeCommandEncoder> encoder = [command computeCommandEncoder];
        Check(encoder, "tap submission");
        [encoder setComputePipelineState:kernel_];
        [encoder setBuffer:input offset:0 atIndex:0];
        [encoder setBuffer:output offset:edge atIndex:1];
        [encoder dispatchThreads:MTLSizeMake(input.length/2,1,1)
           threadsPerThreadgroup:MTLSizeMake(kernel_.threadExecutionWidth,1,1)];
        [encoder endEncoding];
        [command commit];
        [command waitUntilCompleted];
        Check(command.status == MTLCommandBufferStatusCompleted, "tap completion");
        return output;
    }

    void AllValues() const {
        __attribute__((objc_precise_lifetime)) id<MTLBuffer> b =
            [queue_.device newBufferWithLength:65536*2 options:MTLResourceStorageModeShared];
        Check(b && b.contents, "tap domain");
        auto* p = static_cast<int16_t*>(b.contents);
        for (int i = 0; i < 65536; ++i) p[i] = static_cast<int16_t>(i-32768);
        __attribute__((objc_precise_lifetime)) id<MTLBuffer> result = Run(b);
        const auto* actual = Data(result,65536);
        for (int i = 0; i < 65536; ++i)
            Check(p[i] == i-32768 && actual[i] == Quarter(i-32768), "tap domain difference");
    }
};

void CompareAll(const Capture& cap, const TapCheck& taps, std::ostream& out) {
    Check(cap.count == 9 && cap.command.status == MTLCommandBufferStatusCompleted, "missing scratch capture");
    for (int i = 0; i < 9; ++i) {
        const auto& s = cap.steps[i];
        const int c = i/3, l = i%3;
        const auto* input = static_cast<const int16_t*>(s.source.contents);
        Check(input && reinterpret_cast<std::uintptr_t>(input)%16 == 0, "source alignment");
        hc::Plane scaled(s.width,s.height), low(s.width/2,s.height), high(s.width/2,s.height);
        if (l == 1) {
            std::transform(input,input+scaled.pixels.size(),scaled.samples(),Quarter);
            __attribute__((objc_precise_lifetime)) id<MTLBuffer> scaledGpu = taps.Run(s.source);
            Compare(scaledGpu,scaled,c,l,"taps",out);
        }
        Check(HyperCine_ForwardHorizontal26_CPU(l == 1 ? scaled.samples() : input, s.width,s.height,s.width,
              low.samples(),low.stride,high.samples(),high.stride) == HYPERCINE_STATUS_SUCCESS, "CPU filter");
        if (l == 1) {
            for (std::size_t k = 0; k < low.pixels.size(); ++k)
                low.pixels[k] = Quarter(int(input[2*k]) + input[2*k+1]);
        }
        Compare(s.low,low,c,l,"low",out);
        Compare(s.high,high,c,l,"high",out);
    }
}

bool Same(const hc::FilmScan3State& a, const hc::FilmScan3State& b) {
    return a.frame_index == b.frame_index && a.fs_rate_limiter == b.fs_rate_limiter &&
           a.previous_sample_bytes == b.previous_sample_bytes && a.fs_overbitrate == b.fs_overbitrate;
}

hc::Planes Padded(hc::Planes p) {
    for (int c = 0; c < 3; ++c) {
        auto& a = p[c];
        // UHD luma already fills the maximum permitted plane storage.
        if (a.width == 3840 && a.height == 2160) continue;
        const int stride = a.width + (c+1)*8;
        hc::AlignedVector<int16_t> rows(stride*a.height,-12345);
        for (int y = 0; y < a.height; ++y)
            std::copy_n(a.samples()+y*a.stride,a.width,rows.data()+y*stride);
        a.stride = stride;
        a.pixels = std::move(rows);
    }
    return p;
}

struct Run {
    std::ostringstream result;
    std::unique_ptr<TapCheck> taps;
    const bool observe, fault;
    Run(bool capture, bool negative) : observe(capture), fault(negative) {}

    void Sequence(hc::FilmScan3Geometry g, int n, const uint8_t* plan, bool native) {
        using namespace reference_fixture;
        const int w = g.width, h = g.height, pitch = 4*w;
        hc::FilmScan3Encoder cpu(g), metal;
        api::FrontendAccess::Use(cpu,api::CpuFrontend(g,hc::WaveletIsa::Scalar,api::Cg709Isa::Scalar));
        auto audit = std::make_shared<metal_test::Audit>(g,native);
        api::FrontendAccess::Use(metal,audit);
        Check(audit->gpu->Backend() == api::FrontendBackend::Metal, "real Metal required");
        hc::AlignedVector<uint32_t> words(w*h);
        auto* p = reinterpret_cast<uint8_t*>(words.data());
        for (int i = 0; i < n; ++i) @autoreleasepool {
            const int id = plan ? plan[33*i] : i;
            Check(id <= 10, "pattern");
            const auto pattern = static_cast<Phase3APattern>(id);
            GeneratePhase3AFrame(w,h,id,pattern,p,pitch,0x1337beef);
            StampFrameIdentityBlocks(p,w,h,pitch,i,pattern);
            const auto hash = Digest(p,pitch*h);
            if (plan && w == 1920) {
                unsigned char digest[CC_SHA256_DIGEST_LENGTH];
                Check(CC_SHA256(p,pitch*h,digest) && std::memcmp(digest,plan+33*i+1,32) == 0, "input");
            }
            const auto ref = cpu.Encode(p,pitch*h,pitch);
            const auto before = api::ReadMetalTiming(*audit->gpu);
            Capture cap(g);
            const auto got = [&] {
                Scope scope(cap);
                if (native) {
                    const auto planes = Padded(hc::ConvertFilmScan3Bgra(p,pitch*h,w,h,pitch));
                    const auto original = planes;
                    auto f = metal.Encode(planes);
                    for (int c = 0; c < 3; ++c)
                        Check(original[c].pixels == planes[c].pixels, "native write");
                    return f;
                }
                return metal.Encode(p,pitch*h,pitch);
            }();
            const auto after = api::ReadMetalTiming(*audit->gpu);
            Check(audit->frames == unsigned(i+1) && audit->levels == 9*audit->frames &&
                  after.command_buffers == before.command_buffers+1 && after.waits == before.waits+1 &&
                  after.wavelet_dispatches == before.wavelet_dispatches+27 &&
                  after.color_dispatches == before.color_dispatches+(native ? 0u : 1u) &&
                  after.readback_copies == before.readback_copies+39, "pyramid dispatch");
            Check(ref.state.frame_index == unsigned(i) && cpu.state().frame_index == unsigned(i+1) &&
                  Same(ref.state,got.state) && Same(cpu.state(),metal.state()) &&
                  ref.tables.quant == got.tables.quant && ref.tables.scale == got.tables.scale &&
                  hc::FilmScan3FullCoefficientHashesEqual(ref,got) && Digest(p,pitch*h) == hash,
                  "input, state or table");
            metal_test::EqualPacket(ref.sample,got.sample);
            result << w << ',' << h << ',' << n << ',' << int(native) << ',' << i << ',' << hash
                   << ',' << got.sample.size() << ',' << Digest(got.sample.data(),got.sample.size())
                   << ',' << got.state.fs_rate_limiter << ',' << got.state.previous_sample_bytes
                   << ',' << got.state.fs_overbitrate;
            if (observe) {
                Check(cap.count == 9, "missing scratch capture");
                if (!taps) {
                    taps = std::make_unique<TapCheck>(cap.command.device);
                    taps->AllValues();
                }
                // Alter one completed copy only. The encoder has already
                // produced its correct packet and matching vertical bands.
                if (fault && i == 1) {
                    const auto& s = cap.steps[7];
                    Check(s.width == 480 && s.height == 540, "fault location");
                    static_cast<int16_t*>(s.high.contents)[edge/2+731] = -32768;
                }
                try {
                    CompareAll(cap,*taps,result);
                } catch (...) {
                    std::cerr << "width=" << w << " frames=" << n << " native=" << int(native)
                              << " frame=" << i << '\n';
                    throw;
                }
                Check(!fault || i == 0, "missed fault");
            } else {
                Check(cap.count == 0 && !cap.command, "control captured scratch");
            }
            result << '\n';
        }
    }
};
} // namespace scratch

int main(int argc, char** argv) try {
    using namespace scratch;
    Check(argc == 2, "use plain, capture or fault");
    const std::string mode(argv[1]);
    Check(mode == "plain" || mode == "capture" || mode == "fault", "unknown mode");
    std::array<uint8_t,136*33> plan{};
    std::cin.read(reinterpret_cast<char*>(plan.data()),plan.size());
    Check(std::cin && std::cin.peek() == std::char_traits<char>::eof() && !std::cin.bad() &&
          Digest(plan.data(),plan.size()) == "0e23e2e84e3837acba91b8a90a91cf0dde244cbecfe8389668cd4d442e4c0777",
          "expected input plan");
    @autoreleasepool {
        Run run(mode != "plain",mode == "fault");
        for (bool native : {false,true}) {
            run.Sequence({1920,1080},16,plan.data(),native);
            run.Sequence({1920,1080},120,plan.data()+16*33,native);
            run.Sequence({3840,2160},16,plan.data(),native);
            run.Sequence({128,24},11,nullptr,native);
        }
        Check(run.result.good(), "result");
        std::cout << run.result.str() << std::flush;
        Check(std::cout.good(), "output");
    }
    return 0;
} catch (const std::exception& e) {
    std::cerr << "FAIL " << e.what() << '\n';
    return 1;
}
