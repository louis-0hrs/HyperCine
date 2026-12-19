// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
// #257 S2: frozen byte oracle for the entropy writer. The expected bytes
// below were fixed from the independent legacy writer (tests/entropy_legacy.h).
// Every pin is checked against both the legacy oracle and the production
// PackHighpass / EntropyBits, so a change to the run coding, cubic table,
// codeword emission, end marker or capacity boundary must fail here.
#include "entropy_legacy.h"
#include "../src/core/entropy_fast.h"
#include <cstdint>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>
using namespace hypercine::standalone;
namespace {
void Require(bool ok,const std::string& message){if(!ok)throw std::runtime_error(message);}
std::vector<uint8_t> FromHex(const char* hex) {
    const std::string text(hex);
    Require(text.size()%2==0,"odd hex pin");
    auto digit=[](char c)->unsigned{
        if(c>='0'&&c<='9')return static_cast<unsigned>(c-'0');
        Require(c>='a'&&c<='f',"invalid hex pin");
        return static_cast<unsigned>(c-'a'+10);};
    std::vector<uint8_t> bytes;bytes.reserve(text.size()/2);
    for(std::size_t i=0;i<text.size();i+=2)
        bytes.push_back(static_cast<uint8_t>((digit(text[i])<<4)|digit(text[i+1])));
    return bytes;
}
template<class Pack> void RejectCapacity(Pack pack,const Plane& p,std::size_t capacity,const char* label) {
    bool caught=false;
    try{pack(p,capacity);}
    catch(const std::length_error& e){caught=std::string(e.what())=="entropy capacity exceeded";}
    Require(caught,std::string(label)+": capacity refusal is not the exact 'entropy capacity exceeded'");
}
void CheckPinned(const char* name,const Plane& p,const char* hex) {
    const auto expected=FromHex(hex);
    const std::size_t full=4*(static_cast<std::size_t>(p.width)*p.height+1);
    Require(legacy::PackHighpass(p,expected.size())==expected,
        std::string(name)+": legacy oracle differs from the frozen pin");
    Require(legacy::PackHighpass(p,full)==expected,
        std::string(name)+": legacy oracle changed with the encoder capacity");
    const auto actual=PackHighpass(p,expected.size());
    Require(actual==expected,std::string(name)+": production bytes differ from the frozen pin");
    Require(PackHighpass(p,full)==expected,
        std::string(name)+": production bytes changed with the encoder capacity");
    Require(actual.size()%4==0,std::string(name)+": payload is not word aligned");
    // Both writers must refuse one byte short of the exact output, and the
    // refusal must be the exact capacity error, not a partial payload.
    RejectCapacity([](const Plane& q,std::size_t c){return legacy::PackHighpass(q,c);},p,expected.size()-1,name);
    RejectCapacity([](const Plane& q,std::size_t c){return PackHighpass(q,c);},p,expected.size()-1,name);
    RejectCapacity([](const Plane& q,std::size_t c){return PackHighpass(q,c);},p,0,name);
}
}
int main(){try{
    // Frozen byte pins (length in bytes, then hex).
    // empty_8x8: 8 bytes
    const char* pin_empty_8x8 = "d0c3114ba3000000";
    // dense_8x8: 212 bytes
    const char* pin_dense_8x8 = "c452e87114ba1c452e87114b50c452e83114ba0c452e83114ba0c452e87114ba1c452e87114ba0c452e87114ba1c452e83114ba0c452e83114ba0c452c93114b4cc452e87114ba0c452e87114ba0c452e83114ba1c452e875529fb114ba0c452e87114ba0c452e87114ba0c452e83114ba1c452e87114ba1c452e83114ba0c452e83114ba1c452e87114ba1c452e83114ba0c452dbb114ba0c452e87114ba1c452e87114ba1c452e83114ba0c452e87114ba1c452e87114ba1c452e87114ba1c452e87114ba0c452e83114ba1c452e83114ba300";
    // extremes_8x8: 212 bytes
    const char* pin_extremes_8x8 = "c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e83114ba1c452e8c0";
    // run_then_tail_8x16: 8 bytes
    const char* pin_run_then_tail_8x16 = "d0ba202622974600";
    // value_then_tail_run_8x16: 8 bytes
    const char* pin_value_then_tail_run_8x16 = "9a17440622974600";
    // run_boundaries_8x48: 32 bytes
    const char* pin_run_boundaries_8x48 = "0013480ba2003114ba0c56880c452e8743c500c452e8342e8788a5d180000000";
    // cubic_magnitudes_16x16: 508 bytes
    const char* pin_cubic_magnitudes_16x16 = "5ecf06bef62dd51baf116c5df174ac5f2f7435edd0d7f114b9cc452e77114bbcc452ef7114ba0c452e87114ba0c452e857b3c1afbd8b7546ebc45b177c5d2b17cbdd0d7b7435fc452e73114b9dc452ef3114bbdc452e83114ba1c452e83114ba15ecf06bef62dd51baf116c5df174ac5f2f7435edd0d7f114b9cc452e77114bbcc452ef7114ba0c452e87114ba0c452e857b3c1afbd8b7546ebc45b177c5d2b17cbdd0d7b7435fc452e73114b9dc452ef3114bbdc452e83114ba1c452e83114ba15ecf06bef62dd51baf116c5df174ac5f2f7435edd0d7f114b9cc452e77114bbcc452ef7114ba0c452e87114ba0c452e857b3c1afbd8b7546ebc45b177c5d2b17cbdd0d7b7435fc452e73114b9dc452ef3114bbdc452e83114ba1c452e83114ba15ecf06bef62dd51baf116c5df174ac5f2f7435edd0d7f114b9cc452e77114bbcc452ef7114ba0c452e87114ba0c452e857b3c1afbd8b7546ebc45b177c5d2b17cbdd0d7b7435fc452e73114b9dc452ef3114bbdc452e83114ba1c452e83114ba15ecf06bef62dd51baf116c5df174ac5f2f7435edd0d7f114b9cc452e77114bbcc452ef7114ba0c452e87114ba0c452e857b3c1afbd8b7546ebc45b177c5d2b17cbdd0d7b7435fc452e73114b9dc452ef3114bbdc452e83114ba1c452e83114ba15ecf06bef62dd51baf116c5df174ac5f2f7435edd0d7f114ba3";
    // bits_sequence_a: 16 bytes
    const char* pin_bits_sequence_a = "7fffffff55667788ffffffff80000000";
    // bits_sequence_b: 4 bytes
    const char* pin_bits_sequence_b = "91a2b3c0";
    { Plane p(8,8); CheckPinned("empty_8x8",p,pin_empty_8x8); }
    { Plane p(8,8); uint32_t state=0x1337BEEFu;
      for(int i=0;i<64;++i){ state=state*1664525u+1013904223u; int v=static_cast<int>(state>>16)-32768; if(!v)v=1; p.pixels[i]=static_cast<int16_t>(v); }
      CheckPinned("dense_8x8",p,pin_dense_8x8); }
    { Plane p(8,8); for(int i=0;i<64;++i)p.pixels[i]=(i&1)?int16_t{-32768}:int16_t{32767};
      CheckPinned("extremes_8x8",p,pin_extremes_8x8); }
    { Plane p(8,16); p.pixels[8*16-1]=1; CheckPinned("run_then_tail_8x16",p,pin_run_then_tail_8x16); }
    { Plane p(8,16); p.pixels[0]=1; CheckPinned("value_then_tail_run_8x16",p,pin_value_then_tail_run_8x16); }
    { Plane p(8,48); p.pixels[11]=1; p.pixels[31]=-1; p.pixels[63]=32767; p.pixels[123]=-32768; p.pixels[223]=1024;
      CheckPinned("run_boundaries_8x48",p,pin_run_boundaries_8x48); }
    { Plane p(16,16);
      const int mags[]={0,1,2,3,4,7,8,15,16,17,31,32,63,64,127,128,255,256,511,512,1023,1024,32767,32768};
      for(int i=0;i<256;++i){ const int m=mags[i%24]; p.pixels[i]=static_cast<int16_t>((i&1)?-m:m); }
      CheckPinned("cubic_magnitudes_16x16",p,pin_cubic_magnitudes_16x16); }
    // Nonzero stride padding must not reach the writer: the output has to be
    // byte-identical to the empty pin.
    { Plane p(8,8); p.stride=16; p.pixels.assign(static_cast<std::size_t>(16)*8,12345);
      for(int y=0;y<8;++y)for(int x=0;x<8;++x)p.pixels[y*16+x]=0;
      CheckPinned("padding_ignored_8x8",p,pin_empty_8x8); }
    // Primitive EntropyBits byte stream, including 32-bit codewords.
    { detail::EntropyBits bits(64,64);
      bits.Put(0,1); bits.Put(0x7fffffffu,31); bits.Put(0x55667788u,32);
      bits.Put(0xffffffffu,32); bits.Put(1,1); bits.Finish();
      Require(bits.bytes==FromHex(pin_bits_sequence_a),"bits_sequence_a differs from the frozen pin");
      const auto after=bits.bytes; bits.Finish();
      Require(bits.bytes==after,"Finish is not idempotent"); }
    { detail::EntropyBits bits(8,8);
      bits.Put(0x12345678u,29); bits.Finish();
      Require(bits.bytes==FromHex(pin_bits_sequence_b),"bits_sequence_b differs from the frozen pin"); }
    // Capacity boundaries of EntropyBits stay exact and emit no partial word.
    { detail::EntropyBits bits(3,3); bits.Put(0,24);
      Require(bits.bytes.empty(),"capacity refusal emitted a partial word");
      bool caught=false;
      try{bits.Finish();}catch(const std::length_error& e){caught=std::string(e.what())=="entropy capacity exceeded";}
      Require(caught,"EntropyBits Finish capacity refusal changed");
      Require(bits.bytes.empty(),"capacity failure emitted bytes"); }
    { detail::EntropyBits bits(4,4); bits.Put(0xffffffffu,32);
      Require(bits.bytes.size()==4,"full word did not emit");
      bool caught=false;
      try{bits.Put(0,1);}catch(const std::length_error& e){caught=std::string(e.what())=="entropy capacity exceeded";}
      Require(caught,"EntropyBits overflow after a full word changed");
      Require(bits.bytes.size()==4,"refusal changed the emitted bytes"); }
    // Invalid VLC codewords are refused with the exact message and no bytes.
    { detail::EntropyBits bits(4,4);
      for(unsigned size:{0u,33u}) {
          bool caught=false;
          try{bits.Put(0,size);}catch(const std::invalid_argument& e){caught=std::string(e.what())=="invalid VLC codeword";}
          Require(caught,"EntropyBits accepted an invalid codeword size");
      }
      bool caught=false;
      try{bits.Put(2,1);}catch(const std::invalid_argument& e){caught=std::string(e.what())=="invalid VLC codeword";}
      Require(caught,"EntropyBits accepted an oversized codeword");
      Require(bits.bytes.empty(),"invalid codeword emitted bytes"); }
    // Invalid plane refusals use the exact message in both writers.
    for(int invalid=0;invalid<9;++invalid) {
        Plane p(16,16);
        if(invalid==0)p.width=0;
        if(invalid==1)p.width=15;
        if(invalid==2)p.height=0;
        if(invalid==3)p.stride=8;
        if(invalid==4)p.stride=17;
        if(invalid==5)p.pixels.resize(1);
        if(invalid==6)p.height=kMaxDimension+1;
        if(invalid==7)p.width=kMaxDimension+1;
        if(invalid==8)p.stride=std::numeric_limits<int>::max();
        for(int legacy_writer=0;legacy_writer<2;++legacy_writer) {
            bool caught=false;
            const std::string label="invalid plane "+std::to_string(invalid)+(legacy_writer?" (legacy)":" (production)");
            try{
                if(legacy_writer)legacy::PackHighpass(p,100);else PackHighpass(p,100);
            }catch(const std::invalid_argument& e){caught=std::string(e.what())=="invalid entropy plane";}
            Require(caught,label+" was not refused with the exact message");
        }
    }
    std::cout<<"PASS: 9 frozen PackHighpass pins (empty, dense, extremes, tail runs, run boundaries, cubic magnitudes, padding) "
             <<"and 2 EntropyBits primitive pins; exact capacity and invalid-codeword/plane refusals\n";
}catch(const std::exception& e){std::cerr<<"FAIL: "<<e.what()<<'\n';return 1;}}
