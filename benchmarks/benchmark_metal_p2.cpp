// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "../tests/metal_audit.h"
#include "../src/core/filmscan3_backend.h"
#include "../tests/reference_frame_generator.h"
#include <chrono>
#include <iomanip>
#include <sys/resource.h>
#include <CommonCrypto/CommonDigest.h>
#include <sstream>
#include <stdexcept>
#include <string>
using namespace hypercine::standalone;
using Clock=std::chrono::steady_clock;
double ms(Clock::time_point t){return std::chrono::duration<double,std::milli>(Clock::now()-t).count();}
class CpuMeter final : public detail::Frontend {
public:
 double conversion_ms=0,wavelet_ms=0;detail::HostTiming host;
 bool neon_cg709=false;
 // The geometry must travel with the meter. Without this override the encoder
 // falls back to the default 1920x1080 while the Metal side encodes the real
 // geometry, and the packet comparison then fails with a size mismatch that
 // looks like an encoder bug rather than a benchmark bug.
 FilmScan3Geometry geometry{};
 FilmScan3Geometry Geometry() const noexcept override { return geometry; }
 Planes Convert(const uint8_t* p,std::size_t n,int w,int h,std::size_t s) override {
  auto t=Clock::now();
  auto out=neon_cg709 ? detail::ConvertFilmScan3BgraNeon(p,n,w,h,s) : ConvertFilmScan3Bgra(p,n,w,h,s);
  conversion_ms+=ms(t);return out;
 }
 WaveletLevel Forward(const Plane& p,int s) override {auto t=Clock::now();auto out=ForwardLevel(p,s);wavelet_ms+=ms(t);return out;}
 std::string DeviceName() const override {return "CPU scalar measured";}
 bool ProfileHost() const override {return true;}
 void RecordHostTiming(const detail::HostTiming& t) override {host=t;}
};
std::string sha256(const uint8_t* p,std::size_t n) {
 unsigned char digest[CC_SHA256_DIGEST_LENGTH];CC_SHA256(p,static_cast<CC_LONG>(n),digest);
 std::ostringstream s;s<<std::hex<<std::setfill('0');for(auto v:digest)s<<std::setw(2)<<unsigned(v);return s.str();
}
int main(int argc, char** argv){try{
 hypercine::EncodingQuality quality = hypercine::EncodingQuality::FilmScan3;
 bool hashing = true;
 bool only_4k = false;
 bool pipeline = false;
#if defined(__APPLE__) && defined(__ARM_NEON)
 bool neon_cg709 = true;
#else
 bool neon_cg709 = false;
#endif
 for (int i = 1; i < argc; ++i) {
  const std::string arg = argv[i];
  if (arg == "--4k-only") only_4k = true;
  else if (arg == "--quality" && i + 1 < argc) {
   const std::string name = argv[++i];
   if (name == "low") quality = hypercine::EncodingQuality::Low;
   else if (name == "medium") quality = hypercine::EncodingQuality::Medium;
   else if (name == "high") quality = hypercine::EncodingQuality::High;
   else if (name == "filmscan1") quality = hypercine::EncodingQuality::FilmScan1;
   else if (name == "filmscan2") quality = hypercine::EncodingQuality::FilmScan2;
   else if (name == "filmscan3") quality = hypercine::EncodingQuality::FilmScan3;
   else throw std::invalid_argument("unknown quality");
  } else if (arg == "--cg709" && i + 1 < argc) {
   const std::string mode = argv[++i];
   if (mode == "scalar") neon_cg709 = false;
   else if (mode == "neon") neon_cg709 = true;
   else throw std::invalid_argument("cg709 must be scalar or neon");
  } else if (arg == "--pipeline") pipeline = true;
  else if (arg == "--coefficient-hash" && i + 1 < argc) {
   const std::string mode = argv[++i];
   if (mode == "full") hashing = true;
   else if (mode == "off") hashing = false;
   else throw std::invalid_argument("coefficient hash must be full or off");
  } else throw std::invalid_argument("unknown benchmark option");
 }
 const char* quality_name = hypercine::EncodingQualityName(quality);
 const char* hash_name = hashing ? "full" : "diagnostic_off";
 std::cout<<std::setprecision(10)<<"{\"schema\":1,\"quality\":\""<<quality_name<<"\",\"coefficient_hash\":\""<<hash_name<<"\",\"cg709\":\""<<(neon_cg709?"neon":"scalar")<<"\",\"schedule\":\""<<(pipeline?"overlap":"serial")<<"\",\"runs\":[";bool first=true;
 // Two real geometries, not one relabelled. Scenarios 0-4 stay at 1080p so the
 // earlier numbers remain comparable; 5-8 are genuine 3840x2160 input with the
 // matching 15360-byte stride. A report that cannot tell these apart is how the
 // first version of this benchmark ended up calling 1080p timings 4K.
 AlignedVector<uint8_t> input_1080(1920*1080*4);
 AlignedVector<uint8_t> input_4k(3840*2160*4);
 if(!pipeline){for(int scenario=0;scenario<9;++scenario){
  if (only_4k && scenario < 5) continue;
  const bool is_4k = scenario >= 5;
  const int gw = is_4k ? 3840 : 1920;
  const int gh = is_4k ? 2160 : 1080;
  const std::size_t gstride = static_cast<std::size_t>(gw) * 4;
  auto& input = is_4k ? input_4k : input_1080;
  FilmScan3Geometry geom; geom.width = gw; geom.height = gh;
  FilmScan3Encoder cpu{geom};
  cpu.SetSessionQuality(quality);
  cpu.SetCoefficientHashing(hashing);
  FilmScan3Encoder metal;
  metal.SetSessionQuality(quality);
  metal.SetCoefficientHashing(hashing);
  auto gpu=detail::MetalFrontend(geom);detail::FrontendAccess::Use(metal,gpu);
  auto cpu_meter=std::make_shared<CpuMeter>();
  cpu_meter->geometry = geom;
  cpu_meter->neon_cg709 = neon_cg709;
  detail::FrontendAccess::Use(cpu,cpu_meter);
  const int frames = (scenario==4?120 : scenario==3?16 : scenario==8?16 : 32);
  for(int i=0;i<frames;++i){
   const int p = scenario==0?1 : scenario==1?3 : scenario==2?7
               : scenario==5?1 : scenario==6?3 : scenario==7?7 : i%11;
   reference_fixture::GeneratePhase3AFrame(gw,gh,scenario<3?7:i,static_cast<reference_fixture::Phase3APattern>(p),input.data(),static_cast<int>(gstride),0x1337beef);
   FilmScan3Frame a,b;double ct,mt;auto before=detail::ReadMetalTiming(*gpu);double cpu_color_before=cpu_meter->conversion_ms,cpu_wave_before=cpu_meter->wavelet_ms;
   auto c=[&]{auto t=Clock::now();a=cpu.Encode(input.data(),input.size(),gstride);ct=ms(t);};
   auto m=[&]{auto t=Clock::now();b=metal.Encode(input.data(),input.size(),gstride);mt=ms(t);};
   if(i%2){m();c();}else{c();m();}
   metal_test::EqualPacket(a.sample,b.sample);auto after=detail::ReadMetalTiming(*gpu);
   if(a.state.frame_index!=b.state.frame_index || a.state.fs_rate_limiter!=b.state.fs_rate_limiter || a.state.previous_sample_bytes!=b.state.previous_sample_bytes || a.state.fs_overbitrate!=b.state.fs_overbitrate)
    throw std::logic_error("cpu/metal frame state diverged");
   if(hashing && !FilmScan3FullCoefficientHashesEqual(a,b)) throw std::logic_error("cpu/metal coefficient hashes diverged");
   if(!first)std::cout<<',';first=false;
   std::cout<<"{\"device\":\""<<gpu->DeviceName()<<"\",\"scenario\":"<<scenario<<",\"width\":"<<gw<<",\"height\":"<<gh<<",\"frame\":"<<i<<",\"cpu_ms\":"<<ct<<",\"metal_ms\":"<<mt
    <<",\"input_sha256\":\""<<sha256(input.data(),input.size())<<"\",\"packet_sha256\":\""<<sha256(b.sample.data(),b.sample.size())<<"\",\"sample_bytes\":"<<b.sample.size()<<",\"limiter\":"<<b.state.fs_rate_limiter
    <<",\"upload_ms\":"<<after.upload_ms-before.upload_ms<<",\"readback_ms\":"<<after.readback_ms-before.readback_ms
    <<",\"submit_ms\":"<<after.submit_ms-before.submit_ms<<",\"wait_ms\":"<<after.wait_ms-before.wait_ms
    <<",\"color_gpu_ms\":"<<after.color_gpu_ms-before.color_gpu_ms<<",\"wavelet_gpu_ms\":"<<after.wavelet_gpu_ms-before.wavelet_gpu_ms
    <<",\"batch_gpu_ms\":"<<after.batch_gpu_ms-before.batch_gpu_ms
    <<",\"allocation_ms\":"<<after.allocation_ms-before.allocation_ms
    <<",\"buffer_allocations\":"<<after.buffer_allocations-before.buffer_allocations
    <<",\"command_buffers\":"<<after.command_buffers-before.command_buffers
    <<",\"waits\":"<<after.waits-before.waits
    <<",\"upload_copies\":"<<after.upload_copies-before.upload_copies
    <<",\"readback_copies\":"<<after.readback_copies-before.readback_copies
    <<",\"uploaded_bytes\":"<<after.uploaded_bytes-before.uploaded_bytes
    <<",\"readback_bytes\":"<<after.readback_bytes-before.readback_bytes
    <<",\"cpu_conversion_ms\":"<<cpu_meter->conversion_ms-cpu_color_before
    <<",\"cpu_wavelet_ms\":"<<cpu_meter->wavelet_ms-cpu_wave_before
    <<",\"quant_ms\":"<<after.host.quant_ms-before.host.quant_ms
    <<",\"coefficient_hash_ms\":"<<after.host.coefficient_hash_ms-before.host.coefficient_hash_ms
    <<",\"entropy_ms\":"<<after.host.entropy_ms-before.host.entropy_ms
    <<",\"framing_ms\":"<<after.host.framing_ms-before.host.framing_ms
    <<",\"peak_buffer_bytes\":"<<after.peak_buffer_bytes<<",\"device_allocated_bytes\":"<<after.peak_device_allocated_bytes
    <<",\"frame_coefficient_hash\":\""<<FilmScan3CoefficientHashName(b.coefficient_hash)<<"\"}";
  }
 }
 } else {
 struct PipePull {
  int scenario=0, index=0, frames=0, gw=0, gh=0;
  std::size_t stride=0, bytes=0;
  uint8_t* input=nullptr;
  std::vector<std::string> input_sha;
 };
 auto pull=[](void* ctx, const uint8_t*& data, std::size_t& bytes, std::size_t& stride)->bool {
  auto* s=static_cast<PipePull*>(ctx);
  if(s->index>=s->frames) return false;
  const int i=s->index, scenario=s->scenario;
  const int pattern=scenario==0?1 : scenario==1?3 : scenario==2?7
                   : scenario==5?1 : scenario==6?3 : scenario==7?7 : i%11;
  reference_fixture::GeneratePhase3AFrame(s->gw,s->gh,scenario<3?7:i,static_cast<reference_fixture::Phase3APattern>(pattern),s->input,static_cast<int>(s->stride),0x1337beef);
  s->input_sha.push_back(sha256(s->input, s->bytes));
  data=s->input; bytes=s->bytes; stride=s->stride;
  ++s->index;
  return true;
 };
 struct Sink {
  detail::Frontend* gpu=nullptr;
  detail::MetalTiming previous{};
  bool have=false;
  double fill=0;
  struct Row { double slot=0, upload=0, readback=0, submit=0, wait=0, entropy=0, quant=0, framing=0, batch=0; };
  std::vector<Row> rows;
 };
 auto on_slot=[](void* ctx, int frame, double slot_ms) {
  auto* s=static_cast<Sink*>(ctx);
  const auto now=detail::ReadMetalTiming(*s->gpu);
  if(frame<0) { s->fill=slot_ms; s->previous=now; s->have=true; return; }
  Sink::Row row; row.slot=slot_ms;
  if(s->have) {
   row.upload=now.upload_ms-s->previous.upload_ms;
   row.readback=now.readback_ms-s->previous.readback_ms;
   row.submit=now.submit_ms-s->previous.submit_ms;
   row.wait=now.wait_ms-s->previous.wait_ms;
   row.entropy=now.host.entropy_ms-s->previous.host.entropy_ms;
   row.quant=now.host.quant_ms-s->previous.host.quant_ms;
   row.framing=now.host.framing_ms-s->previous.host.framing_ms;
   row.batch=now.batch_gpu_ms-s->previous.batch_gpu_ms;
  }
  s->previous=now; s->have=true; s->rows.push_back(row);
 };
 for(int scenario=0;scenario<9;++scenario){
  if (only_4k && scenario < 5) continue;
  const bool is_4k = scenario >= 5;
  const int gw = is_4k ? 3840 : 1920;
  const int gh = is_4k ? 2160 : 1080;
  const std::size_t gstride = static_cast<std::size_t>(gw) * 4;
  auto& input = is_4k ? input_4k : input_1080;
  FilmScan3Geometry geom; geom.width = gw; geom.height = gh;
  FilmScan3Encoder cpu{geom};
  cpu.SetSessionQuality(quality);
  cpu.SetCoefficientHashing(hashing);
  FilmScan3Encoder metal;
  metal.SetSessionQuality(quality);
  metal.SetCoefficientHashing(hashing);
  auto gpu=detail::MetalFrontend(geom);detail::FrontendAccess::Use(metal,gpu);
  auto cpu_meter=std::make_shared<CpuMeter>();
  cpu_meter->geometry = geom;
  cpu_meter->neon_cg709 = neon_cg709;
  detail::FrontendAccess::Use(cpu,cpu_meter);
  const int frames = (scenario==4?120 : scenario==3?16 : scenario==8?16 : 32);
  std::vector<FilmScan3Frame> cpu_frames;
  std::vector<double> cpu_times;
  std::vector<std::string> cpu_sha;
  cpu_frames.reserve(frames); cpu_times.reserve(frames); cpu_sha.reserve(frames);
  for(int i=0;i<frames;++i){
   const int pattern=scenario==0?1 : scenario==1?3 : scenario==2?7
                    : scenario==5?1 : scenario==6?3 : scenario==7?7 : i%11;
   reference_fixture::GeneratePhase3AFrame(gw,gh,scenario<3?7:i,static_cast<reference_fixture::Phase3APattern>(pattern),input.data(),static_cast<int>(gstride),0x1337beef);
   cpu_sha.push_back(sha256(input.data(), input.size()));
   auto t=Clock::now();
   cpu_frames.push_back(cpu.Encode(input.data(), input.size(), gstride));
   cpu_times.push_back(ms(t));
  }
  PipePull pipe; pipe.scenario=scenario; pipe.frames=frames; pipe.gw=gw; pipe.gh=gh;
  pipe.stride=gstride; pipe.input=input.data(); pipe.bytes=input.size();
  Sink sink; sink.gpu=gpu.get();
  auto metal_frames=metal.EncodeSequence(+pull, &pipe, +on_slot, &sink);
  if(metal_frames.size()!=cpu_frames.size() || sink.rows.size()!=metal_frames.size() || pipe.input_sha.size()!=metal_frames.size())
   throw std::logic_error("overlapped frame count diverged");
  for(std::size_t i=0;i<metal_frames.size();++i){
   const auto& a=cpu_frames[i]; const auto& b=metal_frames[i]; const auto& row=sink.rows[i];
   if(cpu_sha[i]!=pipe.input_sha[i]) throw std::logic_error("overlapped input diverged");
   metal_test::EqualPacket(a.sample,b.sample);
   if(a.state.frame_index!=b.state.frame_index || a.state.fs_rate_limiter!=b.state.fs_rate_limiter || a.state.previous_sample_bytes!=b.state.previous_sample_bytes || a.state.fs_overbitrate!=b.state.fs_overbitrate)
    throw std::logic_error("cpu/metal frame state diverged");
   if(hashing && !FilmScan3FullCoefficientHashesEqual(a,b)) throw std::logic_error("cpu/metal coefficient hashes diverged");
   if(!first)std::cout<<','; first=false;
   std::cout<<"{\"device\":\""<<gpu->DeviceName()<<"\",\"scenario\":"<<scenario<<",\"width\":"<<gw<<",\"height\":"<<gh<<",\"frame\":"<<i
    <<",\"cpu_ms\":"<<cpu_times[i]<<",\"metal_ms\":"<<row.slot
    <<",\"fill_ms\":"<<sink.fill<<",\"tail\":"<<(i+1==metal_frames.size()?"true":"false")
    <<",\"input_sha256\":\""<<pipe.input_sha[i]<<"\",\"packet_sha256\":\""<<sha256(b.sample.data(),b.sample.size())<<"\",\"sample_bytes\":"<<b.sample.size()<<",\"limiter\":"<<b.state.fs_rate_limiter
    <<",\"upload_ms\":"<<row.upload<<",\"readback_ms\":"<<row.readback
    <<",\"submit_ms\":"<<row.submit<<",\"wait_ms\":"<<row.wait
    <<",\"batch_gpu_ms\":"<<row.batch
    <<",\"quant_ms\":"<<row.quant
    <<",\"entropy_ms\":"<<row.entropy
    <<",\"framing_ms\":"<<row.framing
    <<",\"peak_buffer_bytes\":"<<sink.previous.peak_buffer_bytes<<",\"device_allocated_bytes\":"<<sink.previous.peak_device_allocated_bytes
    <<",\"frame_coefficient_hash\":\""<<FilmScan3CoefficientHashName(b.coefficient_hash)<<"\"}";
  }
 }
 }
 rusage u{};getrusage(RUSAGE_SELF,&u);std::cout<<"],\"peak_rss_bytes\":"<<u.ru_maxrss<<",\"packet_equality\":\"PASS\"}\n";
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}
