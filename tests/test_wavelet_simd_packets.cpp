// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "wavelet_simd_frontend.h"
#include "cpu/cg709.h"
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
    for (int w : {6, 16, 34, 66, 128}) {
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
}

static CpuIsa X86IsaOf(WaveletIsa isa) {
    return isa == WaveletIsa::Avx2 ? CpuIsa::Avx2 : CpuIsa::Avx512;
}

static unsigned ExpectedQuantizeCalls(const FilmScan3Tables& tables) {
    unsigned calls = 0;
    for (unsigned j = 0; j < 36; ++j) if (j % 4 && tables.quant[j] > 1) ++calls;
    return calls;
}

void CheckProfiles(WaveletIsa isa) {
    CheckLevels(isa);
    using hypercine::EncodingQuality;
    const CpuIsa x86 = X86IsaOf(isa);
    const bool cg_built = detail::Cg709Built();
    const bool q_built = detail::QuantizeSimdBuilt();
    constexpr int w = 256, h = 128;
    const FilmScan3Geometry geometry{w, h};
    const std::size_t stride = w * 4 + 64;
    const std::size_t bytes = stride * (h - 1) + w * 4;
    AlignedVector<uint8_t> padded(bytes + 16, 0x5a);
    uint8_t* pixels = padded.data() + 16;
    reference_fixture::GeneratePhase3AFrame(w, h, 0,
        reference_fixture::Phase3APattern::DeterministicNoise, pixels, stride, 0x1337beef);
    const auto padded_saved = padded;
    const auto planes = ConvertFilmScan3Bgra(pixels, bytes, w, h, stride);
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
            const auto prior_cg = detail::Cg709Calls(x86);
            const auto prior_q = detail::QuantizeCalls(x86);
            auto other = std::async(std::launch::async, [&] {
                // Record deltas (not absolute totals) because std::async may reuse a pooled thread.
                const auto w0 = detail::WaveletAvxDispatchCount(isa);
                const auto cg0 = detail::Cg709Calls(x86);
                const auto q0 = detail::QuantizeCalls(x86);
                auto result = scalar.Encode(planes);
                Require(detail::WaveletAvxDispatchCount(isa) == w0 &&
                        detail::Cg709Calls(x86) == cg0 &&
                        detail::QuantizeCalls(x86) == q0, "scalar thread used AVX");
                return result;
            });
            const auto expected = other.get();
            const auto actual = vector.Encode(planes);
            CheckFrame(expected, actual, i != 1);
            Require(SameState(scalar.state(), vector.state()) && vector.wavelet_isa() == isa,
                    "session state or pinned ISA changed");
            Require(detail::WaveletAvxDispatchCount(isa) - prior == 27, "expected 3 channels x 3 levels x 3 filters");
            Require(detail::Cg709Calls(x86) == prior_cg, "native planes entered CG709");
            const unsigned q_calls = q_built ? ExpectedQuantizeCalls(expected.tables) : 0u;
            Require(detail::QuantizeCalls(x86) - prior_q == q_calls, "native planes quantize dispatch mismatch");
        }
        // Padded-stride BGRA8 across all 6 profiles on explicit AVX sessions.
        FilmScan3Encoder bgra_scalar(geometry, WaveletIsa::Scalar), bgra_vector(geometry, isa);
        bgra_scalar.SetSessionQuality(quality);
        bgra_vector.SetSessionQuality(quality);
        for (int i = 0; i < 3; ++i) {
            if (i == 1) {
                const auto before = bgra_vector.state();
                const auto prior_cg = detail::Cg709Calls(x86);
                const auto prior_q = detail::QuantizeCalls(x86);
                bool refused = false;
                try { bgra_vector.Encode(pixels, bytes - 1, stride); }
                catch (const std::invalid_argument&) { refused = true; }
                Require(refused && SameState(before, bgra_vector.state()) &&
                        detail::Cg709Calls(x86) == prior_cg &&
                        detail::QuantizeCalls(x86) == prior_q, "malformed BGRA entered AVX or changed state");
            }
            if (i == 2) { bgra_scalar.Reset(); bgra_vector.Reset(); }
            bgra_vector.SetCoefficientHashing(i != 1);
            const auto prior = detail::WaveletAvxDispatchCount(isa);
            const auto prior_cg = detail::Cg709Calls(x86);
            const auto prior_q = detail::QuantizeCalls(x86);
            const auto expected = bgra_scalar.Encode(pixels, bytes, stride);
            Require(detail::Cg709Calls(x86) == prior_cg &&
                    detail::QuantizeCalls(x86) == prior_q &&
                    detail::WaveletAvxDispatchCount(isa) == prior, "scalar BGRA session used AVX");
            const auto actual = bgra_vector.Encode(pixels, bytes, stride);
            CheckFrame(expected, actual, i != 1);
            Require(SameState(bgra_scalar.state(), bgra_vector.state()), "BGRA session state mismatch");
            Require(detail::WaveletAvxDispatchCount(isa) - prior == 27, "BGRA wavelet dispatch mismatch");
            Require(detail::Cg709Calls(x86) - prior_cg == (cg_built ? 1u : 0u), "BGRA CG709 dispatch mismatch");
            const unsigned q_calls = q_built ? ExpectedQuantizeCalls(expected.tables) : 0u;
            Require(detail::QuantizeCalls(x86) - prior_q == q_calls, "BGRA quantize dispatch mismatch");
            Require(padded == padded_saved, "BGRA input or padding modified");
        }
    }
}

void CheckUhdPaddedBgra(WaveletIsa isa) {
    const CpuIsa x86 = X86IsaOf(isa);
    const bool cg_built = detail::Cg709Built();
    const bool q_built = detail::QuantizeSimdBuilt();
    constexpr int w = 3840, h = 2160;
    const FilmScan3Geometry geometry{w, h};
    const std::size_t stride = std::size_t(w) * 4 + 64;
    const std::size_t bytes = stride * (h - 1) + std::size_t(w) * 4;
    AlignedVector<uint8_t> padded(bytes + 16, 0x5a);
    uint8_t* pixels = padded.data() + 16;
    reference_fixture::GeneratePhase3AFrame(w, h, 7,
        reference_fixture::Phase3APattern::DeterministicNoise, pixels, stride, 0x1337beef);
    const auto padded_saved = padded;
    FilmScan3Encoder scalar(geometry, WaveletIsa::Scalar), vector(geometry, isa);
    const auto prior_w = detail::WaveletAvxDispatchCount(isa);
    const auto prior_cg = detail::Cg709Calls(x86);
    const auto prior_q = detail::QuantizeCalls(x86);
    const auto expected = scalar.Encode(pixels, bytes, stride);
    Require(detail::WaveletAvxDispatchCount(isa) == prior_w &&
            detail::Cg709Calls(x86) == prior_cg &&
            detail::QuantizeCalls(x86) == prior_q, "scalar UHD session used AVX");
    const auto actual = vector.Encode(pixels, bytes, stride);
    CheckFrame(expected, actual, true);
    Require(SameState(scalar.state(), vector.state()), "UHD session state mismatch");
    Require(detail::WaveletAvxDispatchCount(isa) - prior_w == 27, "UHD wavelet dispatch mismatch");
    Require(detail::Cg709Calls(x86) - prior_cg == (cg_built ? 1u : 0u), "UHD CG709 dispatch mismatch");
    // On 4K noise every band (even L3 chroma 240x270 = 64,800 >= 32,768) runs on
    // DensePack worker threads; thread_local QuantizeCalls is verified on 256x128 and 1080p.
    if (!q_built) Require(detail::QuantizeCalls(x86) == prior_q, "unbuilt quantize entered AVX");
    Require(padded == padded_saved, "UHD BGRA input or padding modified");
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
        const auto prior_cg2 = detail::Cg709Calls(CpuIsa::Avx2);
        const auto prior_cg512 = detail::Cg709Calls(CpuIsa::Avx512);
        const auto prior_q2 = detail::QuantizeCalls(CpuIsa::Avx2);
        const auto prior_q512 = detail::QuantizeCalls(CpuIsa::Avx512);
        const auto reference=scalar.Encode(bgra.data(),bgra.size(),1920*4);
        Require(prior2 == detail::WaveletAvxDispatchCount(WaveletIsa::Avx2) &&
                prior512 == detail::WaveletAvxDispatchCount(WaveletIsa::Avx512) &&
                prior_cg2 == detail::Cg709Calls(CpuIsa::Avx2) &&
                prior_cg512 == detail::Cg709Calls(CpuIsa::Avx512) &&
                prior_q2 == detail::QuantizeCalls(CpuIsa::Avx2) &&
                prior_q512 == detail::QuantizeCalls(CpuIsa::Avx512), "Auto selected AVX");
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
        const bool cg_built = detail::Cg709Built();
        const bool q_built = detail::QuantizeSimdBuilt();
        Require(detail::WaveletAvxDispatchCount(WaveletIsa::Avx2) - prior2 == (session2 ? 27u : 0u) &&
                detail::WaveletAvxDispatchCount(WaveletIsa::Avx512) - prior512 == (session512 ? 27u : 0u) &&
                detail::Cg709Calls(CpuIsa::Avx2) - prior_cg2 == (session2 && cg_built ? 1u : 0u) &&
                detail::Cg709Calls(CpuIsa::Avx512) - prior_cg512 == (session512 && cg_built ? 1u : 0u),
                "BGRA session dispatch mismatch");
        if (session2 && q_built) Require(detail::QuantizeCalls(CpuIsa::Avx2) > prior_q2, "1080p session missed AVX2 quantize");
        if (session512 && q_built) Require(detail::QuantizeCalls(CpuIsa::Avx512) > prior_q512, "1080p session missed AVX-512 quantize");
    }
    if (session2) { CheckProfiles(WaveletIsa::Avx2); CheckUhdPaddedBgra(WaveletIsa::Avx2); }
    if (session512) { CheckProfiles(WaveletIsa::Avx512); CheckUhdPaddedBgra(WaveletIsa::Avx512); }
    std::cout << "Explicit six-profile sessions executed: AVX2=" << session2 << " AVX512=" << session512
              << " CG709_BUILT=" << detail::Cg709Built() << " QUANTIZE_BUILT=" << detail::QuantizeSimdBuilt() << '\n';
    std::cout<<"PASS: 16 ordered full FS3 frames; frozen first packet; AVX2="<<has2<<" AVX512="<<has512<<'\n';
    return 0;
} catch(const std::exception& e) { std::cerr<<e.what()<<'\n';return 1; } }
