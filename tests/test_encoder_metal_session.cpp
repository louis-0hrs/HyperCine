// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "../src/core/encoder_backend_selection.h"
#include "../src/core/filmscan3_memory.h"
#include "metal_audit.h"
#include <algorithm>
#include <array>
#include <fstream>
#include <future>
#include <iostream>
#include <set>
#include <string>
#include <utility>
using namespace hypercine::standalone;
using namespace hypercine::standalone::detail;
using hypercine::EncodingQuality;
namespace {
void Require(bool value, const char* message) {
    if (!value) throw std::runtime_error(message);
}
EncoderSessionConfig Config(int w, int h, bool hashes = true) {
    EncoderSessionConfig c;
    c.width=w; c.height=h; c.backend=SessionBackend::Metal;
    c.input_stride_bytes=static_cast<std::size_t>(w)*4+64;
    c.input_bytes=c.input_stride_bytes*h;
    c.max_sample_bytes=8u*static_cast<std::size_t>(w)*h+16384u;
    c.diagnostic=hashes ? DiagnosticMode::CoefficientFnv64 : DiagnosticMode::None;
    return c;
}
void Fill(AlignedVector<uint8_t>& input, const EncoderSessionConfig& c, unsigned f) {
    for (int y=0;y<c.height;++y) for (int x=0;x<c.width;++x) {
        auto* p=input.data()+y*static_cast<std::size_t>(c.input_stride_bytes)+4*x;
        p[0]=static_cast<uint8_t>(x+f*17); p[1]=static_cast<uint8_t>(y+f*31);
        p[2]=static_cast<uint8_t>((x^y)+f*7); p[3]=255;
    }
}
void EqualState(const FilmScan3State& a, const FilmScan3State& b) {
    Require(a.frame_index==b.frame_index && a.fs_rate_limiter==b.fs_rate_limiter &&
            a.previous_sample_bytes==b.previous_sample_bytes && a.fs_overbitrate==b.fs_overbitrate,
            "unified Metal session rate/frame state differs");
}
void Equal(const FilmScan3Frame& a, const FilmScan3Frame& b, bool hashes) {
    Require(!a.sample.empty() && a.sample==b.sample, "unified Metal session packet differs from scalar");
    Require(a.tables.quant==b.tables.quant && a.tables.scale==b.tables.scale,
            "unified Metal session tables differ");
    EqualState(a.state,b.state);
    if (hashes) Require(FilmScan3FullCoefficientHashesEqual(a,b), "30 coefficient hashes differ");
    else Require(a.coefficient_hash==FilmScan3CoefficientHash::DiagnosticOff &&
                 b.coefficient_hash==FilmScan3CoefficientHash::Full,
                 "opposite diagnostic session policy lost");
}
void Dispatch(const MetalTiming& before, const MetalTiming& after) {
    Require(after.color_dispatches>before.color_dispatches &&
            after.wavelet_dispatches>before.wavelet_dispatches &&
            after.command_buffers>before.command_buffers && after.waits>before.waits,
            "unified session did not execute real Metal work");
}
void Dump(const std::string& root, int w, int h, const char* backend,
          const std::vector<uint8_t>& packet) {
    if (root.empty()) return;
    const auto name=root+"/"+std::to_string(w)+"x"+std::to_string(h)+"_"+backend+".cfhd";
    std::ofstream out(name,std::ios::binary);
    out.write(reinterpret_cast<const char*>(packet.data()),static_cast<std::streamsize>(packet.size()));
    Require(static_cast<bool>(out), "packet dump failed");
}
void Run(int w, int h, unsigned frames, bool hashes, EncoderDevice device,
         std::shared_future<void> start, const std::string& dump,
         std::promise<void>* prepared = nullptr) {
    auto c=Config(w,h,hashes);
    EncoderSession session(c,device);
    const auto& selection=session.selection();
    const auto frontend=selection.frontend; // Value snapshot, independent of later selection state.
    Require(selection.effective.effective_backend==SessionBackend::Metal &&
            selection.fallback==ScalarFallbackReason::None &&
            selection.frontend->Backend()==FrontendBackend::Metal,
            "Metal-required unified session silently fell back");
    Require(session.geometry().sample_capacity_bytes==c.max_sample_bytes,
            "Metal session lost sample capacity");
    FilmScan3Encoder scalar({w,h,static_cast<std::size_t>(c.max_sample_bytes)},WaveletIsa::Scalar);
    AlignedVector<uint8_t> input(static_cast<std::size_t>(c.input_bytes),0xa5);
    // Both caller-owned objects may change after construction; session policy may not.
    device.metal_available=false;
    c.backend=SessionBackend::CpuScalar;
    if (prepared) prepared->set_value();
    if (start.valid()) start.wait();
    std::set<std::vector<uint8_t>> packets;
    std::set<uint64_t> inputs;
    for (unsigned f=0;f<frames;++f) {
        Fill(input,c,f);
        uint64_t input_hash=14695981039346656037ull;
        for (auto byte : input) { input_hash^=byte; input_hash*=1099511628211ull; }
        inputs.insert(input_hash);
        auto before=ReadMetalTiming(*selection.frontend);
        bool refused=false;
        try { (void)session.Encode(input.data(),input.size(),c.input_stride_bytes-16); }
        catch (const std::invalid_argument&) { refused=true; }
        Require(refused,"bound Metal storage bypassed");
        const auto untouched=ReadMetalTiming(*selection.frontend);
        Require(untouched.command_buffers==before.command_buffers,"invalid input reached GPU");
        if (f==frames/2) {
            FailNextMetalCompletion(*selection.frontend);
            bool failed=false;
            try { (void)session.Encode(input.data(),input.size(),c.input_stride_bytes); }
            catch (const std::runtime_error&) { failed=true; }
            Require(failed,"injected Metal completion failure ignored");
            Dispatch(before,ReadMetalTiming(*selection.frontend));
            before=ReadMetalTiming(*selection.frontend);
            Require(selection.frontend->Backend()==FrontendBackend::Metal &&
                    selection.fallback==ScalarFallbackReason::None,"failed frame switched backend");
        }
        const auto actual=session.Encode(input.data(),input.size(),c.input_stride_bytes);
        const auto expected=scalar.Encode(input.data(),input.size(),c.input_stride_bytes);
        Equal(actual,expected,hashes);
        Dispatch(before,ReadMetalTiming(*selection.frontend));
        packets.insert(actual.sample);
        if (f==0) { Dump(dump,w,h,"metal",actual.sample); Dump(dump,w,h,"cpu",expected.sample); }
    }
    Require(packets.size()==frames && inputs.size()==frames,"sequence did not contain distinct inputs/packets");
    session.Reset(); scalar.Reset();
    Equal(session.Encode(input.data(),input.size(),c.input_stride_bytes),
          scalar.Encode(input.data(),input.size(),c.input_stride_bytes),hashes);
    Require(session.selection().frontend==frontend &&
            session.config().backend==SessionBackend::Metal &&
            session.config().diagnostic==(hashes ? DiagnosticMode::CoefficientFnv64 : DiagnosticMode::None),
            "Reset or caller mutation changed session policy");
    std::cout << "PASS unified Metal " << w << 'x' << h << " frames=" << frames
              << " hashes=" << hashes << " full-packet/state/tables, dispatch, rollback, Reset\n";
}
// Same deterministic active codes as the native CPU/CUDA packet tests. Use
// separate, out-of-range padding for each channel and vary pitches mid-session.
Planes NativeInput(int w, int h, int frame, bool padded) {
    Planes planes{Plane(w,h),Plane(w/2,h),Plane(w/2,h)};
    for (int c=0;c<3;++c) {
        auto& p=planes[c];
        // UHD luma already fills the plane budget. Both chroma pitches
        // still change independently on the second and third frames.
        if (padded && (c!=0 || w!=3840 || h!=2160)) p.stride+=8*(c+1+frame);
        p.pixels.assign(static_cast<std::size_t>(p.stride)*h,static_cast<int16_t>(-100-c));
        for (int y=0;y<h;++y) for (int x=0;x<p.width;++x)
            p.pixels[static_cast<std::size_t>(y)*p.stride+x]=
                static_cast<int16_t>((x*13+y*7+(x*y)%257+c*131+frame*97)%1025);
    }
    planes[0].pixels.front()=1024;
    planes[2].pixels.front()=0;
    return planes;
}
void EqualActive(const Plane& actual, const Plane& expected) {
    Require(actual.width==expected.width && actual.height==expected.height &&
            actual.stride>=actual.width && actual.pixels.size()>=
                static_cast<std::size_t>(actual.stride)*actual.height,"invalid Metal audit surface");
    for (int y=0;y<actual.height;++y) {
        const auto* row=actual.pixels.data()+static_cast<std::size_t>(y)*actual.stride;
        Require(std::equal(row,row+actual.width,
                           expected.pixels.data()+static_cast<std::size_t>(y)*expected.stride),
                "native Metal active plane or band differs from scalar");
    }
}
void NativeDispatch(const MetalTiming& before, const MetalTiming& after, int w, int h) {
    Require(after.color_dispatches==before.color_dispatches &&
            after.wavelet_dispatches==before.wavelet_dispatches+27 &&
            after.command_buffers==before.command_buffers+1 && after.waits==before.waits+1 &&
            after.upload_copies==before.upload_copies+3 &&
            after.uploaded_bytes==before.uploaded_bytes+4u*w*h &&
            after.overlapped_upload_copies==0,"native Metal dispatch or active upload count");
    Require(after.buffer_allocations==41 && after.workspace_generation==1 &&
            after.peak_buffer_bytes==ModelFilmScan3Workspace(w,h).resident_bytes-4u*w*h,
            "native Metal workspace inventory or reuse");
}
void RejectNativeInputs(Frontend& frontend, FilmScan3Encoder& gpu, const Planes& input) {
    const auto state=gpu.state();
    const auto before=ReadMetalTiming(frontend);
    const bool uhd=input[0].width==3840 && input[0].height==2160;
    for (int i=0;i<(uhd ? 6 : 5);++i) {
        auto bad=input;
        if (i==0) --bad[1].width;
        if (i==1) ++bad[2].stride;
        if (i==2) bad[0].pixels.pop_back();
        if (i==3) bad[1].pixels.front()=-1;
        if (i==4) bad[2].pixels.front()=1025;
        if (i==5) {
            // Complete, aligned and in range, but one 16-byte group too
            // wide per row for the 3840 * 2160 element storage limit.
            auto& y=bad[0];
            y.stride+=8;
            y.pixels.assign(static_cast<std::size_t>(y.stride)*y.height,512);
        }
        for (bool direct : {true,false}) {
            bool refused=false;
            try {
                if (direct) (void)frontend.TransformPlanes(bad,true);
                else (void)gpu.Encode(bad);
            } catch (const std::invalid_argument&) { refused=true; }
            Require(refused,"invalid native Metal input accepted");
        }
    }
    const auto after=ReadMetalTiming(frontend);
    Require(after.buffer_allocations==before.buffer_allocations &&
            after.upload_copies==before.upload_copies && after.command_buffers==before.command_buffers &&
            after.wavelet_dispatches==before.wavelet_dispatches && after.color_dispatches==before.color_dispatches &&
            after.waits==before.waits,"invalid native input touched Metal");
    EqualState(gpu.state(),state);
}
void NativeBoundaries(int w, int h, std::size_t resident) {
    const auto planes=NativeInput(w,h,1,true);
    auto frontend=MetalNativePlaneFrontend({w,h});
    const auto bgra=MetalFrontend({w,h});
    bool refused=false;
    try { (void)bgra->TransformPlanes(planes,true); }
    catch (const std::logic_error&) { refused=true; }
    Require(refused && !ReadMetalTiming(*bgra).buffer_allocations,
            "ordinary Metal backend admitted native planes");
    const AlignedVector<uint8_t> bytes(4u*w*h,0xa5);
    refused=false;
    try { (void)frontend->Transform(bytes.data(),bytes.size(),w,h,4u*w,true); }
    catch (const std::logic_error&) { refused=true; }
    Require(refused && !frontend->OverlapsNextFrame(),"native frontend accepted BGRA");

    // The device limit concerns a single resident allocation. Neither the
    // combined caller pitches nor a hypothetical BGRA input is a Metal buffer.
    const std::size_t largest=2u*w*h;
    const auto model=ModelFilmScan3Workspace(w,h,0,FilmScan3WorkspaceInput::NativePlanes);
    Require(model.ok && model.resident_bytes==resident && model.largest_buffer_bytes==largest &&
            model.buffer_count==41,"native workspace model differs from the fixed limits");
    auto facts=ReadMetalWorkspaceFacts(*frontend);
    auto refuse=[&](const char* reason) {
        SetMetalWorkspaceLimitsForTests(*frontend,facts);
        const auto before=ReadMetalTiming(*frontend);
        bool rejected=false;
        try { (void)frontend->TransformPlanes(planes,true); }
        catch (const std::length_error& error) {
            rejected=std::string(error.what()).find(reason)!=std::string::npos;
        }
        const auto after=ReadMetalTiming(*frontend);
        Require(rejected && before.buffer_allocations==after.buffer_allocations &&
                before.workspace_generation==after.workspace_generation &&
                before.peak_buffer_bytes==after.peak_buffer_bytes &&
                before.upload_copies==after.upload_copies && before.uploaded_bytes==after.uploaded_bytes &&
                before.command_buffers==after.command_buffers && before.readback_copies==after.readback_copies,
                "native workspace refusal missing or late");
    };
    facts.max_buffer_length_bytes=largest-1;
    refuse("maxBufferLength");
    facts.max_buffer_length_bytes=largest;
    SetMetalWorkspaceBudget(*frontend,resident-1);
    refuse("workspace-budget");
    SetMetalWorkspaceBudget(*frontend,resident);
    SetMetalWorkspaceLimitsForTests(*frontend,facts);
    const auto before=ReadMetalTiming(*frontend);
    const auto borrowed=frontend->TransformPlanes(planes,false);
    NativeDispatch(before,ReadMetalTiming(*frontend),w,h);
    const auto& ll=borrowed.levels[0][2].bands[0];
    Require(ll.borrowed && ll.sample_count(),"lost native borrowed band");
    const AlignedVector<int16_t> snapshot(ll.samples(),ll.samples()+ll.sample_count());
    refuse("aggregated-budget");
    Require(std::equal(snapshot.begin(),snapshot.end(),ll.samples()),"refusal changed live native LL");
    frontend->ReleaseBorrowedFrame();
    ClearMetalWorkspaceLimitsForTests(*frontend);
    const auto warm=ReadMetalTiming(*frontend);
    const auto retried=frontend->TransformPlanes(planes,true);
    NativeDispatch(warm,ReadMetalTiming(*frontend),w,h);
    for (int c=0;c<3;++c) EqualActive(retried.color[c],planes[c]);
    Require(retried.levels[0][2].bands[0].pixels==snapshot,"retry changed native LL");
    std::cout << "PASS native limits " << w << 'x' << h << " resident=" << resident
              << " largest=" << largest << '\n';
}
std::array<unsigned,36> NativeSequence(int w, int h, bool hashes, EncodingQuality quality) {
    const FilmScan3Geometry geometry{w,h};
    auto frontend=MetalNativePlaneFrontend(geometry);
    Require(frontend->Backend()==FrontendBackend::Metal,"native Metal fallback");
    auto reference=CpuFrontend(geometry,WaveletIsa::Scalar);
    FilmScan3Encoder gpu(geometry,WaveletIsa::Scalar), cpu(geometry,WaveletIsa::Scalar);
    FrontendAccess::Use(gpu,frontend);
    FrontendAccess::Use(cpu,reference,hypercine::detail::CpuIsa::Scalar);
    gpu.SetSessionQuality(quality);
    cpu.SetSessionQuality(quality);
    gpu.SetCoefficientHashing(hashes);
    std::array<unsigned,36> first_quant{};
    std::size_t carried=0;
    std::set<std::vector<uint8_t>> packets;
    for (int f=0;f<3;++f) {
        const auto packed=NativeInput(w,h,f,false);
        const auto input=NativeInput(w,h,f,f!=0);
        const auto original=input;
        if (f==0 || f==2) RejectNativeInputs(*frontend,gpu,input);
        frontend->ReleaseBorrowedFrame();
        auto before=ReadMetalTiming(*frontend);
        {
            const auto actual=frontend->TransformPlanes(input,true);
            const auto expected=reference->TransformPlanes(packed,true);
            for (int c=0;c<3;++c) {
                EqualActive(actual.color[c],expected.color[c]);
                for (int level=0;level<3;++level) for (int band=0;band<4;++band)
                    EqualActive(actual.levels[c][level].bands[band],expected.levels[c][level].bands[band]);
            }
        }
        NativeDispatch(before,ReadMetalTiming(*frontend),w,h);
        before=ReadMetalTiming(*frontend);
        Require(before.readback_copies==39u*(f+1),"native audit lost a readback");
        if (f==1) {
            const auto state=gpu.state();
            const auto serial=FrontendAccess::DiagnosticSerial(gpu);
            FailNextMetalCompletion(*frontend);
            bool injected=false;
            try { (void)gpu.Encode(input); }
            catch (const std::runtime_error& error) {
                injected=std::string(error.what())=="Injected Metal completion failure after GPU completion";
            }
            Require(injected && FrontendAccess::DiagnosticSerial(gpu)==serial,
                    "native Metal completion failure or diagnostic rollback");
            EqualState(gpu.state(),state);
            const auto failed=ReadMetalTiming(*frontend);
            NativeDispatch(before,failed,w,h);
            Require(failed.readback_copies==before.readback_copies,"failed native frame read back");
            before=failed;
        }
        const auto next_serial=FrontendAccess::DiagnosticSerial(gpu);
        const auto actual=gpu.Encode(input);
        Equal(actual,cpu.Encode(packed),hashes);
        Require(FrontendAccess::DiagnosticSerial(gpu)==next_serial+(hashes ? 0u : 1u),
                "native diagnostic serial did not follow successful frames");
        // The fixed prefix of this writer places tag -80 at word 21, before metadata.
        const auto& bytes=actual.sample;
        Require(bytes.size()>=88 && bytes[84]==0xff && bytes[85]==0xb0 && bytes[86]==0 &&
                bytes[87]==static_cast<unsigned>(quality),"native packet quality stamp differs");
        Require(actual.state.frame_index==static_cast<unsigned>(f) &&
                actual.state.previous_sample_bytes==carried,"broken native packet timeline");
        carried=bytes.size();
        EqualState(gpu.state(),cpu.state());
        Require(gpu.state().frame_index==actual.state.frame_index+1 &&
                gpu.state().previous_sample_bytes==carried &&
                gpu.state().fs_rate_limiter==actual.state.fs_rate_limiter &&
                gpu.state().fs_overbitrate==actual.state.fs_overbitrate,"native state not committed");
        if (w>1920) Require(actual.state.fs_overbitrate==0,"UHD overbitrate must stay off");
        if (f==0) {
            first_quant=actual.tables.quant;
            const auto prior=gpu.state();
            bool refused=false;
            try { gpu.SetSessionQuality(quality==EncodingQuality::Low ?
                                        EncodingQuality::FilmScan3 : EncodingQuality::Low); }
            catch (const std::logic_error&) { refused=true; }
            Require(refused && gpu.session_quality()==quality,"native profile changed mid-session");
            EqualState(gpu.state(),prior);
        }
        NativeDispatch(before,ReadMetalTiming(*frontend),w,h);
        Require(ReadMetalTiming(*frontend).readback_copies==before.readback_copies,
                "native writer copied resident bands");
        Require(packets.insert(actual.sample).second,"native packets repeated");
        for (int c=0;c<3;++c)
            Require(input[c].pixels==original[c].pixels,"native caller storage modified");
    }
    const auto totals=ReadMetalTiming(*frontend);
    std::cout << "PASS internal native Metal " << w << 'x' << h << " hashes=" << hashes
              << " frames=3 audit=3 retries=1 uploads=" << totals.upload_copies
              << " wavelets=" << totals.wavelet_dispatches << " buffers=" << totals.buffer_allocations
              << " profile=" << EncodingQualityName(quality) << " commands=" << totals.command_buffers
              << " readbacks=" << totals.readback_copies << " peak_bytes=" << totals.peak_buffer_bytes << '\n';
    return first_quant;
}
void NativeProfiles(int w, int h, const EncoderDevice& device) {
    for (bool hashes : {true,false}) {
        std::set<std::array<unsigned,36>> initial_tables;
        for (auto quality : {EncodingQuality::Low,EncodingQuality::Medium,EncodingQuality::High,
                             EncodingQuality::FilmScan1,EncodingQuality::FilmScan2,EncodingQuality::FilmScan3}) {
            // Only the private frontend is under test. Native Metal session
            // selection must still refuse this request before allocation.
            auto c=Config(w,h,hashes);
            c.pixel_format=SourcePixelFormat::Yuv422p10Native;
            c.input_stride_bytes=c.input_bytes=0;
            c.native_planes={w,w/2};
            c.quality=quality;
            const auto gate=CheckNativePlaneCapability(c,device);
            Require(gate.primary==CapabilityReason::ValidButNotImplemented &&
                    !gate.fell_back_to_cpu_scalar && !gate.geometry_validator_invoked &&
                    !gate.allocation_permitted,"native Metal session refusal changed");
            initial_tables.insert(NativeSequence(w,h,hashes,quality));
        }
        Require(initial_tables.size()==6,"native profiles collapsed onto the same first quantizer");
    }
}
// The CLI supplies tight rows. The same test adapter must also audit all
// 39 packed Metal surfaces when the caller provides independent pitches.
void NativeAudit() {
    const FilmScan3Geometry geometry{128,24};
    auto audit=std::make_shared<metal_test::Audit>(geometry,true);
    FilmScan3Encoder gpu(geometry,WaveletIsa::Scalar), cpu(geometry,WaveletIsa::Scalar);
    FrontendAccess::Use(gpu,audit);
    for (unsigned f=0;f<5;++f) {
        const auto packed=NativeInput(128,24,f,false);
        auto input=NativeInput(128,24,f,f==2 || f==4);
        if (f>=3) for (auto& plane:input) plane.pixels.insert(plane.pixels.end(),8,-32768);
        const auto original=input;
        const auto before=ReadMetalTiming(*audit->gpu);
        Equal(gpu.Encode(input),cpu.Encode(packed),true);
        for (int c=0;c<3;++c)
            Require(input[c].pixels==original[c].pixels,"audit changed caller storage");
        const auto after=ReadMetalTiming(*audit->gpu);
        NativeDispatch(before,after,128,24);
        Require(audit->frames==f+1 && audit->levels==9*(f+1) &&
                after.readback_copies==39*(f+1),"incomplete native CLI audit");
    }
}
uint64_t DiagnosticIdentity(const FilmScan3Frame& frame) {
    return (frame.coefficient_fnv64[0]>>24) & 0xffffffu;
}
uint64_t DiagnosticSerial(const FilmScan3Frame& frame) {
    return frame.coefficient_fnv64[0] & 0xffffffu;
}
bool InactiveEncodeRefused(EncoderSession& session,
                           const AlignedVector<uint8_t>& input,
                           const EncoderSessionConfig& c) {
    bool refused=false;
    try { (void)session.Encode(input.data(),input.size(),c.input_stride_bytes); }
    catch (const std::logic_error& error) {
        refused=std::string(error.what()).find("inactive")!=std::string::npos;
    }
    return refused;
}
void CheckInactiveMetalSession(EncoderSession& session) {
    Require(!session.active() && session.geometry().width==0 &&
            session.geometry().height==0 &&
            session.geometry().sample_capacity_bytes==0 &&
            session.selection().frontend==nullptr &&
            session.selection().status==BackendSelectionStatus::CapabilityRefused &&
            session.config().backend==SessionBackend::CpuScalar &&
            session.config().width==1920 && session.config().height==1080 &&
            session.config().input_stride_bytes==0 &&
            session.config().diagnostic==DiagnosticMode::CoefficientFnv64,
            "moved-from Metal session kept old policy, geometry or frontend");
}
void MoveSession(EncoderDevice device) {
    constexpr int w=128, h=24;
    auto c=Config(w,h,false);
    EncoderSession original(c,device);
    const auto frontend=original.selection().frontend;
    const auto geometry=original.geometry();
    Require(original.active() &&
            original.selection().effective.effective_backend==SessionBackend::Metal &&
            original.selection().fallback==ScalarFallbackReason::None &&
            frontend && frontend->Backend()==FrontendBackend::Metal,
            "move source did not hold a live Metal session");
    FilmScan3Encoder scalar({w,h,static_cast<std::size_t>(c.max_sample_bytes)},WaveletIsa::Scalar);
    AlignedVector<uint8_t> input(static_cast<std::size_t>(c.input_bytes),0xa5);
    Fill(input,c,0);
    auto before=ReadMetalTiming(*frontend);
    const auto first=original.Encode(input.data(),input.size(),c.input_stride_bytes);
    Equal(first,scalar.Encode(input.data(),input.size(),c.input_stride_bytes),false);
    Dispatch(before,ReadMetalTiming(*frontend));
    Require(DiagnosticIdentity(first)!=0,
            "diagnostic-off Metal session did not stamp its identity");

    EncoderSession moved(std::move(original));
    CheckInactiveMetalSession(original);
    Require(moved.active() && moved.selection().frontend==frontend &&
            moved.selection().effective.effective_backend==SessionBackend::Metal &&
            moved.selection().fallback==ScalarFallbackReason::None &&
            moved.config().backend==SessionBackend::Metal &&
            moved.config().diagnostic==DiagnosticMode::None &&
            moved.config().quality==c.quality &&
            moved.config().width==c.width && moved.config().height==c.height &&
            moved.config().input_stride_bytes==c.input_stride_bytes &&
            moved.config().input_bytes==c.input_bytes &&
            moved.geometry().width==geometry.width &&
            moved.geometry().height==geometry.height &&
            moved.geometry().sample_capacity_bytes==geometry.sample_capacity_bytes,
            "move construction lost the Metal frontend, profile or geometry");
    const auto refused_before=ReadMetalTiming(*frontend);
    Require(InactiveEncodeRefused(original,input,c) &&
            ReadMetalTiming(*frontend).command_buffers==refused_before.command_buffers,
            "moved-from Metal source answered Encode or reached the GPU");
    original.Reset();
    CheckInactiveMetalSession(original);
    Require(InactiveEncodeRefused(original,input,c) &&
            ReadMetalTiming(*frontend).command_buffers==refused_before.command_buffers,
            "Reset reactivated a moved-from Metal session");

    Fill(input,c,1);
    before=ReadMetalTiming(*frontend);
    const auto second=moved.Encode(input.data(),input.size(),c.input_stride_bytes);
    Equal(second,scalar.Encode(input.data(),input.size(),c.input_stride_bytes),false);
    Dispatch(before,ReadMetalTiming(*frontend));
    Require(DiagnosticIdentity(second)==DiagnosticIdentity(first) &&
            DiagnosticSerial(second)==DiagnosticSerial(first)+1u,
            "move construction changed the diagnostic session identity or serial");

    EncoderSession target(Config(256,256,true),device);
    const auto replaced=target.selection().frontend;
    Require(target.active() && replaced && replaced!=frontend &&
            target.config().diagnostic==DiagnosticMode::CoefficientFnv64,
            "move-assignment target was not an independent live Metal session");
    target=std::move(moved);
    CheckInactiveMetalSession(moved);
    Require(InactiveEncodeRefused(moved,input,c),
            "move-assigned Metal source answered Encode");
    Require(target.active() && target.selection().frontend==frontend &&
            target.selection().effective.effective_backend==SessionBackend::Metal &&
            target.selection().fallback==ScalarFallbackReason::None &&
            target.config().backend==SessionBackend::Metal &&
            target.config().diagnostic==DiagnosticMode::None &&
            target.config().quality==c.quality &&
            target.config().width==c.width && target.config().height==c.height &&
            target.geometry().width==geometry.width &&
            target.geometry().height==geometry.height &&
            target.geometry().sample_capacity_bytes==geometry.sample_capacity_bytes,
            "move assignment lost or mixed the Metal frontend, profile or geometry");

    Fill(input,c,2);
    before=ReadMetalTiming(*frontend);
    const auto third=target.Encode(input.data(),input.size(),c.input_stride_bytes);
    Equal(third,scalar.Encode(input.data(),input.size(),c.input_stride_bytes),false);
    Dispatch(before,ReadMetalTiming(*frontend));
    Require(DiagnosticIdentity(third)==DiagnosticIdentity(first) &&
            DiagnosticSerial(third)==DiagnosticSerial(second)+1u,
            "move assignment changed the diagnostic session identity or serial");

    auto& self=target;
    target=std::move(self);
    Require(target.active() && target.selection().frontend==frontend &&
            target.config().diagnostic==DiagnosticMode::None &&
            target.geometry().sample_capacity_bytes==geometry.sample_capacity_bytes,
            "self-move deactivated or altered the Metal session");
    Fill(input,c,3);
    before=ReadMetalTiming(*frontend);
    const auto fourth=target.Encode(input.data(),input.size(),c.input_stride_bytes);
    Equal(fourth,scalar.Encode(input.data(),input.size(),c.input_stride_bytes),false);
    Dispatch(before,ReadMetalTiming(*frontend));
    Require(DiagnosticIdentity(fourth)==DiagnosticIdentity(first) &&
            DiagnosticSerial(fourth)==DiagnosticSerial(third)+1u,
            "self-move changed the diagnostic session identity or serial");
    std::cout << "PASS Metal session move construction/assignment, moved-from refusal, Reset and self-move\n";
}
}
int main(int argc,char** argv) try {
    if (argc!=1 && argc!=2) throw std::invalid_argument("optional packet dump directory only");
    const std::string dump=argc==2 ? argv[1] : "";
    const auto device=ProbeMetalEncoderDevice();
    Require(device.metal_available && device.metal_max_buffer_length_bytes &&
            device.metal_recommended_working_set_bytes,"real Metal device limits unavailable");
    std::cout << "Required Metal device: " << MetalFrontend({128,24})->DeviceName() << '\n';
    // Independent byte counts for three color planes, 36 bands and two scratch buffers.
    NativeBoundaries(128,24,34560);
    NativeBoundaries(1920,1080,23328000);
    NativeBoundaries(3840,2160,93312000);
    NativeAudit();
    for (auto size : {std::pair<int,int>{128,24},{256,256}})
        for (bool hashes : {true,false})
            NativeSequence(size.first,size.second,hashes,EncodingQuality::FilmScan3);
    NativeProfiles(1920,1080,device);
    NativeProfiles(3840,2160,device);
    for (auto size : {std::pair<int,int>{128,24},{256,256},{1280,720},{1920,1080},
                      {2048,1080},{3840,2160}})
        Run(size.first,size.second,1,true,device,{},dump);
    MoveSession(device);
    std::promise<void> start;
    const auto ready=start.get_future().share();
    std::promise<void> on_prepared, off_prepared;
    auto on_ready=on_prepared.get_future(), off_ready=off_prepared.get_future();
    const auto prepared_run=[&](int w,int h,bool hashes,std::promise<void>& prepared) {
        try { Run(w,h,16,hashes,device,ready,"",&prepared); }
        catch (...) {
            try { prepared.set_exception(std::current_exception()); }
            catch (const std::future_error&) {} // Already prepared: failure occurred during Encode.
            throw;
        }
    };
    auto on=std::async(std::launch::async,[&]{prepared_run(1280,720,true,on_prepared);});
    auto off=std::async(std::launch::async,[&]{prepared_run(256,256,false,off_prepared);});
    // Both sessions finish construction before either enters the encode loop.
    // Unblock the peer before propagating a construction failure.
    try { on_ready.get(); off_ready.get(); }
    catch (...) { start.set_value(); throw; }
    start.set_value(); on.get(); off.get();
    std::cout << "PASS six qualified geometries and two concurrent opposite-policy ordered sessions\n";
    return 0;
} catch (const std::exception& e) { std::cerr << "FAIL " << e.what() << '\n'; return 1; }
