// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
// #257 S2: entropy-writer measurement for the FilmScan3 host path. The
// entropy time is the encoder's own HostTiming.entropy_ms, accumulated around
// every PackHighpass call; the total is the wall time of Encode. Production
// dispatch is unchanged: this benchmark only reads the existing seam.
#include "hypercine/filmscan3.h"
#include "hypercine/standalone.h"
#include "../src/core/filmscan3_backend.h"
#include "../tests/reference_frame_generator.h"
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <iostream>
#include <memory>
#include <string>
#include <vector>
using namespace hypercine::standalone;
namespace {
using Clock=std::chrono::steady_clock;

class TimingProbe final : public detail::Frontend {
    std::shared_ptr<detail::Frontend> inner_;
public:
    detail::HostTiming timing{};
    explicit TimingProbe(std::shared_ptr<detail::Frontend> inner):inner_(std::move(inner)){}
    FilmScan3Geometry Geometry() const noexcept override {return inner_->Geometry();}
    Planes Convert(const uint8_t* p,std::size_t n,int w,int h,std::size_t s) override {return inner_->Convert(p,n,w,h,s);}
    WaveletLevel Forward(const Plane& p,int prescale) override {return inner_->Forward(p,prescale);}
    std::string DeviceName() const override {return inner_->DeviceName();}
    detail::FrontendFrame Transform(const uint8_t* p,std::size_t n,int w,int h,std::size_t s,bool audit) override {
        return inner_->Transform(p,n,w,h,s,audit);
    }
    bool ProfileHost() const override {return true;}
    void RecordHostTiming(const detail::HostTiming& t) override {timing=t;}
};

struct Pattern { const char* name; reference_fixture::Phase3APattern value; };
const Pattern kPatterns[] = {
    {"flat",reference_fixture::Phase3APattern::FlatMidGray},
    {"gradient",reference_fixture::Phase3APattern::HorizontalGradient},
    {"noise",reference_fixture::Phase3APattern::DeterministicNoise},
    {"checker",reference_fixture::Phase3APattern::Checkerboard},
};

uint64_t Fnv64(const std::vector<uint8_t>& bytes) {
    uint64_t hash=1469598103934665603ull;
    for (uint8_t b : bytes) { hash^=b; hash*=1099511628211ull; }
    return hash;
}
std::string Fnv64Hex(const std::vector<uint8_t>& bytes) {
    static const char* digits="0123456789abcdef";
    std::string text; uint64_t hash=Fnv64(bytes);
    for (int i=15;i>=0;--i) text.push_back(digits[(hash>>(i*4))&15]);
    return text;
}
double Median(std::vector<double> values) {
    std::sort(values.begin(),values.end());
    return values[values.size()/2];
}
std::vector<Pattern> ParsePatterns(const std::string& list) {
    std::vector<Pattern> result;
    std::size_t start=0;
    while (start<=list.size()) {
        const auto comma=list.find(',',start);
        const auto name=list.substr(start,comma==std::string::npos?std::string::npos:comma-start);
        bool found=false;
        for (const auto& pattern : kPatterns) if (name==pattern.name) { result.push_back(pattern); found=true; }
        if (!found) throw std::invalid_argument("unknown pattern: "+name+" (expected flat,gradient,noise,checker)");
        if (comma==std::string::npos) break;
        start=comma+1;
    }
    if (result.empty()) throw std::invalid_argument("no patterns selected");
    return result;
}
std::vector<FilmScan3Geometry> ParseGeometries(const std::string& list) {
    std::vector<FilmScan3Geometry> result;
    std::size_t start=0;
    while (start<=list.size()) {
        const auto comma=list.find(',',start);
        const auto item=list.substr(start,comma==std::string::npos?std::string::npos:comma-start);
        const auto x=item.find('x');
        if (x==std::string::npos) throw std::invalid_argument("geometry must be WxH: "+item);
        FilmScan3Geometry geometry{std::stoi(item.substr(0,x)),std::stoi(item.substr(x+1))};
        ValidateFilmScan3Geometry(geometry);
        result.push_back(geometry);
        if (comma==std::string::npos) break;
        start=comma+1;
    }
    if (result.empty()) throw std::invalid_argument("no geometries selected");
    return result;
}
void PrintUsage() {
    std::cerr<<"usage: benchmark_entropy_pack [--geometry WxH[,WxH...]] "
             <<"[--patterns flat,gradient,noise,checker] [--repeat N] [--warmups N]\n";
}
}
int main(int argc,char** argv) { try {
    std::string geometries="3840x2160";
    std::string patterns="flat,gradient,noise,checker";
    int repeat=5,warmups=3;
    for (int i=1;i<argc;++i) {
        const std::string arg=argv[i];
        if (arg=="--geometry" && i+1<argc) geometries=argv[++i];
        else if (arg=="--patterns" && i+1<argc) patterns=argv[++i];
        else if (arg=="--repeat" && i+1<argc) repeat=std::stoi(argv[++i]);
        else if (arg=="--warmups" && i+1<argc) warmups=std::stoi(argv[++i]);
        else { PrintUsage(); return 2; }
    }
    if (repeat<1 || repeat>1000 || warmups<0 || warmups>1000) { PrintUsage(); return 2; }
    const auto selected_patterns=ParsePatterns(patterns);
    const auto selected_geometries=ParseGeometries(geometries);
    std::cout<<"{\"tool\":\"benchmark_entropy_pack\",\"clock\":\"steady_clock\",\"affinity\":\"unpinned\","
             <<"\"seed\":\"0x1337beef\",\"warmups\":"<<warmups<<",\"repeat\":"<<repeat
             <<",\"entropy_source\":\"HostTiming.entropy_ms around PackHighpass\"}\n";
    for (const auto& geometry : selected_geometries) {
        const int w=geometry.width,h=geometry.height;
        AlignedVector<uint8_t> frame(static_cast<std::size_t>(w)*h*4);
        for (const auto& pattern : selected_patterns) {
            reference_fixture::GeneratePhase3AFrame(w,h,0,pattern.value,frame.data(),w*4,0x1337beefu);
            auto encode_once=[&](detail::HostTiming* timing_out,std::vector<uint8_t>* bytes_out) {
                FilmScan3Geometry g{w,h};
                FilmScan3Encoder encoder(g);
                auto probe=std::make_shared<TimingProbe>(detail::CpuFrontend(g));
                detail::FrontendAccess::Use(encoder,probe);
                const auto start=Clock::now();
                auto result=encoder.Encode(frame.data(),frame.size(),static_cast<std::size_t>(w)*4);
                const auto wall=std::chrono::duration<double,std::milli>(Clock::now()-start).count();
                if (timing_out) *timing_out=probe->timing;
                if (bytes_out) *bytes_out=std::move(result.sample);
                return wall;
            };
            for (int i=0;i<warmups;++i) encode_once(nullptr,nullptr);
            std::vector<double> wall,entropy,quant,hash,framing;
            std::vector<uint8_t> first;
            bool packet_equal=true;
            for (int i=0;i<repeat;++i) {
                detail::HostTiming timing;
                std::vector<uint8_t> bytes;
                wall.push_back(encode_once(&timing,&bytes));
                entropy.push_back(timing.entropy_ms);
                quant.push_back(timing.quant_ms);
                hash.push_back(timing.coefficient_hash_ms);
                framing.push_back(timing.framing_ms);
                if (i==0) first=std::move(bytes);
                else if (bytes!=first) packet_equal=false;
            }
            if (first.empty() || !packet_equal) {
                std::cerr<<"FAIL: pattern "<<pattern.name<<" produced empty or non-deterministic packets\n";
                return 1;
            }
            const double wall_median=Median(wall);
            const double entropy_median=Median(entropy);
            const double quant_median=Median(quant);
            const double hash_median=Median(hash);
            const double framing_median=Median(framing);
            const double host_median=entropy_median+quant_median+hash_median+framing_median;
            std::cout<<"{\"stage\":\"entropy_pack_session\",\"pattern\":\""<<pattern.name<<"\",\"width\":"<<w
                     <<",\"height\":"<<h<<",\"warmups\":"<<warmups<<",\"repeat\":"<<repeat
                     <<",\"encode_wall_median_ms\":"<<wall_median
                     <<",\"encode_wall_min_ms\":"<<*std::min_element(wall.begin(),wall.end())
                     <<",\"encode_wall_max_ms\":"<<*std::max_element(wall.begin(),wall.end())
                     <<",\"entropy_median_ms\":"<<entropy_median
                     <<",\"entropy_min_ms\":"<<*std::min_element(entropy.begin(),entropy.end())
                     <<",\"entropy_max_ms\":"<<*std::max_element(entropy.begin(),entropy.end())
                     <<",\"quant_median_ms\":"<<quant_median
                     <<",\"coefficient_hash_median_ms\":"<<hash_median
                     <<",\"framing_median_ms\":"<<framing_median
                     <<",\"host_total_median_ms\":"<<host_median
                     <<",\"entropy_share_wall_percent\":"<<(100.0*entropy_median/wall_median)
                     <<",\"entropy_share_host_percent\":"<<(host_median>0?100.0*entropy_median/host_median:0.0)
                     <<",\"sample_bytes\":"<<first.size()
                     <<",\"sample_fnv64\":\"0x"<<Fnv64Hex(first)<<"\""
                     <<",\"packet_equal\":"<<(packet_equal?1:0)<<"}\n";
        }
    }
    return 0;
} catch(const std::exception& e) { std::cerr<<e.what()<<'\n'; return 1; } }
