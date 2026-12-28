// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <vector>
namespace hypercine { namespace standalone { namespace detail {
class Writer {
    std::size_t capacity_;
public:
    explicit Writer(std::size_t capacity = 16384) : capacity_(capacity) {}
    std::vector<uint8_t> bytes;
    void Check(std::size_t extra) const {
        if(bytes.size()>capacity_ || extra>capacity_-bytes.size())throw std::length_error("CFHD capacity exceeded");
    }
    void U16(unsigned v) { Check(2); bytes.push_back(static_cast<uint8_t>(v>>8));bytes.push_back(static_cast<uint8_t>(v)); }
    void Tag(int key,unsigned v) {
        if(v>65535) throw std::length_error("CFHD tag value overflow");
        U16(static_cast<uint16_t>(key));U16(v);
    }
    void Patch(std::size_t at,uint32_t v) {
        if(at>bytes.size() || bytes.size()-at<4)throw std::out_of_range("CFHD patch");
        for(unsigned i=0;i<4;++i)bytes[at+i]=static_cast<uint8_t>(v>>(24-i*8));
    }
    void Append(const std::vector<uint8_t>& v) {
        Check(v.size());
        bytes.insert(bytes.end(),v.begin(),v.end());
    }
    // Grow once. reserve does not change a single output byte.
    void Reserve(std::size_t extra) {
        if(extra>capacity_ || bytes.size()>capacity_-extra) return;
        const auto need=bytes.size()+extra;
        if(bytes.capacity()<need) bytes.reserve(need);
    }
    // Prefix stays put. The adopted buffer must already be resident.
    void AdoptWarm(std::vector<uint8_t> warm) {
        const auto prefix=bytes.size();
        if(warm.capacity()<prefix) return;
        if(prefix) std::memcpy(warm.data(), bytes.data(), prefix);
        warm.resize(prefix);
        bytes.swap(warm);
    }
    void AppendRowU16(const int16_t* row,int width) {
        const auto bytes_n=static_cast<std::size_t>(width)*2u;
        Check(bytes_n);
        const auto at=bytes.size();
        bytes.resize(at+bytes_n);
        auto* dst=bytes.data()+at;
        for(int x=0;x<width;++x) {
            const auto v=static_cast<uint16_t>(row[x]);
            dst[2*x]=static_cast<uint8_t>(v>>8);
            dst[2*x+1]=static_cast<uint8_t>(v);
        }
    }
    std::size_t Begin(unsigned key) {auto n=bytes.size();Tag(key,0);return n;}
    void End(std::size_t at,unsigned key) {
        if(bytes.size()%4 || at>bytes.size() || bytes.size()-at<4)throw std::logic_error("unaligned CFHD chunk");
        const auto words=(bytes.size()-at-4)/4;
        if(words>0xffffff)throw std::length_error("CFHD chunk overflow");
        Patch(at,(static_cast<uint32_t>(-static_cast<int>(key|(words>>16)))<<16)|(words&65535));
    }
    void Record(const char* key,char type,const void* data,unsigned size) {
        if(size>0xffffff)throw std::length_error("CFHD metadata record overflow");
        Check(8+((static_cast<std::size_t>(size)+3)&~std::size_t{3}));
        const auto* p=static_cast<const uint8_t*>(data);
        for(int i=0;i<4;++i)bytes.push_back(static_cast<uint8_t>(key[i]));
        for(unsigned shift=0;shift<24;shift+=8)bytes.push_back(static_cast<uint8_t>(size>>shift));
        bytes.push_back(static_cast<uint8_t>(type));
        bytes.insert(bytes.end(),p,p+size);while(bytes.size()%4)bytes.push_back(0);
    }
};
}}}
