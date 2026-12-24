// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "entropy_legacy.h"
#include "../src/core/entropy_fast.h"
#include "../src/core/quality_profile_bridge.h"
#include "reference_frame_generator.h"
#include "hypercine/filmscan3.h"
#include <iostream>
#include <string>
#include <limits>
#include <random>
using namespace hypercine::standalone;
namespace {
void Require(bool ok,const char* message) {if(!ok)throw std::runtime_error(message);}
template<class F> void Reject(F f) {
    bool caught=false;try{f();}catch(const std::exception&){caught=true;}
    Require(caught,"invalid input/capacity accepted");
}
void RequireBytes(const std::vector<uint8_t>& actual,const std::vector<uint8_t>& expected,const char* label) {
    if(actual!=expected) {
        std::size_t i=0;while(i<std::min(actual.size(),expected.size())&&actual[i]==expected[i])++i;
        throw std::runtime_error(std::string(label)+" at "+std::to_string(i));
    }
}
void Compare(const Plane& p) {
    const auto capacity=4*(static_cast<std::size_t>(p.width)*p.height+1);
    const auto expected=legacy::PackHighpass(p,capacity);
    // Capacity == proven bound selects the unchecked emitter; exact capacity
    // and the mid-range capacity select the checked emitter whenever there is
    // unused tail, so both paths must agree byte-for-byte with the oracle.
    const auto actual=PackHighpass(p,capacity);
    RequireBytes(actual,expected,"entropy byte mismatch");
    Require(actual.size()%4==0,"unaligned payload");
    Require(actual.size()<=capacity,"payload exceeds the proven bound");
    const auto exact=PackHighpass(p,actual.size());
    RequireBytes(exact,expected,"exact capacity mismatch");
    if(actual.size()<capacity) {
        Require(PackHighpass(p,actual.size()+(capacity-actual.size())/2)==expected,
                "checked capacity mismatch");
    }
    Reject([&]{PackHighpass(p,actual.size()-1);});
    Reject([&]{PackHighpass(p,0);});
}
void CompareAllQualities() {
    // Every regular session profile has its own quant tables; the entropy
    // emitter must stay bit-exact with the frozen oracle for all six table
    // sets on real 1080p band coefficients.
    AlignedVector<uint8_t> input(1920*1080*4);
    reference_fixture::GeneratePhase3AFrame(1920,1080,7,
        reference_fixture::Phase3APattern::DeterministicNoise,input.data(),7680,0x1337beef);
    auto colors=ConvertFilmScan3Bgra(input.data(),input.size(),1920,1080,7680);
    std::vector<WaveletLevel> levels[3];
    for(int c=0;c<3;++c) {
        levels[c].reserve(3);
        levels[c].push_back(ForwardLevel(colors[c],0));
        levels[c].push_back(ForwardLevel(levels[c][0].bands[0],2));
        levels[c].push_back(ForwardLevel(levels[c][1].bands[0],0));
    }
    const hypercine::EncodingQuality qualities[] = {
        hypercine::EncodingQuality::Low, hypercine::EncodingQuality::Medium,
        hypercine::EncodingQuality::High, hypercine::EncodingQuality::FilmScan1,
        hypercine::EncodingQuality::FilmScan2, hypercine::EncodingQuality::FilmScan3};
    for(const auto quality : qualities) {
        ProfileTableRequest request;
        request.quality=quality;
        request.fs_rate_limiter=4;
        request.width=1920;
        request.height=1080;
        const auto tables=ComputeProfileTables(request);
        for(int c=0;c<3;++c) for(int lv=0;lv<3;++lv) for(int b=1;b<4;++b) {
            Plane band=levels[c][static_cast<std::size_t>(lv)].bands[b];
            const unsigned q=tables.tables.quant[c*12+lv*4+b];
            Require(q>0,"zero quant divisor");
            for(auto& v:band.pixels) v=QuantizeFilmScan3(v,q);
            Compare(band);
        }
    }
}
}
int main(){try{
    // Exercise primitive boundaries separately from the codec's <=26-bit codes.
    for(unsigned prefix=0;prefix<33;++prefix) {
        legacy::Bits old(128);detail::EntropyBits fast(128,128);
        for(unsigned i=0;i<prefix;++i){old.Put(i%2,1);fast.Put(i%2,1);}
        old.Put(0,1);fast.Put(0,1);
        old.Put(0x7fffffff,31);fast.Put(0x7fffffff,31);
        // Legacy accepts <=31 bits: express an unsigned 32-bit word as 31+1.
        old.Put(0x55667788u>>1,31);old.Put(0,1);fast.Put(0x55667788u,32);
        old.Put(0x7fffffff,31);old.Put(1,1);fast.Put(0xffffffffu,32);
        old.Finish();fast.Finish();fast.Finish();
        Require(old.bytes==fast.bytes,"primitive boundary mismatch");
    }
    detail::EntropyBits invalid(4,4);
    Reject([&]{invalid.Put(0,0);});Reject([&]{invalid.Put(0,33);});
    Reject([&]{invalid.Put(2,1);});
    invalid.Put(0xffffffffu,32);Reject([&]{invalid.Put(0,1);});
    detail::EntropyBits short_word(3,3);short_word.Put(0,24);
    Reject([&]{short_word.Finish();});
    Require(short_word.bytes.empty(),"capacity failure emitted a partial word");
    std::mt19937 rng(0x1337BEEF);
    for(int height:{1,2,3,4,7,8,9,15,16,17,31,32,33,63,64,65,127,128,129}) {
        Plane p(16,height);
        p.stride+=8;p.pixels.resize(static_cast<std::size_t>(p.stride)*p.height);
        for(int pattern=0;pattern<6;++pattern) {
            std::fill(p.pixels.begin(),p.pixels.end(),int16_t{12345}); // ignored pitch padding
            for(int y=0;y<p.height;++y)for(int x=0;x<p.width;++x) {
                const auto i=y*p.width+x;
                int v=0;
                if(pattern==1)v=(i%2)?-32768:32767;
                if(pattern==2)v=(i%2)?-1:1;
                if(pattern==3)v=static_cast<int>(rng()%65536)-32768;
                if(pattern==4)v=(i%3)?0:static_cast<int>(rng()%2049)-1024;
                if(pattern==5)v=(i==0||i==p.width*p.height-1)?1023:0;
                p.pixels[y*p.stride+x]=static_cast<int16_t>(v);
            }
            Compare(p);
        }
    }
    // Every signed input, including both sides of cubic ties and saturation.
    Plane full(256,256);
    for(unsigned i=0;i<65536;++i)full.pixels[i]=static_cast<int16_t>(static_cast<int>(i)-32768);
    Compare(full);
    for(int run:{0,1,11,12,13,19,20,21,31,32,33,59,60,61,99,100,101,179,180,181,319,320,321,639,640,641,1023,1024,1025}) {
        Plane p(8,(run+9)/8);p.pixels[run]=1;Compare(p);
    }
    // Actual 1080p FilmScan3 quantized bands, independent of packet equality.
    AlignedVector<uint8_t> input(1920*1080*4);
    for(int pattern:{1,3,7}) {
        reference_fixture::GeneratePhase3AFrame(1920,1080,7,
            static_cast<reference_fixture::Phase3APattern>(pattern),input.data(),7680,0x1337beef);
        auto colors=ConvertFilmScan3Bgra(input.data(),input.size(),1920,1080,7680);
        const auto tables=ComputeFilmScan3Tables(0);
        for(int c=0;c<3;++c) {
            auto l1=ForwardLevel(colors[c],0);
            auto l2=ForwardLevel(l1.bands[0],2);
            auto l3=ForwardLevel(l2.bands[0],0);
            WaveletLevel* levels[]={&l1,&l2,&l3};
            for(int lv=2;lv>=0;--lv)for(int b=1;b<4;++b) {
                auto& band=levels[lv]->bands[b];
                for(auto& v:band.pixels)v=QuantizeFilmScan3(v,tables.quant[c*12+lv*4+b]);
                Compare(band);
            }
        }
    }
    // Reuse and independent calls: no cached bit-buffer state escapes a band.
    Plane repeated(8,8);
    for(int i=0;i<1001;++i){repeated.pixels[i%64]=static_cast<int16_t>(rng()%65536-32768);Compare(repeated);}
    CompareAllQualities();
    for(int invalid=0;invalid<7;++invalid){
        Plane p(16,16);
        if(invalid==0)p.width=0;
        if(invalid==1)p.width=15;
        if(invalid==2)p.height=0;
        if(invalid==3)p.stride=8;
        if(invalid==4)p.stride=17;
        if(invalid==5)p.pixels.resize(1);
        if(invalid==6)p.height=kMaxDimension+1;
        Reject([&]{PackHighpass(p,100);});
    }
    std::cout<<"PASS: independent frozen legacy, full int16 corpus, RLE boundaries, padding, checked/unchecked capacity, six qualities and 1001 repeated bands\n";
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}
