// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "../src/cpu/quantize.h"
#include "../src/core/filmscan3_backend.h"
#include <algorithm>
#include <iostream>
#include <limits>
#include <stdexcept>
#ifdef _WIN32
#define NOMINMAX
#include <windows.h>
#else
#include <sys/mman.h>
#include <unistd.h>
#endif

using namespace hypercine::standalone;
using hypercine::detail::CpuIsa;
namespace {
void Check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}
template<class F> void Reject(F request) {
    try { request(); } catch (const std::invalid_argument&) { return; }
    throw std::runtime_error("invalid quantization request accepted");
}

void Blocks(CpuIsa isa) {
    const auto run=detail::SelectQuantizer(isa);
    AlignedVector<int16_t> values(65536+64,12345);
    const auto saved=values;
    run(nullptr,0,3);
    run(values.data(),0,3);
    Reject([&]{ run(values.data(),values.size(),0); });
    Reject([&]{ run(values.data(),values.size(),32769); });
    Reject([&]{ run(values.data(),values.size(),(std::numeric_limits<unsigned>::max)()); });
    Check(values==saved && detail::QuantizeCalls(isa)==0,"rejected block changed");
    // All signed inputs, including the unsigned magnitude of INT16_MIN.
    for (unsigned q : {1u,2u,3u,4u,5u,6u,7u,8u,9u,11u,12u,16u,23u,31u,32u,47u,64u,127u,
                       255u,257u,1024u,4095u,16383u,32767u,32768u}) {
        for (int v=-32768; v<=32767; ++v) values[32+v+32768]=static_cast<int16_t>(v);
        auto expected=values;
        for (int i=32; i<32+65536; ++i) expected[i]=QuantizeFilmScan3(values[i],q);
        const auto count=detail::QuantizeCalls(isa);
        run(values.data()+32,65536,q);
        Check(values==expected,"signed sweep mismatch");
        Check(detail::QuantizeCalls(isa)==count+(q!=1),"missing vector entry or q=1 did work");
    }
    // Sweep every divisor over signed boundaries and every remainder length.
    uint32_t seed=0x1337beefu;
    for (unsigned q=1; q<=32768; ++q) {
        const int n=1+int((q-1)%97);
        const auto offset=std::size_t(32+q%16);
        AlignedVector<int16_t> block(offset+n,12345);
        for (int i=0; i<n; ++i) {
            seed=1664525u*seed+1013904223u;
            block[offset+i]=i==0 ? -32768 : i==1 ? 32767 : i==2 ? -1 : i==3 ? 0 :
                static_cast<int16_t>(int(seed>>16)-32768);
        }
        auto expected=block;
        for (int i=0; i<n; ++i) expected[offset+i]=QuantizeFilmScan3(block[offset+i],q);
        run(block.data()+offset,n,q);
        Check(block==expected,"divisor or short block mismatch");
    }
}

bool SameState(const FilmScan3State& a,const FilmScan3State& b) {
    return a.frame_index==b.frame_index && a.fs_rate_limiter==b.fs_rate_limiter &&
           a.previous_sample_bytes==b.previous_sample_bytes && a.fs_overbitrate==b.fs_overbitrate;
}
struct NonCpu final : detail::Frontend {
    FilmScan3Geometry Geometry() const noexcept override { return {256,128}; }
    std::string DeviceName() const override { return "test-only"; }
    Planes Convert(const uint8_t*,std::size_t,int,int,std::size_t) override {
        throw std::logic_error("unexpected conversion");
    }
    WaveletLevel Forward(const Plane&,int) override { throw std::logic_error("unexpected transform"); }
};

struct GuardedSamples {
    void* allocation = nullptr;
    std::size_t total = 0;
    int16_t* data = nullptr;
    explicit GuardedSamples(std::size_t count) {
#ifdef _WIN32
        SYSTEM_INFO info; GetSystemInfo(&info); const std::size_t page = info.dwPageSize;
#else
        const auto page = static_cast<std::size_t>(sysconf(_SC_PAGESIZE));
#endif
        const std::size_t payload = ((count * sizeof(int16_t) + page - 1) / page) * page;
        total = payload + page;
#ifdef _WIN32
        allocation = VirtualAlloc(nullptr, total, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
        if (!allocation) throw std::runtime_error("VirtualAlloc failed");
        DWORD prev = 0;
        if (!VirtualProtect(static_cast<char*>(allocation) + payload, page, PAGE_NOACCESS, &prev)) {
            VirtualFree(allocation, 0, MEM_RELEASE);
            throw std::runtime_error("VirtualProtect failed");
        }
#else
        allocation = mmap(nullptr, total, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (allocation == MAP_FAILED) throw std::runtime_error("mmap failed");
        if (mprotect(static_cast<char*>(allocation) + payload, page, PROT_NONE)) {
            munmap(allocation, total);
            throw std::runtime_error("mprotect failed");
        }
#endif
        data = reinterpret_cast<int16_t*>(static_cast<char*>(allocation) + payload) - count;
    }
    GuardedSamples(const GuardedSamples&) = delete;
    GuardedSamples& operator=(const GuardedSamples&) = delete;
    ~GuardedSamples() {
#ifdef _WIN32
        VirtualFree(allocation, 0, MEM_RELEASE);
#else
        munmap(allocation, total);
#endif
    }
};
void PageBounds(CpuIsa isa) {
    const auto run = detail::SelectQuantizer(isa);
    uint32_t seed = 0x1337beefu;
    for (std::size_t count = 1; count <= 97; ++count) {
        GuardedSamples block(count);
        std::vector<int16_t> original(count);
        for (std::size_t i = 0; i < count; ++i) {
            seed = seed * 1664525u + 1013904223u;
            original[i] = i == 0 ? int16_t(-32768) : static_cast<int16_t>(int(seed >> 16) - 32768);
        }
        for (unsigned q : {2u, 3u, 5u, 32767u, 32768u}) {
            std::copy(original.begin(), original.end(), block.data);
            auto expected = original;
            for (auto& v : expected) v = QuantizeFilmScan3(v, q);
            const auto before = detail::QuantizeCalls(isa);
            run(block.data, count, q);
            Check(detail::QuantizeCalls(isa) == before + 1, "quantize guard-page missing kernel entry");
            Check(std::equal(expected.begin(), expected.end(), block.data), "quantize guard-page mismatch");
        }
    }
}
void Sessions(CpuIsa isa) {
    const FilmScan3Geometry g{256,128};
    AlignedVector<uint8_t> in(g.width*g.height*4);
    uint32_t seed=0x1337beefu;
    for (int profile=1; profile<=6; ++profile) {
        FilmScan3Encoder scalar(g,WaveletIsa::Scalar), vector;
        detail::FrontendAccess::Use(vector,detail::CpuFrontend(g,WaveletIsa::Scalar),isa);
        Reject([&]{ detail::FrontendAccess::Use(vector,std::make_shared<NonCpu>(),isa); });
        scalar.SetSessionQuality(static_cast<hypercine::EncodingQuality>(profile));
        vector.SetSessionQuality(scalar.session_quality());
        for (int i=0; i<3; ++i) {
            for (auto& v : in) { seed=1664525u*seed+1013904223u; v=uint8_t(seed>>24); }
            const auto prior=detail::QuantizeCalls(isa);
            if (i==1) {
                Reject([&]{ detail::FrontendAccess::Use(vector,detail::CpuFrontend(g),static_cast<CpuIsa>(99)); });
                Check(SameState(vector.state(),scalar.state()),"failed binding advanced session");
            }
            if (i==2) { scalar.Reset(); vector.Reset(); }
            vector.SetCoefficientHashing(i!=2);
            const auto planes=ConvertFilmScan3Bgra(in.data(),in.size(),g.width,g.height,g.width*4);
            const auto a=scalar.Encode(planes);
            Check(detail::QuantizeCalls(isa)==prior,"scalar session used AVX quantization");
            const auto b=i==1 ? vector.Encode(planes) : vector.Encode(in.data(),in.size(),g.width*4);
            Check(a.sample==b.sample && a.tables.quant==b.tables.quant && a.tables.scale==b.tables.scale &&
                  (i==2 ? b.coefficient_hash==FilmScan3CoefficientHash::DiagnosticOff
                        : FilmScan3FullCoefficientHashesEqual(a,b)) &&
                  SameState(a.state,b.state) &&
                  SameState(scalar.state(),vector.state()),"quantized packet or state mismatch");
            unsigned calls=0;
            for (unsigned j=0; j<36; ++j) if (j%4 && a.tables.quant[j]>1) ++calls;
            Check(calls && detail::QuantizeCalls(isa)==prior+calls,"wrong quantization dispatch count");
        }
    }
}
}
int main() try {
    Check(detail::SelectQuantizer(CpuIsa::Auto)==QuantizeFilmScan3Block &&
          detail::SelectQuantizer(CpuIsa::Scalar)==QuantizeFilmScan3Block,"default changed");
    const auto caps=hypercine::detail::DetectCpuIsa();
    const bool built=detail::QuantizeSimdBuilt();
    for (auto isa : {CpuIsa::Avx2,CpuIsa::Avx512,CpuIsa::Neon,static_cast<CpuIsa>(99)}) {
        if (!hypercine::detail::CpuIsaUsable(isa,caps,{built,built,false})) {
            Reject([&]{ detail::SelectQuantizer(isa); });
            FilmScan3Encoder encoder;
            Reject([&]{ detail::FrontendAccess::Use(encoder,detail::CpuFrontend(),isa); });
            Check(detail::QuantizeCalls(isa)==0,"unsupported ISA entered");
            std::cout << "Unavailable ISA=" << int(isa) << " refused\n";
            continue;
        }
        Blocks(isa);
        PageBounds(isa);
        Sessions(isa);
        std::cout << "PASS quantization ISA=" << int(isa) << " all signed inputs, all divisors, 18 packets\n";
    }
    return 0;
} catch (const std::exception& e) { std::cerr << e.what() << '\n'; return 1; }
