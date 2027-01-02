// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "wavelet_simd_frontend.h"
#include "reference_frame_generator.h"
#include <fstream>
#include <future>
#include <iostream>
#include <iterator>
using namespace hypercine::standalone;
using hypercine::detail::CpuIsa;
namespace {
void Require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

bool SameState(const FilmScan3State& a, const FilmScan3State& b) {
    return a.frame_index == b.frame_index && a.fs_rate_limiter == b.fs_rate_limiter &&
           a.fs_overbitrate == b.fs_overbitrate && a.previous_sample_bytes == b.previous_sample_bytes;
}

void CheckFrame(const FilmScan3Frame& expected, const FilmScan3Frame& actual, bool hash) {
    Require(actual.sample == expected.sample && actual.tables.quant == expected.tables.quant &&
            actual.tables.scale == expected.tables.scale && SameState(actual.state, expected.state),
            "packet, tables or input state mismatch");
    Require(hash ? FilmScan3FullCoefficientHashesEqual(expected, actual)
                 : actual.coefficient_hash == FilmScan3CoefficientHash::DiagnosticOff,
            "coefficient diagnostic mismatch");
}

bool SessionAvailable(WaveletIsa isa, bool kernel) {
#ifdef HYPERCINE_ENABLE_AVX_SESSIONS
    if (kernel) return true;
#else
    (void)kernel;
#endif
    try {
        FilmScan3Encoder rejected(FilmScan3Geometry{}, isa);
        throw std::runtime_error("unavailable session ISA accepted");
    } catch (const std::invalid_argument&) {}
    try {
        ForwardLevel(Plane(32, 8), 0, isa);
        throw std::runtime_error("unavailable level ISA accepted");
    } catch (const std::invalid_argument&) {}
    return false;
}

void CheckLevels(WaveletIsa isa) {
    static constexpr int16_t kEdges[] = {
        -32768,-32767,-9,-8,-7,-6,-5,-4,-3,-2,-1,0,1,2,3,4,5,11,32766,32767
    };
    constexpr int16_t kCanary = 12345;
    for (int w : {6, 14, 16, 18, 30, 32, 34, 66, 128}) {
        Plane input(w, 14);
        uint32_t seed = 0x1337beef;
        for (auto& sample : input.pixels) {
            seed = seed * 1664525u + 1013904223u;
            sample = static_cast<int16_t>(int(seed >> 16) - 32768);
        }
        for (int prescale : {0, 2}) {
            const auto reference = ForwardLevel(input, prescale, WaveletIsa::Scalar);
            const auto before = detail::WaveletAvxDispatchCount(isa);
            const auto actual = ForwardLevel(input, prescale, isa);
            Require(detail::WaveletAvxDispatchCount(isa) - before == 3, "missing AVX level dispatch");
            for (int i = 0; i < 4; ++i)
                Require(reference.bands[i].pixels == actual.bands[i].pixels, "signed level mismatch");
        }
    }
    // Padded stride, poisoned padding, and exact +/- rounding boundaries for prescale=2.
    for (int w : {6, 14, 16, 18, 30, 32, 34, 66}) {
        for (int h : {6, 14}) {
            Plane input(w, h);
            input.stride = ((w + 7) & ~7) + 8;
            input.pixels.assign(static_cast<std::size_t>(input.stride) * h, kCanary);
            for (int y = 0; y < h; ++y) {
                for (int x = 0; x < w; ++x)
                    input.pixels[static_cast<std::size_t>(y) * input.stride + x] =
                        kEdges[(x * 7 + y * 13) % (sizeof(kEdges) / sizeof(kEdges[0]))];
            }
            const auto reference = ForwardLevel(input, 2, WaveletIsa::Scalar);
            for (int16_t poison : {kCanary, int16_t(-32768), int16_t(32767)}) {
                for (int y = 0; y < h; ++y)
                    for (int x = w; x < input.stride; ++x)
                        input.pixels[static_cast<std::size_t>(y) * input.stride + x] = poison;
                const auto before = detail::WaveletAvxDispatchCount(isa);
                const auto actual = ForwardLevel(input, 2, isa);
                Require(detail::WaveletAvxDispatchCount(isa) - before == 3,
                        "missing AVX prescale=2 dispatch");
                for (int b = 0; b < 4; ++b) {
                    const auto& ref = reference.bands[b];
                    const auto& act = actual.bands[b];
                    Require(ref.width == act.width && ref.height == act.height &&
                            ref.stride == act.stride && ref.pixels == act.pixels,
                            "prescale=2 edge/padding mismatch");
                }
            }
            // Verify forced-unsupported fails closed on prescale=2 as well.
            detail::SetWaveletVectorForcedUnsupported(true);
            bool refused = false;
            try { (void)ForwardLevel(input, 2, isa); }
            catch (const std::runtime_error&) { refused = true; }
            detail::SetWaveletVectorForcedUnsupported(false);
            Require(refused, "prescale=2 did not fail closed when forced unsupported");
        }
    }
}

void CheckProfiles(WaveletIsa isa) {
    CheckLevels(isa);
    using hypercine::EncodingQuality;
    constexpr int w = 256, h = 128;
    const FilmScan3Geometry geometry{w, h};
    AlignedVector<uint8_t> pixels(w * h * 4);
    reference_fixture::GeneratePhase3AFrame(w, h, 0,
        reference_fixture::Phase3APattern::DeterministicNoise, pixels.data(), w * 4, 0x1337beef);
    const auto planes = ConvertFilmScan3Bgra(pixels.data(), pixels.size(), w, h, w * 4);
    for (auto quality : {EncodingQuality::Low, EncodingQuality::Medium, EncodingQuality::High,
                         EncodingQuality::FilmScan1, EncodingQuality::FilmScan2, EncodingQuality::FilmScan3}) {
        FilmScan3Encoder scalar(geometry, WaveletIsa::Scalar), vector(geometry, isa);
        scalar.SetSessionQuality(quality);
        vector.SetSessionQuality(quality);
        for (int i = 0; i < 3; ++i) {
            if (i == 1) {
                const auto before = vector.state();
                detail::SetWaveletVectorForcedUnsupported(true);
                bool refused = false;
                try { vector.Encode(planes); } catch (const std::runtime_error&) { refused = true; }
                detail::SetWaveletVectorForcedUnsupported(false);
                Require(refused && SameState(before, vector.state()), "vector refusal advanced state");
            }
            if (i == 2) { scalar.Reset(); vector.Reset(); }
            vector.SetCoefficientHashing(i != 1);
            const auto prior = detail::WaveletAvxDispatchCount(isa);
            auto other = std::async(std::launch::async, [&] {
                auto result = scalar.Encode(planes);
                Require(detail::WaveletAvxDispatchCount(isa) == 0, "scalar thread used AVX");
                return result;
            });
            const auto actual = vector.Encode(planes);
            CheckFrame(other.get(), actual, i != 1);
            Require(SameState(scalar.state(), vector.state()) && vector.wavelet_isa() == isa,
                    "session state or pinned ISA changed");
            Require(detail::WaveletAvxDispatchCount(isa) - prior == 27, "expected 3 channels x 3 levels x 3 filters");
        }
    }
}
}
int main(int argc,char** argv) { try {
    if(argc!=2) return 2;
    FilmScan3Encoder scalar,avx2,avx512;
    const bool has2=hypercine::detail::WaveletSimdAvailable(CpuIsa::Avx2);
    const bool has512=hypercine::detail::WaveletSimdAvailable(CpuIsa::Avx512);
    if(has2) detail::FrontendAccess::Use(avx2,std::make_shared<hypercine_test::SimdFrontend>(CpuIsa::Avx2));
    if(has512) detail::FrontendAccess::Use(avx512,std::make_shared<hypercine_test::SimdFrontend>(CpuIsa::Avx512));
    const bool session2 = SessionAvailable(WaveletIsa::Avx2, has2);
    const bool session512 = SessionAvailable(WaveletIsa::Avx512, has512);
    FilmScan3Encoder real2, real512;
    if (session2) real2 = FilmScan3Encoder(FilmScan3Geometry{}, WaveletIsa::Avx2);
    if (session512) real512 = FilmScan3Encoder(FilmScan3Geometry{}, WaveletIsa::Avx512);
    AlignedVector<uint8_t> bgra(1920*1080*4);
    for (int frame=0;frame<16;++frame) {
        using namespace reference_fixture;
        const Phase3APattern patterns[]={Phase3APattern::FlatBlack,Phase3APattern::HorizontalGradient,Phase3APattern::DeterministicNoise};
        GeneratePhase3AFrame(1920,1080,frame,patterns[frame%3],bgra.data(),1920*4,0x1337beef);
        const auto prior2 = detail::WaveletAvxDispatchCount(WaveletIsa::Avx2);
        const auto prior512 = detail::WaveletAvxDispatchCount(WaveletIsa::Avx512);
        const auto reference=scalar.Encode(bgra.data(),bgra.size(),1920*4);
        Require(prior2 == detail::WaveletAvxDispatchCount(WaveletIsa::Avx2) &&
                prior512 == detail::WaveletAvxDispatchCount(WaveletIsa::Avx512), "Auto selected AVX");
        if(frame==0) {
            std::ifstream file(argv[1],std::ios::binary);
            if(!file) throw std::runtime_error("missing frozen FS3 packet");
            const std::vector<uint8_t> golden{std::istreambuf_iterator<char>(file),std::istreambuf_iterator<char>()};
            if(reference.sample!=golden) throw std::runtime_error("frozen flat packet changed");
        }
        for(auto* encoder:{has2?&avx2:nullptr,has512?&avx512:nullptr,
                           session2?&real2:nullptr,session512?&real512:nullptr}) if(encoder) {
            const auto result=encoder->Encode(bgra.data(),bgra.size(),1920*4);
            CheckFrame(reference, result, true);
            Require(SameState(encoder->state(), scalar.state()), "post-frame state mismatch");
        }
        Require(detail::WaveletAvxDispatchCount(WaveletIsa::Avx2) - prior2 == (session2 ? 27u : 0u) &&
                detail::WaveletAvxDispatchCount(WaveletIsa::Avx512) - prior512 == (session512 ? 27u : 0u),
                "BGRA session dispatch mismatch");
    }
    if (session2) CheckProfiles(WaveletIsa::Avx2);
    if (session512) CheckProfiles(WaveletIsa::Avx512);
    std::cout << "Explicit six-profile sessions executed: AVX2=" << session2 << " AVX512=" << session512 << '\n';
    std::cout<<"PASS: 16 ordered full FS3 frames; frozen first packet; AVX2="<<has2<<" AVX512="<<has512<<'\n';
    return 0;
} catch(const std::exception& e) { std::cerr<<e.what()<<'\n';return 1; } }
