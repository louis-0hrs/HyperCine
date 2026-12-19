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
    const double busy_median=Median(worker_busy);
    const double busy_max_median=Median(worker_busy_max);
    std::sort(times.begin(),times.end());
    const double avg=std::accumulate(times.begin(),times.end(),0.0)/times.size();
    const double median=times[times.size()/2];
    std::cout<<"{\"stage\":\""<<stage<<"\",\"isa\":"<<isa<<",\"width\":"<<w<<",\"height\":"<<h
        <<",\"workers\":"<<workers<<",\"frames\":"<<frames<<",\"warmups\":3,\"avg_ms\":"<<avg
        <<",\"min_ms\":"<<times.front()<<",\"max_ms\":"<<times.back()<<",\"median_ms\":"<<median
        <<",\"p95_ms\":"<<times[(times.size()*95+99)/100-1]<<",\"fps\":"<<1000/avg
        <<",\"megapixels_per_sec\":"<<double(w)*h/(1000*avg)
        <<",\"threads_created\":"<<pool.threads_created()
        <<",\"worker_calls\":"<<(3+frames)
        <<",\"worker_busy_ms\":"<<busy_median
        <<",\"worker_busy_avg_ms\":"<<busy_median/workers
        <<",\"worker_busy_max_ms\":"<<busy_max_median
        <<",\"worker_utilization\":"<<busy_median/(workers*median)
        <<",\"peak_process_bytes\":"<<hypercine::bench::PeakResidentBytes()<<"}\n";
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
        FilmScan3Encoder encoder;
        if (isa!=CpuIsa::Scalar) hypercine::standalone::detail::FrontendAccess::Use(encoder,
            std::make_shared<hypercine_test::SimdFrontend>(isa));
        Measure("test_injected_fs3_session",int(isa),1920,1080,1,16,[&](int) {
            const auto packet=encoder.Encode(bgra.data(),bgra.size(),1920*4);
            if (packet.sample.empty()) std::terminate();
        });
    }
    return 0;
} catch(const std::exception& e) { std::cerr<<e.what()<<'\n';return 1; } }
