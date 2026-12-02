// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "opencl_frontend.h"
#ifdef __APPLE__
#include <OpenCL/opencl.h>
#else
#define CL_TARGET_OPENCL_VERSION 120
#include <CL/cl.h>
#endif
#include <algorithm>
#include <limits>
#include <new>
#include <stdexcept>
#include <vector>

namespace hypercine { namespace opencl {
namespace {
constexpr size_t kHostLimit = size_t{512} * 1024 * 1024;
template<class T> struct AlignedAllocator {
    using value_type = T;
    AlignedAllocator() noexcept = default;
    template<class U> AlignedAllocator(const AlignedAllocator<U>&) noexcept {}
    T* allocate(size_t n) {
        if(n > std::numeric_limits<size_t>::max()/sizeof(T)) throw std::bad_alloc();
        return static_cast<T*>(::operator new(n*sizeof(T), std::align_val_t{16}));
    }
    void deallocate(T* p, size_t) noexcept { ::operator delete(p, std::align_val_t{16}); }
};
template<class T, class U> bool operator==(const AlignedAllocator<T>&, const AlignedAllocator<U>&) { return true; }
template<class T, class U> bool operator!=(const AlignedAllocator<T>&, const AlignedAllocator<U>&) { return false; }
template<class T> using AlignedVector = std::vector<T, AlignedAllocator<T>>;
size_t padded(size_t n, size_t alignment) {
    if (n > std::numeric_limits<size_t>::max() - (alignment - 1)) throw std::invalid_argument("stride overflow");
    return (n + alignment - 1) / alignment * alignment;
}
void check(cl_int e, const char* what) {
    if (e != CL_SUCCESS) throw std::runtime_error(std::string(what) + " (OpenCL " + std::to_string(e) + ")");
}
size_t mul(size_t a, size_t b) {
    if (b && a > std::numeric_limits<size_t>::max() / b) throw std::invalid_argument("extent overflow");
    return a * b;
}
size_t extent(size_t stride, size_t rows, size_t active) {
    if (stride < active || !rows) throw std::invalid_argument("invalid stride or height");
    const size_t prefix = mul(stride, rows - 1);
    if (active > std::numeric_limits<size_t>::max() - prefix) throw std::invalid_argument("extent overflow");
    return prefix + active;
}
void plane_extent(size_t stride, size_t rows, size_t active) {
    if (extent(stride, rows, active) > size_t(std::numeric_limits<std::ptrdiff_t>::max()) / sizeof(int16_t))
        throw std::invalid_argument("plane pointer extent overflow");
}
std::string device_string(cl_device_id d, cl_device_info key) {
    size_t n = 0; check(clGetDeviceInfo(d, key, 0, nullptr, &n), "device info size");
    std::vector<char> s(n ? n : 1); check(clGetDeviceInfo(d, key, s.size(), s.data(), nullptr), "device info");
    return std::string(s.data());
}
std::string platform_string(cl_platform_id p, cl_platform_info key) {
    size_t n = 0; check(clGetPlatformInfo(p, key, 0, nullptr, &n), "platform info size");
    std::vector<char> s(n ? n : 1); check(clGetPlatformInfo(p, key, s.size(), s.data(), nullptr), "platform info");
    return std::string(s.data());
}
struct Choice { cl_device_id device = nullptr; DeviceInfo info; };
Choice choose(bool gpu_required) {
    cl_uint count = 0;
    cl_int e = clGetPlatformIDs(0, nullptr, &count);
    check(e, "platform enumeration");
    if (!count) throw std::runtime_error("no OpenCL platform");
    std::vector<cl_platform_id> platforms(count); check(clGetPlatformIDs(count, platforms.data(), nullptr), "platform enumeration");
    for (auto p : platforms) {
        cl_uint n = 0; e = clGetDeviceIDs(p, gpu_required ? CL_DEVICE_TYPE_GPU : CL_DEVICE_TYPE_ALL, 0, nullptr, &n);
        if (e == CL_DEVICE_NOT_FOUND) continue;
        check(e, "device enumeration");
        if (!n) continue;
        std::vector<cl_device_id> ds(n); check(clGetDeviceIDs(p, gpu_required ? CL_DEVICE_TYPE_GPU : CL_DEVICE_TYPE_ALL, n, ds.data(), nullptr), "device enumeration");
        for (auto d : ds) {
            cl_bool available = CL_FALSE, compiler = CL_FALSE; cl_device_type type = 0;
            check(clGetDeviceInfo(d, CL_DEVICE_AVAILABLE, sizeof(available), &available, nullptr), "device availability");
            check(clGetDeviceInfo(d, CL_DEVICE_COMPILER_AVAILABLE, sizeof(compiler), &compiler, nullptr), "compiler availability");
            check(clGetDeviceInfo(d, CL_DEVICE_TYPE, sizeof(type), &type, nullptr), "device type");
            if (!available || !compiler || (gpu_required && !(type & CL_DEVICE_TYPE_GPU))) continue;
            Choice c; c.device = d; c.info.available = true; c.info.is_gpu = (type & CL_DEVICE_TYPE_GPU) != 0;
            c.info.device_name = device_string(d, CL_DEVICE_NAME); c.info.driver_version = device_string(d, CL_DRIVER_VERSION);
            c.info.platform_name = platform_string(p, CL_PLATFORM_NAME);
            c.info.device_version = device_string(d, CL_DEVICE_VERSION);
            c.info.opencl_c_version = device_string(d, CL_DEVICE_OPENCL_C_VERSION); return c;
        }
    }
    throw std::runtime_error(gpu_required ? "no available OpenCL GPU with compiler" : "no available OpenCL device with compiler");
}
const char* kSource = R"CLC(
int fd(int v,int d){return v>=0?v/d:-((-v+d-1)/d);}
int sat(int v){return clamp(v,-32768,32767);}
int channel(int r,int g,int b,int rc,int gc,int bc,int off){
 int v=fd((r<<7)*rc,65536); v=sat(v+fd((g<<7)*gc,65536)); v=sat(v+fd((b<<7)*bc,65536));
 uint u=((uint)v*4u)&65535u; v=u<=32767u?(int)u:(int)u-65536; v=sat(v+off); v=sat(v+16383);
 u=(uint)v; uint n=u<16383u?0u:u-16383u; return (int)((n*4u)>>6);
}
__kernel void color(__global const uchar* src,__global short* Y,__global short* Cr,__global short* Cb,int w,int h,int stride,int ystride,int cstride){
 int x=(int)get_global_id(0),y=(int)get_global_id(1); if(x>=w||y>=h)return;
 int p=(h-1-y)*stride+x*4; int b=src[p],g=src[p+1],r=src[p+2];
 Y[y*ystride+x]=(short)channel(r,g,b,1499,5029,507,1024);
 if(!(x&1)){int i=y*cstride+x/2; Cr[i]=(short)channel(r,g,b,3596,-3268,-327,8192); Cb[i]=(short)channel(r,g,b,-827,-2768,3596,8192);}
}
__kernel void wave(__global const short* src,__global short* lo,__global short* hi,int w,int h,int vertical,int istride,int ostride){
 int x=(int)get_global_id(0),y=(int)get_global_id(1); int n=vertical?h:w; int c=vertical?y:x;
 if(x>=(vertical?w:w/2)||y>=(vertical?h/2:h)) return;
 int base=vertical?x:y*istride; int step=vertical?istride:1; int a=c*2;
 int s0=src[base+a*step],s1=src[base+(a+1)*step]; int p;
 if(c==0) p=fd(5*src[base]-11*src[base+step]+4*src[base+2*step]+4*src[base+3*step]-src[base+4*step]-src[base+5*step]+4,8);
 else if(c<n/2-1) p=fd(-src[base+(a-2)*step]-src[base+(a-1)*step]+src[base+(a+2)*step]+src[base+(a+3)*step]+4,8)+s0-s1;
 else p=fd(11*s0-5*s1-4*src[base+(a-1)*step]-4*src[base+(a-2)*step]+src[base+(a-3)*step]+src[base+(a-4)*step]+4,8);
 int i=y*ostride+x; lo[i]=(short)sat(s0+s1); hi[i]=(short)sat(p);
}
)CLC";
struct Buffer {
    cl_mem v = nullptr;
    ~Buffer(){if(v) clReleaseMemObject(v);}
    Buffer() = default; Buffer(const Buffer&) = delete; Buffer& operator=(const Buffer&) = delete;
};
struct Staging {
    AlignedVector<uint8_t> bytes;
    AlignedVector<int16_t> first, second, third;
};
struct Kernel {
    cl_kernel v = nullptr;
    ~Kernel(){if(v) clReleaseKernel(v);}
};
void arg(cl_kernel k, cl_uint i, size_t n, const void* v) { check(clSetKernelArg(k,i,n,v), "kernel argument"); }
void copy_out(const AlignedVector<int16_t>& src, int16_t* out, int stride, int width, int height, int source_stride) {
    for (int row=0; row<height; ++row) std::copy_n(src.data()+size_t(row)*size_t(source_stride), width, out+size_t(row)*size_t(stride));
}
}
struct OpenCLFrontend::Impl {
    DeviceInfo info; cl_context context = nullptr; cl_command_queue queue = nullptr; cl_program program = nullptr;
    size_t limit = 0; uint64_t dispatches = 0, successful_reads = 0, injected_failures = 0;
    bool is_poisoned = false, fail_final_read = false;
    std::unique_ptr<Staging> staging;
    ~Impl(){if(queue) clFinish(queue); if(program) clReleaseProgram(program); if(queue) clReleaseCommandQueue(queue); if(context) clReleaseContext(context);}
    void ensure_healthy() const { if(is_poisoned) throw std::runtime_error("OpenCL frontend is poisoned after read failure"); }
    explicit Impl(bool gpu_required) {
        try {
            Choice c = choose(gpu_required); info = c.info; cl_int e;
            cl_ulong max_alloc=0, global=0;
            check(clGetDeviceInfo(c.device, CL_DEVICE_MAX_MEM_ALLOC_SIZE, sizeof(max_alloc), &max_alloc, nullptr), "max allocation");
            check(clGetDeviceInfo(c.device, CL_DEVICE_GLOBAL_MEM_SIZE, sizeof(global), &global, nullptr), "global memory");
            limit = size_t(std::min<cl_ulong>(std::min(max_alloc, global/4), kHostLimit));
            if (!limit) throw std::runtime_error("OpenCL device has no usable memory budget");
            context=clCreateContext(nullptr,1,&c.device,nullptr,nullptr,&e); check(e,"create context");
            queue=clCreateCommandQueue(context,c.device,0,&e); check(e,"create queue");
            program=clCreateProgramWithSource(context,1,&kSource,nullptr,&e); check(e,"create program");
            e=clBuildProgram(program,1,&c.device,"-cl-std=CL1.2",nullptr,nullptr);
            if(e!=CL_SUCCESS) throw std::runtime_error("OpenCL 1.2 kernel compilation failed ("+std::to_string(e)+")");
        } catch (...) { if(program)clReleaseProgram(program); if(queue)clReleaseCommandQueue(queue); if(context)clReleaseContext(context); program=nullptr;queue=nullptr;context=nullptr;throw; }
    }
    void budget(size_t n) const { if (!n || n > limit || n > size_t(std::numeric_limits<int>::max())) throw std::invalid_argument("OpenCL buffer exceeds bounded device budget"); }
    void buffer(Buffer& b, cl_mem_flags flags, size_t n, void* ptr = nullptr) {
        budget(n);
        cl_int e; b.v = clCreateBuffer(context, flags, n, ptr, &e); check(e,"create buffer");
    }
    void run(cl_kernel k, size_t x, size_t y) {
        const size_t global[2]={x,y}; check(clEnqueueNDRangeKernel(queue,k,2,nullptr,global,nullptr,0,nullptr,nullptr),"enqueue kernel"); ++dispatches;
    }
    void read(cl_mem m, size_t n, void* p, bool final) {
        cl_int e;
        if (final && fail_final_read) {
            fail_final_read = false;
            ++injected_failures;
            // Emulate an unsuccessful enqueue, without submitting this read.
            e = CL_OUT_OF_RESOURCES;
        } else {
            e = clEnqueueReadBuffer(queue,m,CL_TRUE,0,n,p,0,nullptr,nullptr);
        }
        if(e != CL_SUCCESS) {
            // Preserve staging and refuse reuse after a real read failure.
            is_poisoned = true;
            check(e,"read buffer");
        }
        ++successful_reads;
    }
};
DeviceInfo DiscoverDevice(bool gpu_required) { try{return choose(gpu_required).info;}catch(const std::exception& e){DeviceInfo i;i.notes=e.what();return i;} }
OpenCLFrontend::OpenCLFrontend(bool gpu_required):impl_(new Impl(gpu_required)){}
OpenCLFrontend::~OpenCLFrontend()=default;
const DeviceInfo& OpenCLFrontend::info() const noexcept{return impl_->info;}
uint64_t OpenCLFrontend::dispatch_count() const noexcept{return impl_->dispatches;}
void OpenCLFrontend::fail_next_final_read_for_testing(){impl_->ensure_healthy();impl_->fail_final_read=true;}
uint64_t OpenCLFrontend::successful_read_count() const noexcept{return impl_->successful_reads;}
uint64_t OpenCLFrontend::injected_failure_count() const noexcept{return impl_->injected_failures;}
bool OpenCLFrontend::poisoned() const noexcept{return impl_->is_poisoned;}
void OpenCLFrontend::ConvertBgra(const uint8_t* data, size_t bytes, int w, int h, size_t stride, int16_t* y, int ys, int16_t* cr, int16_t* cb, int cs) {
    impl_->ensure_healthy();
    if(!data||!y||!cr||!cb||w<2||(w&1)||h<1||ys<w||cs<w/2) throw std::invalid_argument("invalid color geometry, pointers or strides");
    size_t input=extent(stride,size_t(h),mul(size_t(w),4));
    if(input>bytes||input>size_t(std::numeric_limits<std::ptrdiff_t>::max())||input>size_t(std::numeric_limits<int>::max())||stride>size_t(std::numeric_limits<int>::max())) throw std::invalid_argument("invalid source extent");
    plane_extent(size_t(ys),size_t(h),size_t(w)); plane_extent(size_t(cs),size_t(h),size_t(w/2));
    size_t is=padded(mul(size_t(w),4),16), yst=padded(size_t(w),8), cst=padded(size_t(w/2),8);
    size_t ibytes=mul(is,size_t(h)), ybytes=mul(mul(yst,size_t(h)),sizeof(int16_t)), cbytes=mul(mul(cst,size_t(h)),sizeof(int16_t));
    impl_->budget(ibytes);impl_->budget(ybytes);impl_->budget(cbytes);
    if(ibytes > kHostLimit-ybytes || cbytes > (kHostLimit-ibytes-ybytes)/2) throw std::invalid_argument("total memory budget exceeded");
    impl_->staging.reset(new Staging);
    auto& vin=impl_->staging->bytes; auto& vy=impl_->staging->first; auto& vr=impl_->staging->second; auto& vb=impl_->staging->third;
    vin.resize(ibytes); vy.resize(ybytes/2); vr.resize(cbytes/2); vb.resize(cbytes/2);
    for(int row=0;row<h;++row) std::copy_n(data+size_t(row)*stride,size_t(w)*4,vin.data()+size_t(row)*is);
    Buffer a,b,c,d; impl_->buffer(a,CL_MEM_READ_ONLY|CL_MEM_COPY_HOST_PTR,ibytes,vin.data()); impl_->buffer(b,CL_MEM_READ_WRITE|CL_MEM_COPY_HOST_PTR,ybytes,vy.data()); impl_->buffer(c,CL_MEM_READ_WRITE|CL_MEM_COPY_HOST_PTR,cbytes,vr.data()); impl_->buffer(d,CL_MEM_READ_WRITE|CL_MEM_COPY_HOST_PTR,cbytes,vb.data());
    cl_int e; Kernel k; k.v=clCreateKernel(impl_->program,"color",&e);check(e,"create color kernel"); int st=int(is), ypitch=int(yst), cpitch=int(cst);
    arg(k.v,0,sizeof(a.v),&a.v);arg(k.v,1,sizeof(b.v),&b.v);arg(k.v,2,sizeof(c.v),&c.v);arg(k.v,3,sizeof(d.v),&d.v);arg(k.v,4,sizeof(w),&w);arg(k.v,5,sizeof(h),&h);arg(k.v,6,sizeof(st),&st);arg(k.v,7,sizeof(ypitch),&ypitch);arg(k.v,8,sizeof(cpitch),&cpitch);
    impl_->run(k.v,size_t(w),size_t(h)); impl_->read(b.v,ybytes,vy.data(),false);impl_->read(c.v,cbytes,vr.data(),false);impl_->read(d.v,cbytes,vb.data(),true);
    copy_out(vy,y,ys,w,h,ypitch);copy_out(vr,cr,cs,w/2,h,cpitch);copy_out(vb,cb,cs,w/2,h,cpitch);
    impl_->staging.reset();
}
void OpenCLFrontend::ForwardHorizontal26(const int16_t* src, int w, int h, int ss, int16_t* low, int ls, int16_t* high, int hs) {
    impl_->ensure_healthy();
    if(!src||!low||!high||w<6||(w&1)||h<1||ss<w||ls<w/2||hs<w/2) throw std::invalid_argument("invalid horizontal geometry, pointers or strides");
    plane_extent(size_t(ss),size_t(h),size_t(w)); plane_extent(size_t(ls),size_t(h),size_t(w/2)); plane_extent(size_t(hs),size_t(h),size_t(w/2));
    size_t ip=padded(size_t(w),8), op=padded(size_t(w/2),8);
    size_t inbytes=mul(mul(ip,size_t(h)),sizeof(int16_t)), outbytes=mul(mul(op,size_t(h)),sizeof(int16_t));
    impl_->budget(inbytes);impl_->budget(outbytes);if(outbytes>(kHostLimit-inbytes)/2) throw std::invalid_argument("total memory budget exceeded");
    impl_->staging.reset(new Staging);
    auto& input=impl_->staging->first; auto& l=impl_->staging->second; auto& r=impl_->staging->third;
    input.resize(inbytes/2); l.resize(outbytes/2); r.resize(outbytes/2);
    for(int row=0;row<h;++row) std::copy_n(src+size_t(row)*size_t(ss),w,input.data()+size_t(row)*ip);
    Buffer a,b,c;impl_->buffer(a,CL_MEM_READ_ONLY|CL_MEM_COPY_HOST_PTR,inbytes,input.data());impl_->buffer(b,CL_MEM_READ_WRITE|CL_MEM_COPY_HOST_PTR,outbytes,l.data());impl_->buffer(c,CL_MEM_READ_WRITE|CL_MEM_COPY_HOST_PTR,outbytes,r.data());
    cl_int e;Kernel k;k.v=clCreateKernel(impl_->program,"wave",&e);check(e,"create wavelet kernel");int vertical=0, istride=int(ip), ostride=int(op);
    arg(k.v,0,sizeof(a.v),&a.v);arg(k.v,1,sizeof(b.v),&b.v);arg(k.v,2,sizeof(c.v),&c.v);arg(k.v,3,sizeof(w),&w);arg(k.v,4,sizeof(h),&h);arg(k.v,5,sizeof(vertical),&vertical);arg(k.v,6,sizeof(istride),&istride);arg(k.v,7,sizeof(ostride),&ostride);
    impl_->run(k.v,size_t(w/2),size_t(h));impl_->read(b.v,outbytes,l.data(),false);impl_->read(c.v,outbytes,r.data(),true);
    copy_out(l,low,ls,w/2,h,ostride);copy_out(r,high,hs,w/2,h,ostride);
    impl_->staging.reset();
}
void OpenCLFrontend::ForwardVertical26(const int16_t* src, int w, int h, int ss, int16_t* low, int ls, int16_t* high, int hs) {
    impl_->ensure_healthy();
    if(!src||!low||!high||w<1||h<6||(h&1)||ss<w||ls<w||hs<w) throw std::invalid_argument("invalid vertical geometry, pointers or strides");
    plane_extent(size_t(ss),size_t(h),size_t(w)); plane_extent(size_t(ls),size_t(h/2),size_t(w)); plane_extent(size_t(hs),size_t(h/2),size_t(w));
    size_t pitch=padded(size_t(w),8); size_t inbytes=mul(mul(pitch,size_t(h)),sizeof(int16_t)),outbytes=inbytes/2;
    impl_->budget(inbytes);impl_->budget(outbytes);if(outbytes>(kHostLimit-inbytes)/2) throw std::invalid_argument("total memory budget exceeded");
    impl_->staging.reset(new Staging);
    auto& input=impl_->staging->first; auto& l=impl_->staging->second; auto& r=impl_->staging->third;
    input.resize(inbytes/2); l.resize(outbytes/2); r.resize(outbytes/2);
    for(int row=0;row<h;++row) std::copy_n(src+size_t(row)*size_t(ss),w,input.data()+size_t(row)*pitch);
    Buffer a,b,c;impl_->buffer(a,CL_MEM_READ_ONLY|CL_MEM_COPY_HOST_PTR,inbytes,input.data());impl_->buffer(b,CL_MEM_READ_WRITE|CL_MEM_COPY_HOST_PTR,outbytes,l.data());impl_->buffer(c,CL_MEM_READ_WRITE|CL_MEM_COPY_HOST_PTR,outbytes,r.data());
    cl_int e;Kernel k;k.v=clCreateKernel(impl_->program,"wave",&e);check(e,"create wavelet kernel");int vertical=1, istride=int(pitch), ostride=int(pitch);
    arg(k.v,0,sizeof(a.v),&a.v);arg(k.v,1,sizeof(b.v),&b.v);arg(k.v,2,sizeof(c.v),&c.v);arg(k.v,3,sizeof(w),&w);arg(k.v,4,sizeof(h),&h);arg(k.v,5,sizeof(vertical),&vertical);arg(k.v,6,sizeof(istride),&istride);arg(k.v,7,sizeof(ostride),&ostride);
    impl_->run(k.v,size_t(w),size_t(h/2));impl_->read(b.v,outbytes,l.data(),false);impl_->read(c.v,outbytes,r.data(),true);
    copy_out(l,low,ls,w,h/2,ostride);copy_out(r,high,hs,w,h/2,ostride);
    impl_->staging.reset();
}
}}
