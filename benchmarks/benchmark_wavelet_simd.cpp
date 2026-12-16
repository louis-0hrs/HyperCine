// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "cpu/wavelet_simd.h"
#include "hypercine/filmscan3.h"
#include "bench_host.h"
#include <algorithm>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <functional>
#include <iostream>
#include <mutex>
#include <numeric>
#include <string>
#include <thread>
#include <utility>
#include <vector>
#include "../tests/wavelet_simd_frontend.h"
#ifdef _WIN32
#include <intrin.h>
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

double Median(std::vector<double> values) {
    std::sort(values.begin(),values.end());
    return values[values.size()/2];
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

std::string Hex64(uint64_t value) {
    std::string out(16,'0');
    static const char digits[]="0123456789abcdef";
    for (int i=15;i>=0;--i) { out[static_cast<std::size_t>(i)]=digits[value&0xfu]; value>>=4; }
    return out;
}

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

void PrintRow(const char* stage,int isa,int w,int h,int workers,int frames,
              std::vector<double> times,double busy_median,double busy_max_median,
              int threads_created,const SessionStageBreakdown* breakdown) {
    const double avg=std::accumulate(times.begin(),times.end(),0.0)/times.size();
    std::sort(times.begin(),times.end());
    const double median=times[times.size()/2];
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
    std::cout<<",\"peak_process_bytes\":"<<hypercine::bench::PeakResidentBytes()<<"}\n";
}

template<class F> void Measure(const char* stage,int isa,int w,int h,int workers,int frames,F work) {
    WorkerPool pool(workers);
    for (int i=0;i<3;++i) pool.Run(work);
    std::vector<double> times;
    std::vector<double> worker_busy;
    std::vector<double> worker_busy_max;
    times.reserve(static_cast<std::size_t>(frames));
    worker_busy.reserve(static_cast<std::size_t>(frames));
    worker_busy_max.reserve(static_cast<std::size_t>(frames));
    for (int i=0;i<frames;++i) {
        const auto start=Clock::now();
        const WorkerPool::WorkerBusy busy=pool.Run(work);
        times.push_back(std::chrono::duration<double,std::milli>(Clock::now()-start).count());
        worker_busy.push_back(busy.sum_ms);
        worker_busy_max.push_back(busy.max_ms);
    }
    PrintRow(stage,isa,w,h,workers,frames,std::move(times),Median(worker_busy),
             Median(worker_busy_max),pool.threads_created(),nullptr);
}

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
             Median(worker_busy),Median(worker_busy_max),pool.threads_created(),&breakdown);
}
}
int main(int argc,char** argv) { try {
    const int workers=argc>1?std::stoi(argv[1]):1;
    if (workers<1 || workers>64) return 2;
#ifdef _WIN32
    int regs[4]; char brand[49]={};
    for (int i=0;i<3;++i) { __cpuid(regs,static_cast<int>(0x80000002u+i));std::copy_n(reinterpret_cast<char*>(regs),16,brand+16*i); }
    std::cout<<"CPU: "<<brand<<"; logical_threads="<<std::thread::hardware_concurrency()<<'\n';
#endif
    std::cout<<"Worker threads are created once per configuration before warmups; timed calls reuse the persistent pool and include dispatch/wait. Clocks/power OS-managed, affinity unpinned.\n";
    for (auto size:{std::pair<int,int>{1920,1080},{3840,2160}}) {
        const int w=size.first,h=size.second;
        AlignedVector<int16_t> src(std::size_t(w)*h),low(std::size_t(w)*h),high(low.size());
        uint32_t seed=0x1337beefu;
        for (auto& v:src) { seed=seed*1664525u+1013904223u;v=static_cast<int16_t>(int(seed>>16)-32768); }
        for (auto isa:{CpuIsa::Scalar,CpuIsa::Avx2,CpuIsa::Avx512}) {
            if (!WaveletSimdAvailable(isa)) continue;
            for (bool vertical:{false,true}) Measure(vertical?"vertical":"horizontal",int(isa),w,h,workers,31,[&](int worker) {
                HyperCineStatus status;
                if (vertical) {
                    const int begin=w*worker/workers,end=w*(worker+1)/workers;
                    status=ForwardVertical26(isa,src.data()+begin,end-begin,h,w,low.data()+begin,w,high.data()+begin,w);
                } else {
                    const int begin=h*worker/workers,end=h*(worker+1)/workers;
                    status=ForwardHorizontal26(isa,src.data()+std::size_t(begin)*w,w,end-begin,w,
                        low.data()+std::size_t(begin)*w/2,w/2,high.data()+std::size_t(begin)*w/2,w/2);
                }
                if (status!=HYPERCINE_STATUS_SUCCESS) std::terminate();
            });
        }
    }
    // Complete FS3 sessions via test-only frontend injection, separately from
    // isolated stages. Production dispatch remains scalar.
    AlignedVector<uint8_t> bgra(1920*1080*4);
    for (std::size_t i=0;i<bgra.size();++i) bgra[i]=static_cast<uint8_t>((i/4+i/(1920*4))%256);
    for (auto isa:{CpuIsa::Scalar,CpuIsa::Avx2,CpuIsa::Avx512}) {
        if (!WaveletSimdAvailable(isa)) continue;
        MeasureSession(bgra,int(isa));
    }
    return 0;
} catch(const std::exception& e) { std::cerr<<e.what()<<'\n';return 1; } }
