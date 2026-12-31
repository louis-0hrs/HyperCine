// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "hypercine/filmscan3.h"
#include "hypercine/quality_state.h"
#include "filmscan3_output_transaction.h"
#ifdef HYPERCINE_METAL_AUDIT
#include "../tests/metal_audit.h"
#endif
#ifdef HYPERCINE_CUDA_AUDIT
#include "../src/core/filmscan3_backend.h"
#include "../src/cuda/filmscan3_cuda_stats.h"
#include <cuda_runtime_api.h>
#endif
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <sstream>
#include <string>
#include <limits>
#include <memory>
namespace fs=std::filesystem;
using namespace hypercine::standalone;
using hypercine::EncodingQuality;
using hypercine::EncodingQualityName;
namespace {
// Strict WIDTHxHEIGHT. std::stoi stops at the first unparsable character, which
// would silently accept "3840x2160junk" or " 3840x 2160"; every character must be
// consumed. Range is checked here so an overflow cannot wrap into a valid value,
// and the geometry contract is validated before it is ever used.
int ParseDimension(const std::string& text,const char* what) {
    if(text.empty())throw std::invalid_argument(std::string("--geometry ")+what+" is missing");
    for(char c:text)if(c<'0'||c>'9')throw std::invalid_argument(std::string("--geometry ")+what+" must be decimal digits");
    if(text.size()>9)throw std::invalid_argument(std::string("--geometry ")+what+" is out of range");
    long long value=0;
    for(char c:text)value=value*10+(c-'0');
    if(value<=0||value>std::numeric_limits<int>::max())
        throw std::invalid_argument(std::string("--geometry ")+what+" is out of range");
    return static_cast<int>(value);
}
FilmScan3Geometry ParseGeometry(const std::string& value) {
    const auto at=value.find('x');
    if(at==std::string::npos||value.find('x',at+1)!=std::string::npos)
        throw std::invalid_argument("--geometry expects exactly WIDTHxHEIGHT");
    FilmScan3Geometry geometry;
    geometry.width=ParseDimension(value.substr(0,at),"width");
    geometry.height=ParseDimension(value.substr(at+1),"height");
    ValidateFilmScan3Geometry(geometry);
    return geometry;
}
}
int main(int argc,char** argv) {
    try {
        int begin=1;fs::path metadata_path;bool reference_yuv=false;bool coefficient_hashing=true;
        // Native planar input: Y, then Cb, then Cr as 16-bit little-endian
        // code words (FFmpeg yuv422p10le order). The encoder maps that to its
        // Y, Cr, Cb channel order; no RGB conversion happens.
        bool input_yuv422p10le=false;
        // The session profile is explicit rather than implied: a caller that
        // asks for another profile must get that profile or a refusal.
        EncodingQuality quality=EncodingQuality::FilmScan3;
        // Default stays 1080p so every existing caller keeps its exact contract.
        FilmScan3Geometry geometry{};
        while(begin<argc && std::string(argv[begin]).rfind("--",0)==0) {
            const std::string flag=argv[begin++];
            if(flag=="--reference-yuv")reference_yuv=true;
            else if(flag=="--input-yuv422p10le")input_yuv422p10le=true;
            else if(flag=="--geometry" && begin<argc) {
                geometry=ParseGeometry(argv[begin++]);
            }
            else if(flag=="--coefficient-hash" && begin<argc) {
                const std::string mode=argv[begin++];
                if(mode=="full") coefficient_hashing=true;
                else if(mode=="off") coefficient_hashing=false;
                else throw std::invalid_argument("--coefficient-hash expects full or off");
            }
            else if(flag=="--quality" && begin<argc) {
                const std::string name=argv[begin++];
                if(name=="low")quality=EncodingQuality::Low;
                else if(name=="medium")quality=EncodingQuality::Medium;
                else if(name=="high")quality=EncodingQuality::High;
                else if(name=="filmscan1")quality=EncodingQuality::FilmScan1;
                else if(name=="filmscan2")quality=EncodingQuality::FilmScan2;
                else if(name=="filmscan3")quality=EncodingQuality::FilmScan3;
                else throw std::invalid_argument("--quality expects one of low, medium, high, filmscan1, filmscan2, filmscan3");
            }
            else if(flag=="--metadata-binary" && begin<argc) {
                metadata_path=argv[begin++];
                if(metadata_path.empty())throw std::invalid_argument("explicit metadata path must not be empty");
            } else throw std::invalid_argument("unknown or incomplete FilmScan3 option");
        }
        if(input_yuv422p10le && reference_yuv)
            throw std::invalid_argument("--reference-yuv is only defined for BGRA input; with --input-yuv422p10le the input already is the canonical reference");
        if(argc-begin<2)throw std::invalid_argument("usage: hypercine_encode_filmscan3 [--geometry WIDTHxHEIGHT] [--quality PROFILE] [--metadata-binary values.raw] [--coefficient-hash full|off] [--input-yuv422p10le] OUTPUT_DIR INPUT.bgra|INPUT.yuv422p10le [INPUT ...]");
#ifdef HYPERCINE_CUDA_AUDIT
        if (quality != EncodingQuality::FilmScan3 || input_yuv422p10le || reference_yuv ||
            geometry.width != 1920 || geometry.height != 1080 || !coefficient_hashing)
            throw std::invalid_argument("CUDA audit requires 1920x1080 BGRA FilmScan3 with full coefficient hashes");
#endif
        const fs::path directory=argv[begin++];
        FilmScan3Encoder encoder(geometry);
        encoder.SetCoefficientHashing(coefficient_hashing);
        encoder.SetSessionQuality(quality);
        const std::size_t frame_bytes=static_cast<std::size_t>(geometry.width)*geometry.height*4;
        const std::size_t stride=static_cast<std::size_t>(geometry.width)*4;
        // Refuse every invalid input before creating any output. Keep the open
        // handles so a replaced input name cannot switch the selected file.
        std::vector<hypercine_cli::Input> sources;
        std::vector<fs::path> retained_parents;
        sources.reserve(static_cast<std::size_t>(argc-begin));
        for(int i=begin;i<argc;++i) {
            sources.emplace_back(argv[i],frame_bytes);
            retained_parents.push_back(sources.back().parent());
        }
        std::unique_ptr<hypercine_cli::Input> metadata;
        if(!metadata_path.empty()) {
            constexpr std::uintmax_t metadata_bytes_per_frame=16+10+8+11;
            metadata=std::make_unique<hypercine_cli::Input>(metadata_path,
                metadata_bytes_per_frame*static_cast<std::uintmax_t>(argc-begin));
            retained_parents.push_back(metadata->parent());
        }
#ifdef HYPERCINE_METAL_AUDIT
        auto audit=std::make_shared<metal_test::Audit>(geometry,input_yuv422p10le);
        detail::FrontendAccess::Use(encoder,audit);
        std::cout<<"Required Metal device: "<<audit->DeviceName()<<'\n';
#endif
#ifdef HYPERCINE_CUDA_AUDIT
        int device = 0;
        cudaDeviceProp properties{};
        if (cudaGetDevice(&device) != cudaSuccess ||
            cudaGetDeviceProperties(&properties, device) != cudaSuccess)
            throw std::runtime_error("CUDA audit requires a visible CUDA device; no CPU fallback");
        auto frontend = detail::CudaSessionFrontend(geometry);
        detail::FrontendAccess::Use(encoder, frontend);
        std::cout << "Required CUDA device: " << properties.name << " sm_"
                  << properties.major << properties.minor << '\n';
#endif
        hypercine_cli::OutputTransaction output_run(directory,retained_parents);
        std::ostringstream trace;
        trace.exceptions(std::ios::badbit | std::ios::failbit);
        trace<<"{\"profile\":\""<<EncodingQualityName(quality)<<'"';
#ifdef HYPERCINE_CUDA_AUDIT
        trace<<",\"cuda_sm\":"<<(properties.major * 10 + properties.minor);
#endif
        trace<<",\"frames\":[";
        for(int i=begin;i<argc;++i) {
            AlignedVector<uint8_t> input(frame_bytes);
            sources[static_cast<std::size_t>(i-begin)].ReadExact(input.data(),input.size());
            sources[static_cast<std::size_t>(i-begin)].RequireEnd();
            FilmScan3Metadata values;
            if(metadata) {
                metadata->ReadExact(values.guid.data(),values.guid.size());
                metadata->ReadExact(values.date.data(),values.date.size());metadata->ReadExact(values.time.data(),values.time.size());metadata->ReadExact(values.timecode.data(),values.timecode.size());
            } else {
                const unsigned f=encoder.state().frame_index;
                const unsigned parts[]={f/(30*60*60)%24,f/(30*60)%60,f/30%60,f%30};
                for(unsigned p=0;p<4;++p){values.timecode[3*p]=static_cast<char>('0'+parts[p]/10);values.timecode[3*p+1]=static_cast<char>('0'+parts[p]%10);}
            }
            if(reference_yuv) {
                const auto planes=ConvertFilmScan3Bgra(input.data(),input.size(),geometry.width,geometry.height,stride);
                std::vector<uint8_t> bytes;bytes.reserve(frame_bytes);
                for(int c:{0,2,1}) {const auto& p=planes[c];for(int y=0;y<p.height;++y)for(int x=0;x<p.width;++x){
                    const auto value=static_cast<uint16_t>(p.pixels[y*p.stride+x]);bytes.push_back(static_cast<uint8_t>(value));bytes.push_back(static_cast<uint8_t>(value>>8));}}
                std::ostringstream filename;filename.exceptions(std::ios::badbit | std::ios::failbit);filename<<"frame_"<<std::setfill('0')<<std::setw(4)<<encoder.state().frame_index<<".reference.yuv";
                output_run.WriteNew(filename.str(),bytes.data(),bytes.size());
            }
#ifdef HYPERCINE_CUDA_AUDIT
            const auto before = detail::CudaSpatialDispatchCount(*frontend);
#endif
            FilmScan3Frame result;
            if(input_yuv422p10le) {
                Planes planes{Plane(geometry.width,geometry.height),
                              Plane(geometry.width/2,geometry.height),
                              Plane(geometry.width/2,geometry.height)};
                std::size_t at=0;
                auto fill_plane=[&](Plane& plane) {
                    for(int y=0;y<plane.height;++y)for(int x=0;x<plane.width;++x) {
                        if(at+2>input.size())throw std::invalid_argument("truncated planar input");
                        plane.pixels[static_cast<std::size_t>(y)*plane.stride+x]=
                            static_cast<int16_t>(static_cast<unsigned>(input[at]) |
                                                 (static_cast<unsigned>(input[at+1])<<8));
                        at+=2;
                    }
                };
                // File order Y, Cb, Cr; Planes order is Y, Cr, Cb.
                fill_plane(planes[0]);fill_plane(planes[2]);fill_plane(planes[1]);
                if(at!=input.size())throw std::invalid_argument("planar input size mismatch");
                result=encoder.Encode(planes,values);
            } else {
                result=encoder.Encode(input.data(),input.size(),stride,values);
            }
#ifdef HYPERCINE_CUDA_AUDIT
            constexpr unsigned expected_launches = 3 * 2; // three planes, two CUDA levels each
            const auto launches = detail::CudaSpatialDispatchCount(*frontend) - before;
            if (launches != expected_launches)
                throw std::runtime_error("CUDA audit did not execute six spatial launches for the frame");
            if (result.coefficient_hash != FilmScan3CoefficientHash::Full)
                throw std::runtime_error("CUDA audit did not produce full coefficient hashes");
#endif
            std::ostringstream name;name.exceptions(std::ios::badbit | std::ios::failbit);name<<"frame_"<<std::setfill('0')<<std::setw(4)<<result.state.frame_index<<".cfhd";
            output_run.WriteNew(name.str(),result.sample.data(),result.sample.size());
            if(i!=begin)trace<<',';
            trace<<"{\"frame_index\":"<<result.state.frame_index<<",\"fs_rate_limiter\":"<<result.state.fs_rate_limiter
                 <<",\"previous_sample_bytes\":"<<result.state.previous_sample_bytes
                 <<",\"fs_overbitrate\":"<<result.state.fs_overbitrate
                 <<",\"sample_bytes\":"<<result.sample.size();
#ifdef HYPERCINE_CUDA_AUDIT
            trace<<",\"cuda_spatial_launches\":"<<launches;
#endif
            trace<<",\"quant\":[";
            for(unsigned k=0;k<36;++k){if(k)trace<<',';trace<<result.tables.quant[k];}trace<<"],\"scale\":[";
            for(unsigned k=0;k<36;++k){if(k)trace<<',';trace<<result.tables.scale[k];}trace<<"],\"coefficient_hash\":\""<<FilmScan3CoefficientHashName(result.coefficient_hash)<<"\"";
            if(result.coefficient_hash!=FilmScan3CoefficientHash::Full) trace<<",\"coefficient_fnv64\":null}";
            else {trace<<",\"coefficient_fnv64\":[";
            for(unsigned k=0;k<30;++k){if(k)trace<<',';trace<<'"'<<std::hex<<std::setw(16)<<std::setfill('0')<<result.coefficient_fnv64[k]<<'"'<<std::dec;}trace<<"]}";}
        }
        if(metadata)metadata->RequireEnd();
        trace<<"]}\n";
        const auto trace_bytes=trace.str();
        output_run.WriteNew("trace.json",trace_bytes.data(),trace_bytes.size());
#ifdef HYPERCINE_METAL_AUDIT
        audit->Report();
#endif
        output_run.Publish();
        return 0;
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
