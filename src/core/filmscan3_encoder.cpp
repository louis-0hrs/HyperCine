// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "hypercine/filmscan3.h"
#include "filmscan3_backend.h"
#include "scoped_launch.h"
#include "quality_profile_bridge.h"
#include <algorithm>
#include <atomic>
#include <stdexcept>
#include <utility>
#include <chrono>
#include <cstring>
#include <future>
#include <mutex>
#include <thread>
namespace hypercine { namespace standalone {
FilmScan3Tables ComputeFilmScan3Tables(int limiter) {
    if(limiter<0 || limiter>20) throw std::invalid_argument("invalid FilmScan3 limiter");
    // Frozen quantize.h high tables; quantize.c FS3, progressive, 10-bit, GOP1.
    // FS3 disables the separate FixedQuality broadcast-rate limiter (vbr=256).
    const unsigned scale=(16u+static_cast<unsigned>(std::min(limiter,16))*2u)/2u;
    FilmScan3Tables out;
    for(unsigned c=0;c<3;++c) for(unsigned lv=0;lv<3;++lv) for(unsigned b=0;b<4;++b) {
        const auto at=c*12+lv*4+b;
        out.scale[at]=(b==0?4u:(b==3?1u:2u))<<(2*lv);
        if(!b) out.quant[at]=1;
        else if(lv) out.quant[at]=2*out.scale[at]/4;
        else {
            const unsigned base=b==3 ? (c?16u:12u) : 8u;
            out.quant[at]=std::max(2u,base*scale/16u);
        }
    }
    return out;
}
namespace {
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
void Metadata(Writer& s,const FilmScan3Metadata& m,unsigned frame) {
    Writer values;
    values.Record("GUID",'G',m.guid.data(),16);values.Record("DATE",'c',m.date.data(),10);
    values.Record("TIME",'c',m.time.data(),8);values.Record("TIMC",'c',m.timecode.data(),11);
    const uint8_t number[]={static_cast<uint8_t>(frame),static_cast<uint8_t>(frame>>8),static_cast<uint8_t>(frame>>16),static_cast<uint8_t>(frame>>24)};
    values.Record("UFRM",'L',number,4);
    s.Tag(-0x4002,static_cast<unsigned>(values.bytes.size()/4));s.Append(values.bytes);
    s.Tag(-0x4002,128);
    std::vector<uint8_t> free(504);Writer padding;padding.Record("FREE",0,free.data(),504);s.Append(padding.bytes);
}
uint64_t Hash(const Plane& p) {
    uint64_t h=14695981039346656037ull;
    for(int y=0;y<p.height;++y)for(int x=0;x<p.width;++x) {
        const auto v=static_cast<uint16_t>(p.samples()[y*p.stride+x]);
        h^=static_cast<uint8_t>(v);h*=1099511628211ull;h^=static_cast<uint8_t>(v>>8);h*=1099511628211ull;
    }
    return h;
}
int NextLimiter(const FilmScan3State& state, std::size_t pixels) {
    int limiter=state.fs_rate_limiter;
    if(state.previous_sample_bytes) {
        float compression=static_cast<float>(pixels*3*10/8)/static_cast<float>(state.previous_sample_bytes);
        compression=static_cast<float>(compression/1.5);
        if(compression>4.5f) {--limiter;if(compression>5.5f)--limiter;if(compression>6.5f)limiter-=2;}
        else if(compression<3.0f) {++limiter;if(compression<2.5f)++limiter;if(compression<2.0f)++limiter;if(compression<1.5f)limiter+=2;}
    }
    return std::clamp(limiter,0,20);
}
void Lowpass(Writer& s,const Plane& p) {
    s.Tag(4,0x1a4a);s.Tag(25,0);s.Tag(26,3);s.Tag(27,p.width);s.Tag(28,p.height);
    for(int tag:{31,29,32,30,33})s.Tag(tag,0);
    s.Tag(34,1);s.Tag(35,16);auto start=s.Begin(0x2000);s.Tag(4,0x0f0f);
    for(int y=0;y<p.height;++y) s.AppendRowU16(p.samples()+static_cast<std::size_t>(y)*p.stride,p.width);
    s.Tag(4,0x1b4b);s.End(start,0x2000);
}
}
namespace {
uint32_t MintHashSession() {
    static std::atomic<uint32_t> next{1};
    return next.fetch_add(1, std::memory_order_relaxed);
}
}
FilmScan3Encoder::FilmScan3Encoder(FilmScan3Backend backend) : frontend_(detail::BindFrontend(detail::SelectFrontend(backend))) {}
FilmScan3Encoder::FilmScan3Encoder(FilmScan3Geometry geometry) : frontend_(detail::BindFrontend(detail::CpuFrontend(geometry))) {}
FilmScan3Encoder::FilmScan3Encoder(FilmScan3Geometry geometry, WaveletIsa isa)
    : frontend_(detail::BindFrontend(detail::CpuFrontend(geometry, isa))) {}
FilmScan3Encoder::FilmScan3Encoder(FilmScan3Backend backend, FilmScan3Geometry geometry)
    : frontend_(detail::BindFrontend(detail::SelectFrontend(backend, geometry))) {}
FilmScan3Encoder::FilmScan3Encoder(FilmScan3Encoder&& other) noexcept {
    *this = std::move(other);
}
FilmScan3Encoder& FilmScan3Encoder::operator=(FilmScan3Encoder&& other) noexcept {
    if (this == &other) return *this;
    frontend_ = std::move(other.frontend_);
    state_ = other.state_;
    coefficient_hashing_ = other.coefficient_hashing_;
    quality_locked_ = other.quality_locked_;
    quality_ = other.quality_;
    hash_session_ = other.hash_session_;
    diagnostic_serial_ = other.diagnostic_serial_;
    active_ = other.active_;
    // A null frontend also means a valid, lazy default CPU session. Keep an
    // explicit inactive flag so the source cannot fall through to that backend
    // with the transferred session's old frame/profile/diagnostic state.
    other.state_ = FilmScan3State{};
    other.coefficient_hashing_ = true;
    other.quality_locked_ = false;
    other.quality_ = EncodingQuality::FilmScan3;
    other.hash_session_ = 0;
    other.diagnostic_serial_ = 1;
    other.active_ = false;
    return *this;
}
WaveletIsa FilmScan3Encoder::wavelet_isa() const noexcept {
    // The default-constructed encoder lazily takes the shared CPU frontend, which is
    // Auto-resolved at first use; report what that frontend will actually run.
    return frontend_ ? frontend_->Isa() : WaveletIsa::Auto;
}
void FilmScan3Encoder::SetCoefficientHashing(bool enabled) noexcept {
    if (active_) coefficient_hashing_=enabled;
}
void FilmScan3Encoder::SetSessionQuality(EncodingQuality quality) {
    if (!active_) throw std::logic_error("moved-from FilmScan3 encoder is inactive");
    const char* refusal=SessionProfileRefusalReason(quality);
    if(*refusal)throw std::invalid_argument(refusal);
    // The profile owns the rate limiter, the hysteresis token and the previous
    // sample size. Letting it change after a frame exists would hand one
    // profile's rate state to another profile's tables, so the session profile
    // is settled by the first successfully encoded frame. Re-asserting the same
    // profile is a no-op and stays allowed.
    if(quality_locked_ && quality!=quality_)
        throw std::logic_error("session quality profile is already fixed by an encoded frame; "
                               "construct a new encoder for another profile");
    quality_=quality;
}
void FilmScan3Encoder::StampDiagnosticOff(FilmScan3Frame& result) {
    // 0xD1 in the top byte, slot in the next, then session and serial. A skipped
    // frame is never all zeros, and two skipped frames do not share a fingerprint
    // inside the 24-bit session/serial window. These values are not FNV-64 hashes.
    if(!hash_session_) hash_session_=MintHashSession();
    const uint32_t serial=diagnostic_serial_++;
    for(unsigned i=0;i<30;++i) {
        result.coefficient_fnv64[i]=(uint64_t{0xD1}<<56) | (uint64_t{i}<<48)
            | ((uint64_t{hash_session_}&0xffffffu)<<24)
            | (uint64_t{serial}&0xffffffu);
    }
    result.coefficient_hash=FilmScan3CoefficientHash::DiagnosticOff;
}
FilmScan3Geometry FilmScan3Encoder::geometry() const noexcept {
    if (!active_) return {0,0,0};
    return frontend_ ? frontend_->Geometry() : FilmScan3Geometry{};
}
namespace {
// Frame-timecode default shared by the BGRA and native-planes entries, so the
// two paths cannot disagree on metadata before the caller supplies any.
FilmScan3Metadata DefaultMetadata(unsigned frame_index) {
    FilmScan3Metadata metadata;
    const unsigned f=frame_index,parts[]={f/(30*60*60)%24,f/(30*60)%60,f/30%60,f%30};
    for(unsigned p=0;p<4;++p){metadata.timecode[3*p]=static_cast<char>('0'+parts[p]/10);metadata.timecode[3*p+1]=static_cast<char>('0'+parts[p]%10);}
    return metadata;
}
}
FilmScan3Frame FilmScan3Encoder::Encode(const uint8_t* data,std::size_t bytes,std::size_t stride) {
    return Encode(data,bytes,stride,DefaultMetadata(state_.frame_index));
}
FilmScan3Frame FilmScan3Encoder::Encode(const uint8_t* data,std::size_t bytes,std::size_t stride,const FilmScan3Metadata& metadata) {
    if (!active_) throw std::logic_error("moved-from FilmScan3 encoder is inactive");
    if(state_.frame_index>=65535)throw std::length_error("FilmScan3 frame counter exhausted");
    auto selected=frontend_ ? frontend_ : detail::BindFrontend(detail::CpuFrontend());
    auto& frontend=*selected;
    const auto g=selected->Geometry();
    ValidateFilmScan3Geometry(g);
    frontend.ReleaseBorrowedFrame();
    auto pyramid=frontend.Transform(data,bytes,g.width,g.height,stride);
    return EncodePrepared(std::move(selected),std::move(pyramid),metadata);
}
FilmScan3Frame FilmScan3Encoder::Encode(const Planes& planes) {
    return Encode(planes,DefaultMetadata(state_.frame_index));
}
FilmScan3Frame FilmScan3Encoder::Encode(const Planes& planes,const FilmScan3Metadata& metadata) {
    if (!active_) throw std::logic_error("moved-from FilmScan3 encoder is inactive");
    if(state_.frame_index>=65535)throw std::length_error("FilmScan3 frame counter exhausted");
    auto selected=frontend_ ? frontend_ : detail::BindFrontend(detail::CpuFrontend());
    auto& frontend=*selected;
    const auto g=selected->Geometry();
    ValidateFilmScan3Geometry(g);
    // Validate before dispatch: a malformed plane set must not reach a backend
    // that could reinterpret it, and it must not consume session state.
    ValidateFilmScan3Planes(planes,g);
    frontend.ReleaseBorrowedFrame();
    auto pyramid=frontend.TransformPlanes(planes);
    return EncodePrepared(std::move(selected),std::move(pyramid),metadata);
}
std::vector<FilmScan3Frame> FilmScan3Encoder::EncodeSequence(
    bool (*pull)(void*, const uint8_t*&, std::size_t&, std::size_t&),
    void* context,
    void (*on_slot)(void*, int, double),
    void* slot_context) {
    if(!pull) throw std::invalid_argument("null FilmScan3 frame pull");
    if(!active_) throw std::logic_error("moved-from FilmScan3 encoder is inactive");
    auto selected=frontend_ ? frontend_ : detail::BindFrontend(detail::CpuFrontend());
    using Clock=std::chrono::steady_clock;
    auto elapsed=[](Clock::time_point start){
        return std::chrono::duration<double,std::milli>(Clock::now()-start).count();
    };
    const uint8_t* data=nullptr; std::size_t bytes=0, stride=0;
    if(!pull(context,data,bytes,stride)) return {};
    if(!selected->OverlapsNextFrame()) {
        std::vector<FilmScan3Frame> out;
        for(;;) {
            const auto start=Clock::now();
            out.push_back(Encode(data,bytes,stride));
            if(on_slot) on_slot(slot_context, static_cast<int>(out.back().state.frame_index), elapsed(start));
            if(!pull(context,data,bytes,stride)) return out;
        }
    }
    const auto geometry=selected->Geometry();
    auto submit=[&](const uint8_t* frame,std::size_t frame_bytes,std::size_t frame_stride) {
        selected->SubmitTransform(frame,frame_bytes,geometry.width,geometry.height,frame_stride,false);
    };
    // A failed pull can leave a staged input even when no command is in flight.
    struct Drain {
        detail::Frontend* frontend=nullptr;
        bool armed=true;
        ~Drain() { if(armed && frontend) frontend->AbandonTransform(); }
    } drain{selected.get()};
    const auto fill=Clock::now();
    // The previous call has finished packing its last borrowed frame. During
    // the loop below the current borrow must stay held across the next submit.
    selected->ReleaseBorrowedFrame();
    submit(data,bytes,stride);
    auto prepared=selected->CompleteTransform();
    std::size_t prepared_stride=stride;
    if(on_slot) on_slot(slot_context, -1, elapsed(fill));
    // The frame after the one about to be packed is copied before the steady
    // slots. Its replacement is then copied while that pack runs, into the
    // input buffer the GPU is not reading when its stride matches. The
    // caller's bytes may be one buffer, so each copy finishes before the
    // next pull, including those deferred until after the pack.
    const uint8_t* upcoming=nullptr; std::size_t upcoming_bytes=0, upcoming_stride=0;
    bool have_upcoming=pull(context,upcoming,upcoming_bytes,upcoming_stride);
    if(have_upcoming) {
        selected->BeginInputStage(upcoming,upcoming_bytes,geometry.width,geometry.height,upcoming_stride);
        selected->FinishInputStage();
    }
    struct StageGuard {
        detail::Frontend* frontend=nullptr;
        bool armed=false;
        ~StageGuard() { if(armed && frontend) frontend->FinishInputStage(); }
    } stage{selected.get()};
    std::vector<FilmScan3Frame> out;
    for(;;) {
        const uint8_t* after=nullptr; std::size_t after_bytes=0, after_stride=0;
        const bool have_after=have_upcoming && pull(context,after,after_bytes,after_stride);
        const auto slot=Clock::now();
        if(have_upcoming) {
            submit(upcoming,upcoming_bytes,upcoming_stride);
        }
        const bool overlap_stage=have_after && after_stride==prepared_stride;
        if(overlap_stage) {
            selected->BeginInputStage(after,after_bytes,geometry.width,geometry.height,after_stride);
            stage.armed=true;
        }
        // Copy the frontend pointer. EncodePrepared stores its by-value argument
        // and must not empty the pointer this loop still submits through.
        out.push_back(EncodePrepared(selected, std::move(prepared), DefaultMetadata(state_.frame_index)));
        if(stage.armed) {
            selected->FinishInputStage();
            stage.armed=false;
        }
        if(have_upcoming) {
            prepared=selected->CompleteTransform();
            prepared_stride=upcoming_stride;
        }
        if(have_after && !overlap_stage) {
            // The slot whose bands we just packed is now idle. Replacing
            // its workspace before CompleteTransform would invalidate the
            // current borrow. Stage here, still before the next pull.
            selected->BeginInputStage(after,after_bytes,geometry.width,geometry.height,after_stride);
            selected->FinishInputStage();
        }
        if(on_slot) on_slot(slot_context, static_cast<int>(out.back().state.frame_index), elapsed(slot));
        if(!have_upcoming) {
            drain.armed=false;
            return out;
        }
        upcoming=after; upcoming_bytes=after_bytes; upcoming_stride=after_stride;
        have_upcoming=have_after;
    }
}
FilmScan3Frame FilmScan3Encoder::EncodePrepared(std::shared_ptr<detail::Frontend> selected,
                                                detail::FrontendFrame&& prepared,
                                                const FilmScan3Metadata& metadata) {
    if (!active_) throw std::logic_error("moved-from FilmScan3 encoder is inactive");
    if(state_.frame_index>=65535)throw std::length_error("FilmScan3 frame counter exhausted");
    auto& frontend=*selected;
    const auto g=selected->Geometry();
    auto pyramid=std::move(prepared);
    const auto pixels=static_cast<std::size_t>(g.width)*g.height;
    using Clock=std::chrono::steady_clock;
    const auto quantize=frontend.Quantizer();
    const bool profile=frontend.ProfileHost();
    auto stamp=[&]{return profile ? Clock::now() : Clock::time_point{};};
    auto elapsed=[&](Clock::time_point start){return profile ? std::chrono::duration<double,std::milli>(Clock::now()-start).count() : 0.0;};
    detail::HostTiming timing;
    const auto host_start=stamp();
    FilmScan3Frame result;result.state=state_;
    // The frame limiter and its 36 quant/scale entries come from the single
    // shared SDK-free calculator (#29), not from a second local table. The
    // frozen FilmScan3 rate formula stays as an independent cross-check so a
    // drift between the two fails loudly instead of changing bytes silently.
    ProfileTableRequest request;
    request.quality=quality_;
    request.frame_index=state_.frame_index;
    request.fs_rate_limiter=state_.fs_rate_limiter;
    request.previous_completed_sample_bytes=state_.previous_sample_bytes;
    request.previous_overbitrate=state_.fs_overbitrate;
    request.width=g.width;request.height=g.height;
    const auto session=ComputeProfileTables(request);
    // The frozen rate formula is the FilmScan3 law. The other profiles run the
    // shared calculator's own feedback, so comparing them against this formula
    // would fail on correct input rather than catch a defect.
    if(quality_==EncodingQuality::FilmScan3 && session.fs_rate_limiter!=NextLimiter(state_,pixels))
        throw std::logic_error("shared quality state and frozen FilmScan3 rate feedback disagree");
    result.state.fs_rate_limiter=session.fs_rate_limiter;
    result.state.fs_overbitrate=session.overbitrate;
    result.tables=session.tables;
    Writer s(g.sample_capacity_bytes ? g.sample_capacity_bytes : FilmScan3SampleCapacity(pixels));
    s.Tag(1,9);s.Tag(2,3);const auto index=s.bytes.size();for(int c=0;c<3;++c)s.Tag(0,0);
    s.Tag(10,0);s.Tag(11,1);s.Tag(12,3);s.Tag(-71,32);s.Tag(84,1);s.Tag(-91,2);
    s.Tag(13,3);s.Tag(14,10);s.Tag(15,2);s.Tag(16,3);s.Tag(20,g.width);s.Tag(21,g.height);
    s.Tag(-69,state_.frame_index+1);s.Tag(70,10);s.Tag(-85,g.height);s.Tag(-79,0xa100);
    // Tag -80 carries the session quality enum. The SDK writes 1..6 here for
    // low..filmscan3; hard-coding 6 would relabel every other profile while
    // leaving the rest of the packet untouched.
    s.Tag(-80,static_cast<unsigned>(static_cast<int>(quality_)));s.Tag(-81,0x1a0);s.Tag(-83,0x2000);
    const auto sample=s.Begin(0x2200);Metadata(s,metadata,state_.frame_index);
    s.Tag(-63,0);s.Tag(-64,0);s.Tag(-65,16);s.Tag(-66,9);s.Tag(68,1);
    // Each returned sample keeps its pages, so a fresh framing copy faults
    // them. Touch the next buffer while this frame packs. A short buffer or
    // an allocation failure falls back to Reserve.
    struct PageWarm {
        std::vector<uint8_t> pages;
        std::thread worker;
        bool failed=false;
        explicit PageWarm(std::size_t bytes) {
            if(!bytes) return;
            worker=std::thread([this,bytes]{
                try { pages.resize(bytes); }
                catch(...) { failed=true; }
            });
        }
        PageWarm(const PageWarm&)=delete;
        ~PageWarm(){ if(worker.joinable()) worker.join(); }
        std::vector<uint8_t> Take(){
            if(worker.joinable()) worker.join();
            if(failed) return {};
            return std::move(pages);
        }
    };
    const std::size_t sample_limit=g.sample_capacity_bytes ? g.sample_capacity_bytes : 8*pixels+16384;
    // Small packets already frame in well under a tenth of a millisecond.
    // Warming those pages only adds a thread. 2 MB is the noise packet, not flat.
    const std::size_t warm_need=state_.previous_sample_bytes>=2u*1024u*1024u && state_.previous_sample_bytes<=sample_limit-65536
        ? state_.previous_sample_bytes+65536 : 0;
    PageWarm page_warm(warm_need);
    // Quantize and hash in the historical band order, then pack. Dense large
    // bands from every channel share one worker set so a luma band does not
    // wait for chroma to start. Sparse bands stay on the three-wide path:
    // creating workers for a run-length band costs more than it saves.
    // entropy_ms is wall time, never the sum of the workers.
    std::vector<uint8_t> payloads[3][3][3];
    struct PackJob { Plane* plane; std::size_t cap; std::vector<uint8_t>* dest; unsigned quant; uint64_t* hash_slot; };
    std::vector<PackJob> dense;
    for(int c=0;c<3;++c) {
        auto& channel=pyramid.levels[c];
        WaveletLevel* levels[]={&channel[0],&channel[1],&channel[2]};
        int sub=0;
        auto start=stamp();
        if(coefficient_hashing_){
            result.coefficient_fnv64[c*10+sub]=Hash(channel[2].bands[0]);
            timing.coefficient_hash_ms+=elapsed(start);
        }
        ++sub;
        for(int lv=2;lv>=0;--lv) {
            auto& bands=levels[lv]->bands;
            const int sub_level=sub;
            const std::size_t coefficients=static_cast<std::size_t>(bands[1].width)*static_cast<std::size_t>(bands[1].height);
            int nonzero=0;
            const int sample=std::min(bands[1].width,32);
            for(int x=0;x<sample;++x) if(bands[1].samples()[x]) ++nonzero;
            // Bands under the old 131072 cutoff are still dense on noise. They used
            // to pack on the calling thread before this pool, so their time sat on
            // top of the wall. Sparse bands do not join: a run-length band is
            // cheaper on its current path than as another job.
            const bool wide=coefficients>=32768u && nonzero>=8;
            if(wide) {
                // The quant of a wide band depends only on that band. Doing it
                // on the pack worker takes it off the serial path in front of
                // the entropy wall. The nonzero probe above already ran.
                for(int b=1;b<4;++b) {
                    auto& p=bands[b];
                    const auto q=result.tables.quant[c*12+lv*4+b];
                    uint64_t* slot=coefficient_hashing_ ? &result.coefficient_fnv64[c*10+sub_level+(b-1)] : nullptr;
                    dense.push_back(PackJob{&p,4*(static_cast<std::size_t>(p.width)*p.height+1),&payloads[c][lv][b-1],q,slot});
                }
            } else if(coefficients>=131072u) {
                // The wide probe missed. These bands are still large, which is
                // the flat and gradient case. Quantize each band on the job
                // that already packs it. The three bands do not alias, and the
                // hash slot is per band. The serial divisor and pixel order are
                // unchanged.
                start=stamp();
                std::future<std::vector<uint8_t>> jobs[3];
                for(int b=1;b<4;++b) {
                    Plane* plane=&bands[b];
                    const unsigned q=result.tables.quant[c*12+lv*4+b];
                    const std::size_t cap=4*(static_cast<std::size_t>(plane->width)*plane->height+1);
                    uint64_t* slot=coefficient_hashing_ ? &result.coefficient_fnv64[c*10+sub_level+(b-1)] : nullptr;
                    jobs[b-1]=std::async(std::launch::async,[plane,q,cap,slot,quantize]{
                        quantize(plane->samples(),plane->sample_count(),q);
                        if(slot) *slot=Hash(*plane);
                        return PackHighpass(*plane,cap);
                    });
                }
                for(int i=0;i<3;++i) payloads[c][lv][i]=jobs[i].get();
                timing.entropy_ms+=elapsed(start);
            } else {
                for(int b=1;b<4;++b) {
                    auto& p=bands[b];const auto q=result.tables.quant[c*12+lv*4+b];
                    start=stamp();quantize(p.samples(),p.sample_count(),q);
                    timing.quant_ms+=elapsed(start);
                    if(coefficient_hashing_){
                        start=stamp();
                        result.coefficient_fnv64[c*10+sub_level+(b-1)]=Hash(p);
                        timing.coefficient_hash_ms+=elapsed(start);
                    }
                    start=stamp();
                    payloads[c][lv][b-1]=PackHighpass(p,4*(static_cast<std::size_t>(p.width)*p.height+1));
                    timing.entropy_ms+=elapsed(start);
                }
            }
            sub+=3;
        }
    }
    if(!dense.empty()) {
        auto start=stamp();
        std::atomic<std::size_t> cursor{0};
        std::mutex error_mu;
        std::exception_ptr error;
        std::sort(dense.begin(),dense.end(),[](const PackJob& a,const PackJob& b){return a.cap>b.cap;});
        const unsigned workers=std::min<unsigned>(8u,static_cast<unsigned>(dense.size()));
        // Constructors are join-guarded. A failure after one live worker joins
        // that worker before the exception leaves, and the worker has not
        // quantized or packed. The sample and the session stay untouched.
        detail::LaunchJoin(detail::LaunchSite::DensePack, workers, [&](unsigned) {
            try {
                for(;;) {
                    const std::size_t i=cursor.fetch_add(1,std::memory_order_relaxed);
                    if(i>=dense.size()) return;
                    auto& job=dense[i];
                    quantize(job.plane->samples(),job.plane->sample_count(),job.quant);
                    if(job.hash_slot) *job.hash_slot=Hash(*job.plane);
                    *job.dest=PackHighpass(*job.plane,job.cap);
                }
            } catch(...) {
                std::lock_guard<std::mutex> lock(error_mu);
                if(!error) error=std::current_exception();
            }
        });
        if(error) std::rethrow_exception(error);
        timing.entropy_ms+=elapsed(start);
    }
    s.AdoptWarm(page_warm.Take());
    {
        std::size_t extra=4096;
        for(int c=0;c<3;++c) {
            const auto& ll=pyramid.levels[c][2].bands[0];
            extra+=static_cast<std::size_t>(ll.width)*static_cast<std::size_t>(ll.height)*2u;
            for(int lv=0;lv<3;++lv) for(int b=0;b<3;++b) extra+=payloads[c][lv][b].size();
        }
        s.Reserve(extra);
    }
    for(int c=0;c<3;++c) {
        if(c){s.Tag(1,3);s.Tag(62,c);}const auto begin=s.bytes.size();
        auto& channel=pyramid.levels[c];
        WaveletLevel* levels[]={&channel[0],&channel[1],&channel[2]};int sub=0;
        ++sub;Lowpass(s,channel[2].bands[0]);
        for(int lv=2;lv>=0;--lv) {
            auto& bands=levels[lv]->bands;const auto& p=bands[0];
            s.Tag(4,0x0d0d);s.Tag(37,lv?3:5);s.Tag(38,lv+1);s.Tag(39,lv+1);s.Tag(40,4);
            s.Tag(41,p.width);s.Tag(42,p.height);s.Tag(43,0);s.Tag(44,0);s.Tag(45,result.tables.scale[c*12+lv*4]);s.Tag(46,0);
            const auto level=s.Begin(0x2100);
            for(int b=1;b<4;++b) {
                auto& p=bands[b];const auto at=c*12+lv*4+b;const auto q=result.tables.quant[at];
                s.Tag(4,0x0e0e);s.Tag(48,b);s.Tag(72,1);s.Tag(49,p.width);s.Tag(50,p.height);s.Tag(51,sub++);
                s.Tag(52,3);s.Tag(53,q);s.Tag(54,result.tables.scale[at]);
                const auto band=s.Begin(0x2000);s.Tag(55,0);s.Append(payloads[c][lv][b-1]);s.Tag(56,0);s.End(band,0x2000);
            }
            s.Tag(4,0x0c0c);s.End(level,0x2100);
        }
        const auto channel_bytes=s.bytes.size()-begin;
        if(sub!=10)throw std::logic_error("FilmScan3 coefficient slot count");
        if(channel_bytes>std::numeric_limits<uint32_t>::max())throw std::length_error("CFHD channel index overflow");
        s.Patch(index+4*c,static_cast<uint32_t>(channel_bytes));
    }
    s.Tag(24,0);s.End(sample,0x2200);
    result.sample=std::move(s.bytes);
    timing.framing_ms=elapsed(host_start)-timing.quant_ms-timing.coefficient_hash_ms-timing.entropy_ms;
    if(profile)frontend.RecordHostTiming(timing);
    // Stamp only after the sample is closed and host timing has returned.
    // Both of those can throw. StampDiagnosticOff cannot, and it is the first
    // write to the diagnostic serial and hash session. A failed Encode therefore
    // leaves that identity untouched. Rate state is committed immediately after.
    if(coefficient_hashing_) result.coefficient_hash=FilmScan3CoefficientHash::Full;
    else StampDiagnosticOff(result);
    // Commit the lazy default binding only with a successful frame. Otherwise
    // frontend_ would remain null even after encoding, permitting a later
    // injection to change dimensions while carrying the old rate state.
    frontend_=std::move(selected);
    state_.fs_rate_limiter=result.state.fs_rate_limiter;
    state_.fs_overbitrate=result.state.fs_overbitrate;
    state_.previous_sample_bytes=result.sample.size();++state_.frame_index;
    // First successful frame settles the profile. Only reached after every
    // throwing step above, so a rejected Encode does not lock the session.
    quality_locked_=true;
    return result;
}
}}
