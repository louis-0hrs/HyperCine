// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "../core/filmscan3_backend.h"
#include "../core/encoder_session_config.h"
#include "filmscan3_msl.h"
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <algorithm>
#include <chrono>
#include <condition_variable>
#include <cstring>
#include <mutex>
#include <thread>

namespace hypercine { namespace standalone { namespace detail {
namespace {
using Clock=std::chrono::steady_clock;
double Milliseconds(Clock::time_point start) { return std::chrono::duration<double,std::milli>(Clock::now()-start).count(); }
std::runtime_error Error(const char* context,NSError* error=nil) {
    return std::runtime_error(std::string(context)+(error ? ": "+std::string([[error localizedDescription] UTF8String]) : ""));
}
struct ColorArgs { uint32_t width,height,stride,ys,cs; };
struct WaveArgs { uint32_t width,height,src_stride,dst_stride,prescale; };
class Metal final : public Frontend {
    FilmScan3Geometry geometry_;
    id<MTLDevice> device_;
    id<MTLCommandQueue> queue_;
    id<MTLComputePipelineState> color_,horizontal_,vertical_;
    MetalTiming timing_;
    bool fail_next_completion_=false;
    struct Surface {
        int width=0,height=0,stride=0;
        id<MTLBuffer> buffer=nil;
        std::size_t Bytes() const { return static_cast<std::size_t>(stride)*height*2; }
    };
    struct Workspace {
        int width=0,height=0;
        std::size_t input_stride=0,bytes=0;
        id<MTLBuffer> input=nil;
        std::array<Surface,3> color;
        std::array<std::array<std::array<Surface,4>,3>,3> bands;
        Surface low,high;
    };
    // Slot 0 is the serial workspace. Slot 1 exists only while a borrowed
    // frame is still being packed and the next wavelet needs somewhere to land.
    std::array<std::shared_ptr<Workspace>,2> slots_;
    int held_=-1;
    struct Inflight { bool active=false; bool audit=false; int slot=0; id<MTLCommandBuffer> command=nil; };
    Inflight inflight_;
    // One worker copies the frame after next into the input the GPU is not
    // reading. The pack of the borrowed frame hides that copy.
    struct InputUpload {
        std::mutex mu;
        std::condition_variable cv;
        std::thread thread;
        const uint8_t* src=nullptr;
        void* dst=nullptr;
        std::size_t bytes=0;
        bool stop=false;
        bool work=false;
        bool busy=false;
        double copy_ms=0;
        InputUpload() { thread=std::thread([this]{ Run(); }); }
        ~InputUpload() {
            {
                std::lock_guard<std::mutex> lock(mu);
                stop=true;
            }
            cv.notify_all();
            if(thread.joinable()) thread.join();
        }
        void Run() {
            for(;;) {
                const uint8_t* src_local=nullptr; void* dst_local=nullptr; std::size_t n=0;
                {
                    std::unique_lock<std::mutex> lock(mu);
                    cv.wait(lock, [&]{ return work || stop; });
                    if(stop && !work) return;
                    src_local=src; dst_local=dst; n=bytes;
                    work=false;
                }
                const auto start=Clock::now();
                std::memcpy(dst_local, src_local, n);
                const double ms=Milliseconds(start);
                {
                    std::lock_guard<std::mutex> lock(mu);
                    copy_ms=ms;
                    busy=false;
                }
                cv.notify_all();
            }
        }
        void Start(void* dst_in, const uint8_t* src_in, std::size_t n) {
            std::lock_guard<std::mutex> lock(mu);
            dst=dst_in; src=src_in; bytes=n; copy_ms=0; busy=true; work=true;
            cv.notify_all();
        }
        double Finish() {
            std::unique_lock<std::mutex> lock(mu);
            cv.wait(lock, [&]{ return !busy; });
            return copy_ms;
        }
    };
    InputUpload upload_;
    int staging_slot_=-1;
    int staged_slot_=-1;
    bool stage_open_=false;
    std::size_t staged_bytes_=0;
    void NoteResident() {
        std::size_t resident=0;
        for(const auto& slot:slots_) if(slot) resident+=slot->bytes;
        timing_.peak_buffer_bytes=std::max(timing_.peak_buffer_bytes,resident);
    }
    int PickSlot() const {
        if(held_==0) return 1;
        return 0;
    }
    Surface AllocateSurface(int w,int h) {
        Surface out;out.width=w;out.height=h;out.stride=(w+7)&~7;
        out.buffer=Buffer(out.Bytes());return out;
    }
    void Prepare(int slot,int w,int h,std::size_t stride) {
        auto& workspace=slots_[slot];
        if(workspace && workspace->width==w && workspace->height==h && workspace->input_stride==stride)return;
        auto next=std::make_shared<Workspace>();
        next->width=w;next->height=h;next->input_stride=stride;
        const auto input_bytes=stride*(h-1)+static_cast<std::size_t>(w)*4;
        next->input=Buffer(input_bytes);next->bytes=input_bytes;
        for(int c=0;c<3;++c) {
            int cw=c?w/2:w,ch=h;
            next->color[c]=AllocateSurface(cw,ch);next->bytes+=next->color[c].Bytes();
            for(int l=0;l<3;++l) {
                cw/=2;ch/=2;
                for(auto& b:next->bands[c][l]) {b=AllocateSurface(cw,ch);next->bytes+=b.Bytes();}
            }
        }
        // The largest horizontal scratch fits all later channels/levels. Each
        // pass writes active samples; initially zero padding remains untouched.
        next->low=AllocateSurface(w/2,h);next->high=AllocateSurface(w/2,h);
        next->bytes+=next->low.Bytes()+next->high.Bytes();
        workspace=std::move(next);
        NoteResident();
    }
    Plane Download(const Surface& s,bool pixels=true) {
        Plane p(1,1);p.width=s.width;p.height=s.height;p.stride=s.stride;p.pixels.clear();
        if(pixels) {
            p.pixels.resize(static_cast<std::size_t>(s.stride)*s.height);
            std::memcpy(p.pixels.data(),s.buffer.contents,s.Bytes());
            ++timing_.readback_copies;timing_.readback_bytes+=s.Bytes();
        }
        return p;
    }
    // Production pack quantizes these samples in place. Audit keeps the copy above.
    Plane ViewBand(const Surface& s) {
        return Plane(s.width,s.height,s.stride,static_cast<int16_t*>(s.buffer.contents));
    }
    id<MTLBuffer> Buffer(std::size_t bytes,const void* input=nullptr) {
        if(bytes>device_.maxBufferLength) throw std::length_error("Metal buffer capacity exceeded");
        const auto allocate=Clock::now();
        id<MTLBuffer> buffer=[device_ newBufferWithLength:bytes options:MTLResourceStorageModeShared];
        if(!buffer)throw std::bad_alloc();
        timing_.peak_device_allocated_bytes=std::max(timing_.peak_device_allocated_bytes,static_cast<std::size_t>(device_.currentAllocatedSize));
        if(input)std::memcpy(buffer.contents,input,bytes);else std::memset(buffer.contents,0,bytes);
        ++timing_.buffer_allocations;timing_.allocation_ms+=Milliseconds(allocate);
        return buffer;
    }
    static std::size_t Bytes(const Plane& p) { return p.pixels.size()*sizeof(int16_t); }
    void Dispatch(id<MTLComputeCommandEncoder> encoder,id<MTLComputePipelineState> pipeline,
                  int width,int height) {
        [encoder setComputePipelineState:pipeline];
        const NSUInteger tx=std::min<NSUInteger>(pipeline.threadExecutionWidth,32);
        const NSUInteger ty=std::min<NSUInteger>(8,pipeline.maxTotalThreadsPerThreadgroup/tx);
        [encoder dispatchThreads:MTLSizeMake(width,height,1) threadsPerThreadgroup:MTLSizeMake(tx,ty,1)];
    }
    void Finish(id<MTLCommandBuffer> command,bool color,Clock::time_point submitted) {
        [command commit];++timing_.command_buffers;timing_.submit_ms+=Milliseconds(submitted);
        const auto wait=Clock::now();[command waitUntilCompleted];++timing_.waits;timing_.wait_ms+=Milliseconds(wait);
        if(command.status!=MTLCommandBufferStatusCompleted)throw Error("Metal command failed",command.error);
        const double gpu=(command.GPUEndTime-command.GPUStartTime)*1000;
        if(color){timing_.color_gpu_ms+=gpu;++timing_.color_dispatches;}
        else {timing_.wavelet_gpu_ms+=gpu;timing_.wavelet_dispatches+=3;}
    }
public:
    // Geometry is carried by the frontend, because Encode() derives the frame
    // geometry from frontend->Geometry(). Without this the Metal path could only
    // ever produce the 1080p default (#45).
    explicit Metal(FilmScan3Geometry geometry = {}) : geometry_(geometry) {
        @autoreleasepool {
            device_=MTLCreateSystemDefaultDevice();if(!device_)throw Error("No Metal device");
            queue_=[device_ newCommandQueue];if(!queue_)throw Error("No Metal command queue");
            NSError* error=nil;
            MTLCompileOptions* options=[MTLCompileOptions new];
            if (@available(macOS 15.0, *)) options.mathMode=MTLMathModeSafe;
            id<MTLLibrary> library=[device_ newLibraryWithSource:[NSString stringWithUTF8String:kFilmScan3Msl]
                options:options error:&error];
            if(!library)throw Error("FilmScan3 MSL compilation failed",error);
            auto pipeline=[&](NSString* name) -> id<MTLComputePipelineState> {
                id<MTLFunction> function=[library newFunctionWithName:name];
                if(!function)throw Error("Missing Metal function");
                id<MTLComputePipelineState> state=[device_ newComputePipelineStateWithFunction:function error:&error];
                if(!state)throw Error("Metal pipeline failed",error);return state;
            };
            color_=pipeline(@"color709");horizontal_=pipeline(@"horizontal26");vertical_=pipeline(@"vertical26");
        }
    }
    FrontendBackend Backend() const noexcept override { return FrontendBackend::Metal; }
    FilmScan3Geometry Geometry() const noexcept override { return geometry_; }
    std::string DeviceName() const override { return [device_.name UTF8String]; }
    MetalTiming Timing() const { return timing_; }
    bool ProfileHost() const override { return true; }
    void RecordHostTiming(const HostTiming& t) override {
        timing_.host.quant_ms+=t.quant_ms;timing_.host.coefficient_hash_ms+=t.coefficient_hash_ms;
        timing_.host.entropy_ms+=t.entropy_ms;timing_.host.framing_ms+=t.framing_ms;
    }
    void FailNextCompletion() { fail_next_completion_=true; }
    ~Metal() override {
        FinishInputStage();
        AbandonTransform();
        @autoreleasepool {
            inflight_.command=nil;
            for(auto& slot:slots_) slot.reset();
        }
    }
    bool OverlapsNextFrame() const noexcept override { return true; }
    void ReleaseBorrowedFrame() noexcept override { held_=-1; }
    void AbandonTransform() noexcept override {
        // StageGuard has joined the copy. Never consume a staged frame from a failed sequence.
        staged_slot_=-1;
        held_=-1;
        if(!inflight_.active) return;
        @autoreleasepool {
            if(inflight_.command) [inflight_.command waitUntilCompleted];
            inflight_.command=nil;inflight_.active=false;
        }
    }
    void BeginInputStage(const uint8_t* input,std::size_t bytes,int w,int h,std::size_t stride) override {
        if(stage_open_ || staged_slot_>=0) throw std::logic_error("Metal input stage is already active");
        ValidateFilmScan3Input(input,bytes,w,h,stride);
        if(stride>UINT32_MAX || stride*static_cast<std::size_t>(h)>UINT32_MAX)
            throw std::length_error("Metal input stride exceeds 32-bit indexing");
        const int target=inflight_.active ? held_ : PickSlot();
        if(target<0) throw std::logic_error("Metal input stage has no idle slot");
        if(slots_[target] && (slots_[target]->width!=w || slots_[target]->height!=h || slots_[target]->input_stride!=stride))
            throw std::invalid_argument("staged frame geometry changed");
        // Drain here. Submit's pool does not cover this call, and a buffer
        // autoreleased onto the caller's pool would outlive the frontend.
        void* contents=nullptr;
        std::size_t input_bytes=0;
        @autoreleasepool {
            Prepare(target,w,h,stride);
            input_bytes=stride*(static_cast<std::size_t>(h)-1)+static_cast<std::size_t>(w)*4;
            contents=slots_[target]->input.contents;
        }
        staging_slot_=target;
        staged_bytes_=input_bytes;
        stage_open_=true;
        upload_.Start(contents, input, input_bytes);
    }
    void FinishInputStage() override {
        if(!stage_open_) return;
        const double ms=upload_.Finish();
        stage_open_=false;
        staged_slot_=staging_slot_;
        staging_slot_=-1;
        ++timing_.upload_copies;
        timing_.uploaded_bytes+=staged_bytes_;
        timing_.upload_ms+=ms;
    }
    void SubmitTransform(const uint8_t* input,std::size_t bytes,int w,int h,std::size_t stride,bool audit) override {
        if(inflight_.active) throw std::logic_error("Metal frame is already in flight");
        if(stage_open_) throw std::logic_error("Metal input stage is still copying");
        ValidateFilmScan3Input(input,bytes,w,h,stride);
        if(stride>UINT32_MAX || stride*static_cast<std::size_t>(h)>UINT32_MAX)
            throw std::length_error("Metal input stride exceeds 32-bit indexing");
        @autoreleasepool {
            const int slot=PickSlot();
            Prepare(slot,w,h,stride);auto& pool=*slots_[slot];
            const auto input_bytes=stride*(h-1)+static_cast<std::size_t>(w)*4;
            if(staged_slot_==slot) {
                staged_slot_=-1;
            } else {
                staged_slot_=-1;
                const auto upload=Clock::now();
                std::memcpy(pool.input.contents,input,input_bytes);
                ++timing_.upload_copies;timing_.uploaded_bytes+=input_bytes;
                timing_.upload_ms+=Milliseconds(upload);
            }
            const auto submitted=Clock::now();
            id<MTLCommandBuffer> command=[queue_ commandBuffer];
            if(!command)throw Error("Metal pyramid command allocation failed");
            id<MTLComputeCommandEncoder> encoder=[command computeCommandEncoder];
            if(!encoder)throw Error("Metal pyramid color encoder allocation failed");
            [encoder setBuffer:pool.input offset:0 atIndex:0];
            for(int c=0;c<3;++c)[encoder setBuffer:pool.color[c].buffer offset:0 atIndex:c+1];
            ColorArgs color_args{uint32_t(w),uint32_t(h),uint32_t(stride),uint32_t(pool.color[0].stride),uint32_t(pool.color[1].stride)};
            [encoder setBytes:&color_args length:sizeof(color_args) atIndex:4];
            Dispatch(encoder,color_,w,h);[encoder endEncoding];++timing_.color_dispatches;
            for(int c=0;c<3;++c)for(int l=0;l<3;++l) {
                const auto& src=l ? pool.bands[c][l-1][0] : pool.color[c];
                const auto& dst=pool.bands[c][l];
                WaveArgs args{uint32_t(src.width),uint32_t(src.height),uint32_t(src.stride),uint32_t(dst[0].stride),uint32_t(l==1 ? 2:0)};
                encoder=[command computeCommandEncoder];
                if(!encoder)throw Error("Metal pyramid horizontal encoder allocation failed");
                [encoder setBuffer:src.buffer offset:0 atIndex:0];
                [encoder setBuffer:pool.low.buffer offset:0 atIndex:1];[encoder setBuffer:pool.high.buffer offset:0 atIndex:2];
                [encoder setBytes:&args length:sizeof(args) atIndex:3];
                Dispatch(encoder,horizontal_,dst[0].width,src.height);[encoder endEncoding];
                // Tracked buffers and separate encoders establish write/read and
                // scratch read/write ordering, including across channels/levels.
                encoder=[command computeCommandEncoder];
                if(!encoder)throw Error("Metal pyramid vertical encoder allocation failed");
                args.width=dst[0].width;args.src_stride=dst[0].stride;args.prescale=0;
                [encoder setBytes:&args length:sizeof(args) atIndex:3];
                for(int i=0;i<2;++i) {
                    [encoder setBuffer:i ? pool.high.buffer : pool.low.buffer offset:0 atIndex:0];
                    [encoder setBuffer:dst[i].buffer offset:0 atIndex:1];[encoder setBuffer:dst[i+2].buffer offset:0 atIndex:2];
                    Dispatch(encoder,vertical_,dst[0].width,dst[0].height);
                }
                [encoder endEncoding];timing_.wavelet_dispatches+=3;
            }
            inflight_.command=command;inflight_.audit=audit;inflight_.slot=slot;inflight_.active=true;
            [command commit];++timing_.command_buffers;timing_.submit_ms+=Milliseconds(submitted);
        }
    }
    FrontendFrame CompleteTransform() override {
        if(!inflight_.active || !inflight_.command) throw std::logic_error("No Metal frame is in flight");
        @autoreleasepool {
            id<MTLCommandBuffer> command=inflight_.command;
            const bool audit=inflight_.audit;
            const auto wait=Clock::now();[command waitUntilCompleted];++timing_.waits;timing_.wait_ms+=Milliseconds(wait);
            // Clear before any failure return so a later frame can reuse the workspace.
            inflight_.command=nil;inflight_.active=false;
            if(command.status!=MTLCommandBufferStatusCompleted)throw Error("Metal pyramid command failed",command.error);
            timing_.batch_gpu_ms+=(command.GPUEndTime-command.GPUStartTime)*1000;
            if(fail_next_completion_) {fail_next_completion_=false;throw Error("Injected Metal completion failure after GPU completion");}
            const int slot=inflight_.slot;
            const auto read=Clock::now();FrontendFrame out;auto& pool=*slots_[slot];
            for(int c=0;c<3;++c) {
                if(audit)out.color[c]=Download(pool.color[c]);
                for(int l=0;l<3;++l)for(int b=0;b<4;++b) {
                    const bool keep=audit || l==2 || b!=0;
                    if(keep && !audit) out.levels[c][l].bands[b]=ViewBand(pool.bands[c][l][b]);
                    else out.levels[c][l].bands[b]=Download(pool.bands[c][l][b],keep);
                }
            }
            if(!audit) held_=slot;
            timing_.readback_ms+=Milliseconds(read);return out;
        }
    }
    FrontendFrame Transform(const uint8_t* input,std::size_t bytes,int w,int h,std::size_t stride,bool audit) override {
        SubmitTransform(input,bytes,w,h,stride,audit);
        return CompleteTransform();
    }
    Planes Convert(const uint8_t* input,std::size_t bytes,int w,int h,std::size_t stride) override {
        ValidateFilmScan3Input(input,bytes,w,h,stride);
        if(stride>UINT32_MAX || stride*static_cast<std::size_t>(h)>UINT32_MAX)
            throw std::length_error("Metal input stride exceeds 32-bit indexing");
        @autoreleasepool {
            Planes out{Plane(w,h),Plane(w/2,h),Plane(w/2,h)};
            const auto upload=Clock::now();
            const auto inputBytes=stride*(h-1)+static_cast<std::size_t>(w)*4;
            id<MTLBuffer> src=Buffer(inputBytes,input);
            id<MTLBuffer> y=Buffer(Bytes(out[0])),cr=Buffer(Bytes(out[1])),cb=Buffer(Bytes(out[2]));
            timing_.peak_buffer_bytes=std::max(timing_.peak_buffer_bytes,inputBytes+Bytes(out[0])+Bytes(out[1])+Bytes(out[2]));
            timing_.upload_ms+=Milliseconds(upload);
            const auto submit=Clock::now();
            id<MTLCommandBuffer> command=[queue_ commandBuffer];
            id<MTLComputeCommandEncoder> encoder=[command computeCommandEncoder];
            if(!command || !encoder)throw Error("Metal color command allocation failed");
            [encoder setBuffer:src offset:0 atIndex:0];[encoder setBuffer:y offset:0 atIndex:1];
            [encoder setBuffer:cr offset:0 atIndex:2];[encoder setBuffer:cb offset:0 atIndex:3];
            ColorArgs args{uint32_t(w),uint32_t(h),uint32_t(stride),uint32_t(out[0].stride),uint32_t(out[1].stride)};
            [encoder setBytes:&args length:sizeof(args) atIndex:4];Dispatch(encoder,color_,w,h);[encoder endEncoding];
            Finish(command,true,submit);
            const auto read=Clock::now();
            std::memcpy(out[0].pixels.data(),y.contents,Bytes(out[0]));
            std::memcpy(out[1].pixels.data(),cr.contents,Bytes(out[1]));std::memcpy(out[2].pixels.data(),cb.contents,Bytes(out[2]));
            timing_.readback_ms+=Milliseconds(read);return out;
        }
    }
    WaveletLevel Forward(const Plane& input,int prescale) override {
        ValidateWaveletInput(input,prescale);
        @autoreleasepool {
            const int w=input.width/2,h=input.height/2;
            WaveletLevel out{{Plane(w,h),Plane(w,h),Plane(w,h),Plane(w,h)}};
            const auto upload=Clock::now();const std::size_t tempBytes=static_cast<std::size_t>(out.bands[0].stride)*input.height*2;
            id<MTLBuffer> src=Buffer(Bytes(input),input.pixels.data()),low=Buffer(tempBytes),high=Buffer(tempBytes);
            id<MTLBuffer> bands[4];for(int i=0;i<4;++i)bands[i]=Buffer(Bytes(out.bands[i]));
            timing_.peak_buffer_bytes=std::max(timing_.peak_buffer_bytes,Bytes(input)+2*tempBytes+4*Bytes(out.bands[0]));
            timing_.upload_ms+=Milliseconds(upload);
            const auto submit=Clock::now();id<MTLCommandBuffer> command=[queue_ commandBuffer];
            id<MTLComputeCommandEncoder> encoder=[command computeCommandEncoder];
            if(!command || !encoder)throw Error("Metal wavelet command allocation failed");
            WaveArgs args{uint32_t(input.width),uint32_t(input.height),uint32_t(input.stride),uint32_t(out.bands[0].stride),uint32_t(prescale)};
            [encoder setBuffer:src offset:0 atIndex:0];[encoder setBuffer:low offset:0 atIndex:1];[encoder setBuffer:high offset:0 atIndex:2];
            [encoder setBytes:&args length:sizeof(args) atIndex:3];Dispatch(encoder,horizontal_,w,input.height);
            // End encoders between dependent passes: tracked-resource hazard ordering.
            [encoder endEncoding];encoder=[command computeCommandEncoder];
            if(!encoder)throw Error("Metal vertical encoder allocation failed");
            args.width=w;args.src_stride=out.bands[0].stride;args.prescale=0;
            [encoder setBytes:&args length:sizeof(args) atIndex:3];
            for(int i=0;i<2;++i) {
                [encoder setBuffer:i ? high : low offset:0 atIndex:0];
                [encoder setBuffer:bands[i] offset:0 atIndex:1];[encoder setBuffer:bands[i+2] offset:0 atIndex:2];
                Dispatch(encoder,vertical_,w,h);
            }
            [encoder endEncoding];Finish(command,false,submit);
            const auto read=Clock::now();for(int i=0;i<4;++i)std::memcpy(out.bands[i].pixels.data(),bands[i].contents,Bytes(out.bands[i]));
            timing_.readback_ms+=Milliseconds(read);return out;
        }
    }
};
}
// Facts only: no command queue, pipeline, frame or resident workspace allocation.
EncoderDevice ProbeMetalEncoderDevice() {
    EncoderDevice facts;
    @autoreleasepool {
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        if (device) {
            facts.metal_available = true;
            facts.metal_max_buffer_length_bytes = device.maxBufferLength;
            facts.metal_recommended_working_set_bytes = device.recommendedMaxWorkingSetSize;
        }
    }
    return facts;
}
std::shared_ptr<Frontend> MetalFrontend() { return std::make_shared<Metal>(); }
std::shared_ptr<Frontend> MetalFrontend(FilmScan3Geometry geometry) {
    ValidateFilmScan3Geometry(geometry);
    return std::make_shared<Metal>(geometry);
}
void FailNextMetalCompletion(Frontend& frontend) {
    auto* metal=dynamic_cast<Metal*>(&frontend);
    if(!metal)throw std::invalid_argument("frontend is not Metal");metal->FailNextCompletion();
}
MetalTiming ReadMetalTiming(const Frontend& frontend) {
    const auto* metal=dynamic_cast<const Metal*>(&frontend);
    if(!metal)throw std::invalid_argument("frontend is not Metal");return metal->Timing();
}
}}}
