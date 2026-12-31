// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "cpu/wavelet_simd.h"
#ifdef HYPERCINE_WAVELET_STAGES_ONLY
#include "hypercine/standalone.h"
#else
#include "hypercine/filmscan3.h"
#endif
#include "bench_host.h"
#include <algorithm>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <functional>
#include <iostream>
#include <mutex>
#include <new>
#include <numeric>
#include <string>
#include <thread>
#include <utility>
#include <vector>
#ifndef HYPERCINE_WAVELET_STAGES_ONLY
#include "../tests/wavelet_simd_frontend.h"
#endif
#ifdef _WIN32
#if defined(_M_IX86) || defined(_M_X64)
#include <intrin.h>
#endif
#endif
using namespace hypercine::detail;
using namespace hypercine::standalone;
namespace {
using Clock=std::chrono::steady_clock;

class WorkerPool {
public:
    using Task=std::function<void(int)>;
    struct WorkerBusy {
        double sum_ms=0.0;
        double max_ms=0.0;
    };
    explicit WorkerPool(int workers):workers_(workers),busy_ms_(static_cast<std::size_t>(workers),0.0) {
        if (workers_<=1) return;
        threads_.reserve(static_cast<std::size_t>(workers_));
        try {
            for (int i=0;i<workers_;++i) threads_.emplace_back([this,i] { WorkerLoop(i); });
        } catch (...) {
            {
                std::lock_guard<std::mutex> lock(mutex_);
                stop_=true;
            }
            cv_.notify_all();
            for (auto& thread:threads_) thread.join();
            throw;
        }
    }
    ~WorkerPool() {
        if (threads_.empty()) return;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            stop_=true;
        }
        cv_.notify_all();
        for (auto& thread:threads_) thread.join();
    }
    WorkerPool(const WorkerPool&)=delete;
    WorkerPool& operator=(const WorkerPool&)=delete;
    int threads_created() const { return static_cast<int>(threads_.size()); }
    template<class F> WorkerBusy Run(F&& task) {
        if (workers_==1) {
            const auto start=Clock::now();
            task(0);
            const double ms=std::chrono::duration<double,std::milli>(Clock::now()-start).count();
            return {ms,ms};
        }
        const Task stored=task;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            task_=&stored;
            completed_=0;
            ++generation_;
        }
        cv_.notify_all();
        std::unique_lock<std::mutex> lock(mutex_);
        done_cv_.wait(lock,[this] { return completed_==workers_; });
        task_=nullptr;
        WorkerBusy busy;
        for (double ms:busy_ms_) {
            busy.sum_ms+=ms;
            busy.max_ms=std::max(busy.max_ms,ms);
        }
        return busy;
    }
private:
    void WorkerLoop(int index) {
        int seen_generation=0;
        for (;;) {
            const Task* task=nullptr;
            {
                std::unique_lock<std::mutex> lock(mutex_);
                cv_.wait(lock,[this,&seen_generation] {
                    return stop_ || generation_!=seen_generation;
                });
                if (stop_) return;
                seen_generation=generation_;
                task=task_;
            }
            const auto start=Clock::now();
            (*task)(index);
            const double ms=std::chrono::duration<double,std::milli>(Clock::now()-start).count();
            {
                std::lock_guard<std::mutex> lock(mutex_);
                busy_ms_[static_cast<std::size_t>(index)]=ms;
                if (++completed_==workers_) done_cv_.notify_one();
            }
        }
    }
    int workers_;
    std::vector<std::thread> threads_;
    std::vector<double> busy_ms_;
    std::mutex mutex_;
    std::condition_variable cv_;
    std::condition_variable done_cv_;
    const Task* task_=nullptr;
    int generation_=0;
    int completed_=0;
    bool stop_=false;
};

double SortedMedian(const std::vector<double>& values) {
    if (values.empty()) throw std::logic_error("median requires samples");
    const auto mid=values.size()/2;
    return values.size()%2 ? values[mid] : (values[mid-1]+values[mid])/2;
}

double Median(std::vector<double> values) {
    std::sort(values.begin(),values.end());
    return SortedMedian(values);
}

struct SessionStageSample {
    double convert_ms=0.0;
    double wavelet_ms=0.0;
    double quant_ms=0.0;
    double coefficient_hash_ms=0.0;
    double entropy_ms=0.0;
    double framing_ms=0.0;
};
struct SessionStageBreakdown {
    double convert_ms=0.0;
    double wavelet_ms=0.0;
    double quant_ms=0.0;
    double coefficient_hash_ms=0.0;
    double entropy_ms=0.0;
    double framing_ms=0.0;
    double total_ms=0.0;
    int identity_checks=0;
    std::size_t first_timed_bytes=0;
    uint64_t first_timed_coefficient_hash=0;
};

struct StripSummary {
    int strips=1;
    std::vector<int> boundaries;
    std::size_t plane_working_set_bytes=0;
    std::size_t max_strip_working_set_bytes=0;
    uint64_t output_hash=0;
};

std::string Hex64(uint64_t value) {
    std::string out(16,'0');
    static const char digits[]="0123456789abcdef";
    for (int i=15;i>=0;--i) { out[static_cast<std::size_t>(i)]=digits[value&0xfu]; value>>=4; }
    return out;
}

uint64_t Fnv64Update(uint64_t hash,const void* data,std::size_t bytes) {
    const uint8_t* p=static_cast<const uint8_t*>(data);
    for (std::size_t i=0;i<bytes;++i) { hash^=p[i]; hash*=1099511628211ULL; }
    return hash;
}

// One guard is one 64-byte cache line of int16 samples; strip boundaries use
// the same cache-line unit in the source and output planes. The production
// AlignedVector allocator stays at 32-byte alignment; the strip probe below
// is the only place that requests 64-byte alignment and verifies real
// addresses instead of offsets relative to a possibly misaligned plane.
constexpr std::size_t kStripAlignmentBytes=64;
constexpr std::size_t kStripAlignSamples=kStripAlignmentBytes/sizeof(int16_t);
constexpr std::size_t kStripGuardSamples=kStripAlignSamples;
constexpr std::size_t kStripMisalignBytes=32;
constexpr std::size_t kStripMisalignSamples=kStripMisalignBytes/sizeof(int16_t);
constexpr int16_t kStripCanary=12345;
static_assert(kStripAlignSamples==32,"strip unit must be one 64-byte line");
static_assert(kStripMisalignSamples==16,"32-byte negative control must be 16 int16 samples");

// Benchmark-only sample store. The active plane and both guards are placed
// behind a 64-byte-aligned allocation base. misalign_samples exists only for
// the intentional 32-byte-offset negative control; production buffers never
// use this class.
class StripStore {
public:
    StripStore(std::size_t active_samples,int misalign_samples):
        samples_(active_samples) {
        const std::size_t total=active_samples+2*kStripGuardSamples+
            static_cast<std::size_t>(misalign_samples);
        const std::size_t bytes=total*sizeof(int16_t);
        const std::size_t allocation=
            (bytes+kStripAlignmentBytes-1)&~(kStripAlignmentBytes-1);
        base_=static_cast<int16_t*>(::operator new(
            allocation,std::align_val_t{kStripAlignmentBytes}));
        guard_begin_=base_+static_cast<std::size_t>(misalign_samples);
        active_=guard_begin_+kStripGuardSamples;
        std::fill(guard_begin_,guard_begin_+samples_+2*kStripGuardSamples,
                  kStripCanary);
    }
    ~StripStore() {
        ::operator delete(base_,std::align_val_t{kStripAlignmentBytes});
    }
    StripStore(const StripStore&)=delete;
    StripStore& operator=(const StripStore&)=delete;
    int16_t* data() const { return guard_begin_; }
    std::size_t size() const { return samples_+2*kStripGuardSamples; }
    int16_t* active() const { return active_; }
private:
    int16_t* base_=nullptr;
    int16_t* guard_begin_=nullptr;
    int16_t* active_=nullptr;
    std::size_t samples_=0;
};

void RequireAddressAligned(const char* plane,const char* what,
                           const int16_t* pointer) {
    const std::uintptr_t address=reinterpret_cast<std::uintptr_t>(pointer);
    const std::uintptr_t residue=address%kStripAlignmentBytes;
    if (residue!=0) {
        throw std::logic_error(std::string("actual ")+plane+" "+what+
            " is not 64-byte aligned (address mod 64 = "+
            std::to_string(residue)+")");
    }
}

void RequireStripStartAligned(const char* plane,int boundary,
                              const int16_t* pointer) {
    const std::uintptr_t address=reinterpret_cast<std::uintptr_t>(pointer);
    const std::uintptr_t residue=address%kStripAlignmentBytes;
    if (residue!=0) {
        throw std::logic_error(std::string("actual ")+plane+
            " strip start at sample "+std::to_string(boundary)+
            " is not 64-byte aligned (address mod 64 = "+
            std::to_string(residue)+")");
    }
}

class StageWorkspace {
public:
    StageWorkspace(int width,int height,int misalign_samples=0):
        w_(width),h_(height),
        src_store_(std::size_t(width)*height,misalign_samples),
        low_store_(std::size_t(width)*height,misalign_samples),
        high_store_(std::size_t(width)*height,misalign_samples),
        src_(src_store_.active()),
        low_(low_store_.active()),
        high_(high_store_.active()),
        output_samples_(std::size_t(width)*height/2) {
        uint32_t seed=0x1337beefu;
        for (int y=0;y<h_;++y) for (int x=0;x<w_;++x) {
            seed=seed*1664525u+1013904223u;
            src_[std::size_t(y)*w_+x]=static_cast<int16_t>(int(seed>>16)-32768);
        }
    }
    int16_t* src() const { return src_; }
    int16_t* low() const { return low_; }
    int16_t* high() const { return high_; }
    std::size_t samples() const { return std::size_t(w_)*h_; }
    void ResetOutput() {
        std::fill(low_,low_+samples(),kStripCanary);
        std::fill(high_,high_+samples(),kStripCanary);
    }
    void CheckCanaries() const {
        CheckCanaries(src_store_,src_,samples());
        CheckCanaries(low_store_,low_,output_samples_);
        CheckCanaries(high_store_,high_,output_samples_);
    }
    void CheckAlignment() const {
        RequireAddressAligned("src","guard start",src_store_.data());
        RequireAddressAligned("low","guard start",low_store_.data());
        RequireAddressAligned("high","guard start",high_store_.data());
        RequireAddressAligned("src","active start",src_);
        RequireAddressAligned("low","active start",low_);
        RequireAddressAligned("high","active start",high_);
        RequireAddressAligned("src","guard end",
            src_store_.data()+src_store_.size()-kStripGuardSamples);
        RequireAddressAligned("low","guard end",
            low_store_.data()+low_store_.size()-kStripGuardSamples);
        RequireAddressAligned("high","guard end",
            high_store_.data()+high_store_.size()-kStripGuardSamples);
    }
    uint64_t OutputHash() const {
        uint64_t hash=Fnv64Update(14695981039346656037ULL,low_,output_samples_*sizeof(int16_t));
        return Fnv64Update(hash,high_,output_samples_*sizeof(int16_t));
    }
private:
    static void CheckCanaries(const StripStore& store,const int16_t* active,
                              std::size_t written) {
        const std::size_t active_samples=store.size()-2*kStripGuardSamples;
        if (written>active_samples) throw std::logic_error("stage output exceeds guarded plane");
        const int16_t* store_data=store.data();
        for (std::size_t i=0;i<kStripGuardSamples;++i) {
            if (store_data[i]!=kStripCanary ||
                store_data[store.size()-kStripGuardSamples+i]!=kStripCanary)
                throw std::logic_error("stage canary changed outside the guarded plane");
        }
        const int16_t* begin=store_data+kStripGuardSamples;
        for (std::size_t i=written;i<active_samples;++i) {
            if (begin[i]!=kStripCanary)
                throw std::logic_error("stage canary changed after the written region");
        }
        if (active!=begin) throw std::logic_error("stage plane offset changed");
    }
    int w_;
    int h_;
    StripStore src_store_;
    StripStore low_store_;
    StripStore high_store_;
    int16_t* src_;
    int16_t* low_;
    int16_t* high_;
    std::size_t output_samples_;
};

int StripUnitAlignment(int stride,int output_stride) {
    const int align=static_cast<int>(kStripAlignSamples);
    for (int unit=1;unit<=align;++unit) {
        if ((unit*stride)%align==0 && (unit*output_stride)%align==0) return unit;
    }
    throw std::logic_error("no cache-line-aligned strip boundary for this stride");
}

// Boundaries are sample offsets along the strip axis: rows for horizontal
// stages, columns for vertical stages. Every boundary starts on a 64-byte cache
// line in the source plane and in the low/high output planes. The relative
// stride test is necessary but not sufficient: the actual pointers handed to
// the stage are checked modulo 64 as well.
std::vector<int> StripBoundaries(int extent,int strips,bool vertical,int stride,int output_stride,
                                 const int16_t* src,const int16_t* low,const int16_t* high) {
    if (strips<1 || extent<strips) throw std::logic_error("strip count does not fit the stage extent");
    const int align=static_cast<int>(kStripAlignSamples);
    const int unit=vertical?align:StripUnitAlignment(stride,output_stride);
    if ((extent%unit)!=0) throw std::logic_error("strip boundary is not cache-line aligned");
    const auto aligned=[&](int b) {
        return vertical ? (b%align)==0
                        : ((b*stride)%align)==0 && ((b*output_stride)%align)==0;
    };
    std::vector<int> bounds;
    bounds.push_back(0);
    for (int k=1;k<strips;++k) {
        const int b=((k*extent)/strips/unit)*unit;
        if (b<=bounds.back() || b>=extent || !aligned(b))
            throw std::logic_error("strip boundary is not cache-line aligned");
        bounds.push_back(b);
    }
    if (!aligned(extent)) throw std::logic_error("strip boundary is not cache-line aligned");
    bounds.push_back(extent);
    for (int b:bounds) {
        RequireStripStartAligned("src",b,src+std::size_t(b)*stride);
        RequireStripStartAligned("low",b,low+std::size_t(b)*output_stride);
        RequireStripStartAligned("high",b,high+std::size_t(b)*output_stride);
    }
    return bounds;
}

#ifndef HYPERCINE_WAVELET_STAGES_ONLY
SessionStageSample SnapshotStages(const hypercine_test::SimdFrontend& meter) {
    SessionStageSample sample;
    sample.convert_ms=meter.conversion_ms;
    sample.wavelet_ms=meter.wavelet_ms;
    sample.quant_ms=meter.host.quant_ms;
    sample.coefficient_hash_ms=meter.host.coefficient_hash_ms;
    sample.entropy_ms=meter.host.entropy_ms;
    sample.framing_ms=meter.host.framing_ms;
    return sample;
}
SessionStageSample StageDelta(const SessionStageSample& before,const SessionStageSample& after) {
    SessionStageSample delta;
    delta.convert_ms=after.convert_ms-before.convert_ms;
    delta.wavelet_ms=after.wavelet_ms-before.wavelet_ms;
    delta.quant_ms=after.quant_ms-before.quant_ms;
    delta.coefficient_hash_ms=after.coefficient_hash_ms-before.coefficient_hash_ms;
    delta.entropy_ms=after.entropy_ms-before.entropy_ms;
    delta.framing_ms=after.framing_ms-before.framing_ms;
    return delta;
}
bool SameSessionFrame(const FilmScan3Frame& a,const FilmScan3Frame& b) {
    return a.sample==b.sample
        && a.coefficient_hash==b.coefficient_hash
        && a.coefficient_fnv64==b.coefficient_fnv64
        && a.tables.quant==b.tables.quant
        && a.tables.scale==b.tables.scale
        && a.state.frame_index==b.state.frame_index
        && a.state.fs_rate_limiter==b.state.fs_rate_limiter
        && a.state.previous_sample_bytes==b.state.previous_sample_bytes
        && a.state.fs_overbitrate==b.state.fs_overbitrate;
}
#endif

void PrintRow(const char* stage,int isa,int w,int h,int workers,int frames,
              std::vector<double> times,double busy_median,double busy_max_median,
              int threads_created,const SessionStageBreakdown* breakdown,const StripSummary* strip) {
    const double avg=std::accumulate(times.begin(),times.end(),0.0)/times.size();
    std::sort(times.begin(),times.end());
    const double median=SortedMedian(times);
    std::cout<<"{\"stage\":\""<<stage<<"\",\"isa\":"<<isa<<",\"width\":"<<w<<",\"height\":"<<h
        <<",\"workers\":"<<workers<<",\"frames\":"<<frames<<",\"warmups\":3,\"avg_ms\":"<<avg
        <<",\"min_ms\":"<<times.front()<<",\"max_ms\":"<<times.back()<<",\"median_ms\":"<<median
        <<",\"p95_ms\":"<<times[(times.size()*95+99)/100-1]<<",\"fps\":"<<1000/avg
        <<",\"megapixels_per_sec\":"<<double(w)*h/(1000*avg)
        <<",\"threads_created\":"<<threads_created
        <<",\"worker_calls\":"<<(3+frames)
        <<",\"worker_busy_ms\":"<<busy_median
        <<",\"worker_busy_avg_ms\":"<<busy_median/workers
        <<",\"worker_busy_max_ms\":"<<busy_max_median
        <<",\"worker_utilization\":"<<busy_median/(workers*median);
    if (breakdown) {
        std::cout<<",\"convert_ms\":"<<breakdown->convert_ms
            <<",\"wavelet_ms\":"<<breakdown->wavelet_ms
            <<",\"quant_ms\":"<<breakdown->quant_ms
            <<",\"coefficient_hash_ms\":"<<breakdown->coefficient_hash_ms
            <<",\"entropy_ms\":"<<breakdown->entropy_ms
            <<",\"framing_ms\":"<<breakdown->framing_ms
            <<",\"stage_total_ms\":"<<breakdown->total_ms
            <<",\"stage_explained_ratio\":"<<breakdown->total_ms/median
            <<",\"identity_checks\":"<<breakdown->identity_checks
            <<",\"first_timed_bytes\":"<<breakdown->first_timed_bytes
            <<",\"first_timed_coefficient_hash\":\""<<Hex64(breakdown->first_timed_coefficient_hash)<<"\"";
    }
    if (strip) {
        std::cout<<",\"strips\":"<<strip->strips<<",\"strip_boundaries\":[";
        for (std::size_t i=0;i<strip->boundaries.size();++i)
            std::cout<<(i==0?"":",")<<strip->boundaries[i];
        std::cout<<"]"
            <<",\"plane_working_set_bytes\":"<<strip->plane_working_set_bytes
            <<",\"strip_working_set_bytes\":"<<strip->max_strip_working_set_bytes
            <<",\"strip_output_hash\":\""<<Hex64(strip->output_hash)<<"\""
            <<",\"strip_reference_match\":1"
            <<",\"strip_canaries_intact\":1";
    }
    std::cout<<",\"peak_process_bytes\":"<<hypercine::bench::PeakResidentBytes()<<"}\n";
}

void MeasureStage(const char* stage,int isa,int w,int h,int workers,int frames,
                  int strips,bool vertical,bool misalign32) {
    StageWorkspace ws(w,h,misalign32?static_cast<int>(kStripMisalignSamples):0);
    ws.CheckAlignment();
    const auto cpu_isa=static_cast<CpuIsa>(isa);
    const int extent=vertical?w:h;
    const int stride=vertical?1:w;
    const int output_stride=vertical?1:w/2;
    const std::vector<int> boundaries=StripBoundaries(extent,strips,vertical,stride,
        output_stride,ws.src(),ws.low(),ws.high());
    const std::vector<int> reference{0,extent};
    const AlignedVector<int16_t> source_original(ws.src(),ws.src()+ws.samples());
    const auto source_unchanged=[&] {
        if (!std::equal(source_original.begin(),source_original.end(),ws.src()))
            throw std::logic_error("wavelet stage modified its source plane");
    };
    const auto run=[&](int begin,int end) {
        HyperCineStatus status;
        if (vertical) {
            status=ForwardVertical26(cpu_isa,ws.src()+begin,end-begin,h,w,
                ws.low()+begin,w,ws.high()+begin,w);
        } else {
            status=ForwardHorizontal26(cpu_isa,ws.src()+std::size_t(begin)*w,w,end-begin,w,
                ws.low()+std::size_t(begin)*(w/2),w/2,ws.high()+std::size_t(begin)*(w/2),w/2);
        }
        if (status!=HYPERCINE_STATUS_SUCCESS) throw std::logic_error("wavelet stage failed");
    };
    const auto run_plan=[&](const std::vector<int>& plan,int worker) {
        for (std::size_t i=0;i+1<plan.size();++i) {
            const int length=plan[i+1]-plan[i];
            const int begin=plan[i]+length*worker/workers;
            const int end=plan[i]+length*(worker+1)/workers;
            if (begin<end) run(begin,end);
        }
    };
    // The 1-strip full-plane result is the reference for every strip variant.
    // It is computed outside all timing on the same ISA and geometry.
    ws.ResetOutput();
    for (int worker=0;worker<workers;++worker) run_plan(reference,worker);
    ws.CheckCanaries();
    source_unchanged();
    const uint64_t reference_hash=ws.OutputHash();

    ws.ResetOutput();
    WorkerPool pool(workers);
    for (int i=0;i<3;++i) pool.Run([&](int worker) { run_plan(boundaries,worker); });
    ws.CheckCanaries();
    source_unchanged();
    if (ws.OutputHash()!=reference_hash)
        throw std::logic_error("strip result differs from the single-strip reference");

    std::vector<double> times;
    std::vector<double> worker_busy;
    std::vector<double> worker_busy_max;
    times.reserve(static_cast<std::size_t>(frames));
    worker_busy.reserve(static_cast<std::size_t>(frames));
    worker_busy_max.reserve(static_cast<std::size_t>(frames));
    for (int i=0;i<frames;++i) {
        const auto start=Clock::now();
        const WorkerPool::WorkerBusy busy=pool.Run([&](int worker) { run_plan(boundaries,worker); });
        times.push_back(std::chrono::duration<double,std::milli>(Clock::now()-start).count());
        worker_busy.push_back(busy.sum_ms);
        worker_busy_max.push_back(busy.max_ms);
        source_unchanged();
    }
    ws.CheckCanaries();
    if (ws.OutputHash()!=reference_hash)
        throw std::logic_error("strip result differs from the single-strip reference");

    StripSummary summary;
    summary.strips=strips;
    summary.boundaries=boundaries;
    summary.plane_working_set_bytes=std::size_t(w)*h*4u;
    for (std::size_t i=0;i+1<boundaries.size();++i) {
        const int length=boundaries[i+1]-boundaries[i];
        const std::size_t working_set=vertical
            ? std::size_t(length)*h*4u
            : std::size_t(length)*w*4u;
        summary.max_strip_working_set_bytes=
            std::max(summary.max_strip_working_set_bytes,working_set);
    }
    summary.output_hash=ws.OutputHash();
    PrintRow(stage,isa,w,h,workers,frames,std::move(times),Median(worker_busy),
             Median(worker_busy_max),pool.threads_created(),nullptr,&summary);
}

class InverseStageWorkspace {
public:
    InverseStageWorkspace(int width,int height,int misalign_samples=0):
        w_(width),h_(height),
        low_store_(std::size_t(width)*height/2,misalign_samples),
        high_store_(std::size_t(width)*height/2,misalign_samples),
        dst_store_(std::size_t(width)*height,misalign_samples),
        low_(low_store_.active()),
        high_(high_store_.active()),
        dst_(dst_store_.active()) {
        uint32_t seed=0x1337beefu;
        for (std::size_t i=0;i<input_samples();++i) {
            seed=seed*1664525u+1013904223u;
            low_[i]=static_cast<int16_t>(int(seed>>16)-32768);
        }
        uint32_t seed_high=0x9e3779b9u;
        for (std::size_t i=0;i<input_samples();++i) {
            seed_high=seed_high*1664525u+1013904223u;
            high_[i]=static_cast<int16_t>(int(seed_high>>16)-32768);
        }
    }
    int16_t* low() const { return low_; }
    int16_t* high() const { return high_; }
    int16_t* dst() const { return dst_; }
    std::size_t input_samples() const { return std::size_t(w_)*h_/2; }
    std::size_t output_samples() const { return std::size_t(w_)*h_; }
    void ResetOutput() {
        std::fill(dst_,dst_+output_samples(),kStripCanary);
    }
    void CheckCanaries() const {
        CheckGuards(low_store_);
        CheckGuards(high_store_);
        CheckGuards(dst_store_);
    }
    void CheckAlignment() const {
        CheckStoreAlignment("low",low_store_);
        CheckStoreAlignment("high",high_store_);
        CheckStoreAlignment("dst",dst_store_);
    }
    uint64_t OutputHash() const {
        return Fnv64Update(14695981039346656037ULL,dst_,
            output_samples()*sizeof(int16_t));
    }
private:
    static void CheckGuards(const StripStore& store) {
        const int16_t* data=store.data();
        for (std::size_t i=0;i<kStripGuardSamples;++i) {
            if (data[i]!=kStripCanary ||
                data[store.size()-kStripGuardSamples+i]!=kStripCanary)
                throw std::logic_error("inverse stage canary changed outside the guarded plane");
        }
    }
    static void CheckStoreAlignment(const char* plane,const StripStore& store) {
        RequireAddressAligned(plane,"guard start",store.data());
        RequireAddressAligned(plane,"active start",store.active());
        RequireAddressAligned(plane,"guard end",
            store.data()+store.size()-kStripGuardSamples);
    }
    int w_;
    int h_;
    StripStore low_store_;
    StripStore high_store_;
    StripStore dst_store_;
    int16_t* low_;
    int16_t* high_;
    int16_t* dst_;
};

std::vector<int> InverseStripBoundaries(int extent,int strips,bool vertical,
                                        int unit_stride,int unit_output_stride,
                                        const int16_t* low,const int16_t* high,
                                        const int16_t* dst) {
    if (strips<1 || extent<strips)
        throw std::logic_error("strip count does not fit the inverse stage extent");
    const int align=static_cast<int>(kStripAlignSamples);
    const int unit=vertical?align:StripUnitAlignment(unit_stride,unit_output_stride);
    if ((extent%unit)!=0)
        throw std::logic_error("strip boundary is not cache-line aligned");
    const auto aligned=[&](int b) {
        return vertical ? (b%align)==0
                        : ((b*unit_stride)%align)==0 &&
                          ((b*unit_output_stride)%align)==0;
    };
    std::vector<int> bounds;
    bounds.push_back(0);
    for (int k=1;k<strips;++k) {
        const int b=((k*extent)/strips/unit)*unit;
        if (b<=bounds.back() || b>=extent || !aligned(b))
            throw std::logic_error("strip boundary is not cache-line aligned");
        bounds.push_back(b);
    }
    if (!aligned(extent))
        throw std::logic_error("strip boundary is not cache-line aligned");
    bounds.push_back(extent);
    for (int b:bounds) {
        RequireStripStartAligned("low",b,low+std::size_t(b)*unit_stride);
        RequireStripStartAligned("high",b,high+std::size_t(b)*unit_stride);
        RequireStripStartAligned("dst",b,dst+std::size_t(b)*unit_output_stride);
    }
    return bounds;
}

void MeasureInverseStage(const char* stage,int isa,int w,int h,int workers,int frames,
                         int strips,bool vertical,bool misalign32) {
    InverseStageWorkspace ws(w,h,misalign32?static_cast<int>(kStripMisalignSamples):0);
    ws.CheckAlignment();
    const auto cpu_isa=static_cast<CpuIsa>(isa);
    const int extent=vertical?w:h;
    const int boundary_input_stride=vertical?1:w/2;
    const int boundary_output_stride=vertical?1:w;
    const int input_stride=vertical?w:w/2;
    const int output_stride=w;
    const int subband_width=w/2;
    const int subband_height=vertical?h/2:h;
    const std::vector<int> boundaries=InverseStripBoundaries(extent,strips,vertical,
        boundary_input_stride,boundary_output_stride,ws.low(),ws.high(),ws.dst());
    const std::vector<int> reference{0,extent};
    const AlignedVector<int16_t> low_original(ws.low(),ws.low()+ws.input_samples());
    const AlignedVector<int16_t> high_original(ws.high(),ws.high()+ws.input_samples());
    const auto inputs_unchanged=[&] {
        if (!std::equal(low_original.begin(),low_original.end(),ws.low()) ||
            !std::equal(high_original.begin(),high_original.end(),ws.high()))
            throw std::logic_error("inverse wavelet stage modified its input planes");
    };
    const auto run=[&](int begin,int end) {
        HyperCineStatus status;
        if (vertical) {
            status=InverseVertical26(cpu_isa,ws.low()+begin,input_stride,
                ws.high()+begin,input_stride,end-begin,subband_height,
                ws.dst()+begin,output_stride);
        } else {
            const std::size_t offset=std::size_t(begin)*input_stride;
            status=InverseHorizontal26(cpu_isa,ws.low()+offset,input_stride,
                ws.high()+offset,input_stride,subband_width,end-begin,
                ws.dst()+std::size_t(begin)*output_stride,output_stride);
        }
        if (status!=HYPERCINE_STATUS_SUCCESS)
            throw std::logic_error("inverse wavelet stage failed");
    };
    const auto run_plan=[&](const std::vector<int>& plan,int worker) {
        for (std::size_t i=0;i+1<plan.size();++i) {
            const int length=plan[i+1]-plan[i];
            const int begin=plan[i]+length*worker/workers;
            const int end=plan[i]+length*(worker+1)/workers;
            if (begin<end) run(begin,end);
        }
    };
    // The 1-strip full-plane result is the reference for every strip variant.
    // It is computed outside all timing on the same ISA and geometry.
    ws.ResetOutput();
    for (int worker=0;worker<workers;++worker) run_plan(reference,worker);
    ws.CheckCanaries();
    inputs_unchanged();
    const uint64_t reference_hash=ws.OutputHash();

    ws.ResetOutput();
    WorkerPool pool(workers);
    for (int i=0;i<3;++i) pool.Run([&](int worker) { run_plan(boundaries,worker); });
    ws.CheckCanaries();
    inputs_unchanged();
    if (ws.OutputHash()!=reference_hash)
        throw std::logic_error("strip result differs from the single-strip reference");

    std::vector<double> times;
    std::vector<double> worker_busy;
    std::vector<double> worker_busy_max;
    times.reserve(static_cast<std::size_t>(frames));
    worker_busy.reserve(static_cast<std::size_t>(frames));
    worker_busy_max.reserve(static_cast<std::size_t>(frames));
    for (int i=0;i<frames;++i) {
        const auto start=Clock::now();
        const WorkerPool::WorkerBusy busy=pool.Run([&](int worker) { run_plan(boundaries,worker); });
        times.push_back(std::chrono::duration<double,std::milli>(Clock::now()-start).count());
        worker_busy.push_back(busy.sum_ms);
        worker_busy_max.push_back(busy.max_ms);
        inputs_unchanged();
    }
    ws.CheckCanaries();
    if (ws.OutputHash()!=reference_hash)
        throw std::logic_error("strip result differs from the single-strip reference");

    StripSummary summary;
    summary.strips=strips;
    summary.boundaries=boundaries;
    summary.plane_working_set_bytes=std::size_t(w)*h*4u;
    for (std::size_t i=0;i+1<boundaries.size();++i) {
        const int length=boundaries[i+1]-boundaries[i];
        const std::size_t working_set=vertical
            ? std::size_t(length)*h*4u
            : std::size_t(length)*w*4u;
        summary.max_strip_working_set_bytes=
            std::max(summary.max_strip_working_set_bytes,working_set);
    }
    summary.output_hash=ws.OutputHash();
    PrintRow(stage,isa,w,h,workers,frames,std::move(times),Median(worker_busy),
             Median(worker_busy_max),pool.threads_created(),nullptr,&summary);
}

#ifndef HYPERCINE_WAVELET_STAGES_ONLY
void MeasureSession(const AlignedVector<uint8_t>& bgra,int isa_index) {
    const auto isa=static_cast<CpuIsa>(isa_index);
    const int frames=16,warmups=3,workers=1,w=1920,h=1080;
    FilmScan3Encoder encoder;
    // Uninstrumented production-default reference. Every session frame is
    // compared after the timed window, so clock overhead stays out of it.
    FilmScan3Encoder reference;
    auto meter=std::make_shared<hypercine_test::SimdFrontend>(isa,true);
    hypercine::standalone::detail::FrontendAccess::Use(encoder,meter);
    WorkerPool pool(workers);
    std::vector<double> times,worker_busy,worker_busy_max;
    std::vector<SessionStageSample> stages;
    times.reserve(frames);worker_busy.reserve(frames);worker_busy_max.reserve(frames);stages.reserve(frames);
    int identity_checks=0;
    std::size_t first_timed_bytes=0;
    uint64_t first_timed_coefficient_hash=0;
    for (int i=0;i<warmups+frames;++i) {
        const bool timed=i>=warmups;
        SessionStageSample before;
        if (timed) before=SnapshotStages(*meter);
        FilmScan3Frame packet;
        const auto start=Clock::now();
        const WorkerPool::WorkerBusy busy=pool.Run([&](int) {
            packet=encoder.Encode(bgra.data(),bgra.size(),1920*4);
        });
        const double elapsed=std::chrono::duration<double,std::milli>(Clock::now()-start).count();
        const auto expected=reference.Encode(bgra.data(),bgra.size(),1920*4);
        if (packet.sample.empty() || !SameSessionFrame(packet,expected))
            throw std::logic_error("instrumented FS3 session differs from the production default");
        ++identity_checks;
        if (timed) {
            times.push_back(elapsed);
            worker_busy.push_back(busy.sum_ms);
            worker_busy_max.push_back(busy.max_ms);
            stages.push_back(StageDelta(before,SnapshotStages(*meter)));
            if (i==warmups) {
                first_timed_bytes=packet.sample.size();
                first_timed_coefficient_hash=packet.coefficient_fnv64[0];
            }
        }
    }
    std::vector<double> convert,wavelet,quant,hash,entropy,framing,total;
    for (const auto& s:stages) {
        convert.push_back(s.convert_ms);
        wavelet.push_back(s.wavelet_ms);
        quant.push_back(s.quant_ms);
        hash.push_back(s.coefficient_hash_ms);
        entropy.push_back(s.entropy_ms);
        framing.push_back(s.framing_ms);
        total.push_back(s.convert_ms+s.wavelet_ms+s.quant_ms+s.coefficient_hash_ms+s.entropy_ms+s.framing_ms);
    }
    SessionStageBreakdown breakdown;
    breakdown.convert_ms=Median(convert);
    breakdown.wavelet_ms=Median(wavelet);
    breakdown.quant_ms=Median(quant);
    breakdown.coefficient_hash_ms=Median(hash);
    breakdown.entropy_ms=Median(entropy);
    breakdown.framing_ms=Median(framing);
    breakdown.total_ms=Median(total);
    breakdown.identity_checks=identity_checks;
    breakdown.first_timed_bytes=first_timed_bytes;
    breakdown.first_timed_coefficient_hash=first_timed_coefficient_hash;
    PrintRow("test_injected_fs3_session",isa_index,w,h,workers,frames,std::move(times),
             Median(worker_busy),Median(worker_busy_max),pool.threads_created(),&breakdown,nullptr);
}
#ifdef HYPERCINE_ENABLE_AVX_SESSIONS
void MeasureExplicitSession(const AlignedVector<uint8_t>& bgra,int isa_index,bool hash) {
    const int frames=16,warmups=3,workers=1;
    const auto policy=isa_index==int(CpuIsa::Avx2) ? WaveletIsa::Avx2 :
                      isa_index==int(CpuIsa::Avx512) ? WaveletIsa::Avx512 : WaveletIsa::Scalar;
    FilmScan3Encoder encoder(FilmScan3Geometry{},policy);
    encoder.SetCoefficientHashing(hash);
    WorkerPool pool(workers);
    std::vector<double> times,worker_busy,worker_busy_max;
    times.reserve(frames);worker_busy.reserve(frames);worker_busy_max.reserve(frames);
    const auto expected=hash ? FilmScan3CoefficientHash::Full
                             : FilmScan3CoefficientHash::DiagnosticOff;
    for (int i=0;i<warmups+frames;++i) {
        const bool timed=i>=warmups;
        FilmScan3Frame packet;
        const auto start=Clock::now();
        const WorkerPool::WorkerBusy busy=pool.Run([&](int) {
            packet=encoder.Encode(bgra.data(),bgra.size(),1920*4);
        });
        const double elapsed=std::chrono::duration<double,std::milli>(Clock::now()-start).count();
        if (packet.sample.empty() || packet.coefficient_hash!=expected)
            throw std::logic_error("explicit FS3 session failed or lost its coefficient diagnostic");
        if (timed) {
            times.push_back(elapsed);
            worker_busy.push_back(busy.sum_ms);
            worker_busy_max.push_back(busy.max_ms);
        }
    }
    PrintRow(hash?"fs3_session_hash_on":"fs3_session_hash_off",isa_index,1920,1080,workers,frames,
             std::move(times),Median(worker_busy),Median(worker_busy_max),pool.threads_created(),
             nullptr,nullptr);
}
#endif // HYPERCINE_ENABLE_AVX_SESSIONS
#endif // !HYPERCINE_WAVELET_STAGES_ONLY
}
int main(int argc,char** argv) { try {
    const int workers=argc>1?std::stoi(argv[1]):1;
    const int strips=argc>2?std::stoi(argv[2]):1;
    if (workers<1 || workers>64 || strips<1 || strips>8) return 2;
    bool misalign32=false;
    for (int i=3;i<argc;++i) {
        if (std::string(argv[i])=="--misalign32") misalign32=true;
        else return 2;
    }
#if defined(_M_IX86) || defined(_M_X64)
    int regs[4]; char brand[49]={};
    for (int i=0;i<3;++i) { __cpuid(regs,static_cast<int>(0x80000002u+i));std::copy_n(reinterpret_cast<char*>(regs),16,brand+16*i); }
    std::cout<<"CPU: "<<brand<<"; logical_threads="<<std::thread::hardware_concurrency()<<'\n';
#endif
    std::cout<<"Worker threads are created once per configuration before warmups; timed calls reuse the persistent pool and include dispatch/wait. Clocks/power OS-managed, affinity unpinned.\n";
    std::cout<<"Stage strips: "<<strips<<" per call along rows (horizontal) or columns (vertical); the benchmark-only allocator requests 64-byte alignment and each actual src/low/high strip and guard start is checked modulo 64; the full-plane output is hashed and compared with the 1-strip reference.\n";
    if (misalign32)
        std::cout<<"Negative control: stage buffers are intentionally offset by 32 bytes; address checks must fail.\n";
    for (auto size:{std::pair<int,int>{1920,1080},{3840,2160}}) {
        const int w=size.first,h=size.second;
        for (auto isa:{CpuIsa::Scalar,CpuIsa::Avx2,CpuIsa::Avx512}) {
            if (!WaveletSimdAvailable(isa)) {
                std::cout << "HW_PENDING ISA=" << int(isa) << '\n';
                continue;
            }
            for (bool inverse : {false,true}) for (bool vertical : {false,true}) {
                const char* stage = inverse ? (vertical ? "inverse_vertical" : "inverse_horizontal")
                                            : (vertical ? "vertical" : "horizontal");
                if (inverse)
                    MeasureInverseStage(stage,int(isa),w,h,workers,31,
                                        strips,vertical,misalign32);
                else
                    MeasureStage(stage,int(isa),w,h,workers,31,
                                 strips,vertical,misalign32);
            }
        }
    }
    // Complete FS3 sessions via explicit opt-in or test injection, separately from
    // isolated stages. Auto never selects an AVX session.
#ifndef HYPERCINE_WAVELET_STAGES_ONLY
    AlignedVector<uint8_t> bgra(1920*1080*4);
    for (std::size_t i=0;i<bgra.size();++i) bgra[i]=static_cast<uint8_t>((i/4+i/(1920*4))%256);
    for (auto isa:{CpuIsa::Scalar,CpuIsa::Avx2,CpuIsa::Avx512}) {
        if (!WaveletSimdAvailable(isa)) continue;
#ifdef HYPERCINE_ENABLE_AVX_SESSIONS
        for (bool hash:{true,false}) MeasureExplicitSession(bgra,int(isa),hash);
#endif
        MeasureSession(bgra,int(isa));
    }
#endif
    return 0;
} catch(const std::exception& e) { std::cerr<<e.what()<<'\n';return 1; } }
