// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#include "hypercine/rgb444.h"
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>

using namespace hypercine::rgb444;
using hypercine::standalone::AlignedVector;
namespace {
std::size_t checks = 0;
void Require(bool condition, const char* message) {
    ++checks;
    if (!condition) throw std::runtime_error(message);
}
template<class Error, class Function> void Reject(Function action) {
    bool rejected = false;
    try { action(); } catch (const Error&) { rejected = true; }
    Require(rejected, "malformed RGBA4444 input was accepted");
}
constexpr std::array<Channel, 3> channels{Channel::Red, Channel::Green, Channel::Blue};
constexpr std::size_t kPlanes = 4;
std::uint16_t Sample(std::size_t plane, int x, int y) {
    // Fixed reproducible seed; the fourth plane is independent of the colour planes.
    std::uint32_t n = 0x1337BEEFu ^ (static_cast<std::uint32_t>(plane + 1) * 0x9e3779b9u);
    n ^= static_cast<std::uint32_t>(x) * 0x85ebca6bu;
    n ^= static_cast<std::uint32_t>(y) * 0xc2b2ae35u;
    n ^= n >> 16;
    if (x == 0 && y == 0) return plane == 3 ? std::uint16_t{4095} : std::uint16_t{0};
    if (x == 1 && y == 0) return plane == 3 ? std::uint16_t{0} : std::uint16_t{4095};
    return static_cast<std::uint16_t>(n & 4095);
}
struct Source {
    Rgba4444FrameView view;
    std::array<AlignedVector<std::uint16_t>, kPlanes> planes;
    Source(int width, int height) {
        view.width = width; view.height = height;
        const auto base = (static_cast<std::size_t>(width) * 2 + 15) & ~std::size_t{15};
        std::array<PlaneView*, kPlanes> views{&view.red, &view.green, &view.blue, &view.fourth};
        for (std::size_t plane = 0; plane < kPlanes; ++plane) {
            const auto stride = base + plane * 16;
            const auto elements = (height - 1) * stride / 2 + width;
            // Exactly the readable final row, surrounded by sentinel guards.
            planes[plane].assign(elements + 16, 65535);
            auto* data = planes[plane].data() + 8;
            for (int y = 0; y < height; ++y)
                for (int x = 0; x < width; ++x)
                    data[y * stride / 2 + x] = Sample(plane, x, y);
            *views[plane] = {data, elements * 2, stride};
        }
    }
};
const AlignedVector<std::uint16_t>& OutputPlane(const Rgba4444Frame& frame, std::size_t plane) {
    if (plane == 3) return frame.fourth_plane();
    return frame.plane(channels[plane]);
}
void Storage() {
    for (const auto dimensions : {std::array<int, 2>{1, 1}, {7, 3}, {8, 8}, {9, 5},
                                  {17, 9}, {128, 128}, {1920, 1080}, {760, 2731},
                                  {4096, 512}}) {
        Source source(dimensions[0], dimensions[1]);
        const auto original = source.planes;
        auto frame = Rgba4444Frame::Copy(source.view);
        Require(frame.width() == dimensions[0] && frame.height() == dimensions[1], "dimensions changed");
        Require(frame.stride_bytes() % 16 == 0, "output stride unaligned");
        std::size_t bytes = 0;
        std::array<const AlignedVector<std::uint16_t>*, kPlanes> outputs{
            &OutputPlane(frame, 0), &OutputPlane(frame, 1), &OutputPlane(frame, 2),
            &frame.fourth_plane()};
        for (std::size_t plane = 0; plane < kPlanes; ++plane) {
            const auto& output = *outputs[plane];
            const auto stride = frame.stride_bytes() / 2;
            Require(reinterpret_cast<std::uintptr_t>(output.data()) % 32 == 0, "output address unaligned");
            Require(output.size() == stride * frame.height(), "plane is not full resolution");
            bytes += output.size() * 2;
            for (int y = 0; y < frame.height(); ++y) {
                for (int x = 0; x < frame.width(); ++x)
                    Require(output[y * stride + x] == Sample(plane, x, y), "sample/order/precision changed");
                for (std::size_t x = frame.width(); x < stride; ++x)
                    Require(output[y * stride + x] == 0, "padding not deterministic");
            }
            Require(source.planes[plane] == original[plane], "source or guards changed");
            source.planes[plane].assign(source.planes[plane].size(), 0);
            Require(output.back() == (stride == static_cast<std::size_t>(frame.width())
                    ? Sample(plane, frame.width() - 1, frame.height() - 1) : 0), "source alias retained");
        }
        Require(bytes <= kMaxFrameStorageBytes, "frame storage budget exceeded");
        if (dimensions[0] == 4096 && dimensions[1] == 512)
            Require(bytes == kMaxFrameStorageBytes, "4096x512 four-plane frame is not exactly 16 MiB");
        for (std::size_t a = 0; a < kPlanes; ++a)
            for (std::size_t b = a + 1; b < kPlanes; ++b)
                Require(outputs[a]->data() != outputs[b]->data(), "output planes alias");
    }
}
void Invalid() {
    for (auto dimensions : {std::array<int, 2>{0, 3}, {-1, 3}, {9, 0}, {9, -1}}) {
        Source source(9, 3);
        auto view = source.view; view.width = dimensions[0]; view.height = dimensions[1];
        Reject<std::invalid_argument>([&] { Rgba4444Frame::Copy(view); });
    }
    Source source(9, 3);
    for (auto dimensions : {std::array<int, 2>{4097, 3}, {9, 4097}, {4096, 513},
                            {3840, 2160}, {std::numeric_limits<int>::max(), std::numeric_limits<int>::max()}}) {
        auto view = source.view; view.width = dimensions[0]; view.height = dimensions[1];
        Reject<std::length_error>([&] { Rgba4444Frame::Copy(view); });
    }
    {
        // Valid four-plane source inside the pixel budget, but four destination
        // planes need 16,779,264 bytes, 2048 bytes above the 16 MiB frame budget
        // (three planes would be only 12,584,448 bytes).
        Source oversized(767, 2731);
        Reject<std::length_error>([&] { Rgba4444Frame::Copy(oversized.view); });
    }
    for (std::size_t plane = 0; plane < kPlanes; ++plane) {
        for (int fault = 0; fault < 5; ++fault) {
            auto view = source.view;
            std::array<PlaneView*, kPlanes> planes{&view.red, &view.green, &view.blue, &view.fourth};
            auto& input = *planes[plane];
            if (fault == 0) input.data = nullptr;
            if (fault == 1) ++input.data;
            if (fault == 2) --input.bytes;
            if (fault == 3) input.stride_bytes = 16;
            if (fault == 4) input.stride_bytes = 33;
            Reject<std::invalid_argument>([&] { Rgba4444Frame::Copy(view); });
        }
        for (auto stride : {std::numeric_limits<std::size_t>::max() & ~std::size_t{15},
                            static_cast<std::size_t>(std::numeric_limits<std::ptrdiff_t>::max()) + 1}) {
            auto view = source.view;
            std::array<PlaneView*, kPlanes> planes{&view.red, &view.green, &view.blue, &view.fourth};
            planes[plane]->stride_bytes = stride;
            planes[plane]->bytes = std::numeric_limits<std::size_t>::max();
            Reject<std::length_error>([&] { Rgba4444Frame::Copy(view); });
        }
        auto view = source.view; view.height = 2;
        std::array<PlaneView*, kPlanes> views{&view.red, &view.green, &view.blue, &view.fourth};
        views[plane]->stride_bytes = static_cast<std::size_t>(std::numeric_limits<std::ptrdiff_t>::max()) + 1;
        views[plane]->bytes = std::numeric_limits<std::size_t>::max();
        Reject<std::length_error>([&] { Rgba4444Frame::Copy(view); });
        // A rejected replacement must preserve an existing full-resolution frame.
        auto frame = Rgba4444Frame::Copy(source.view);
        const auto original_output = OutputPlane(frame, plane);
        auto& input = source.planes[plane];
        const auto saved = input[input.size() - 9];
        for (auto invalid : {std::uint16_t{4096}, std::uint16_t{65535}}) {
            input[input.size() - 9] = invalid; // final active sample, after partial copy
            Reject<std::invalid_argument>([&] { frame = Rgba4444Frame::Copy(source.view); });
            Require(OutputPlane(frame, plane) == original_output, "failed replacement changed frame");
        }
        input[input.size() - 9] = saved;
        const auto recovered = Rgba4444Frame::Copy(source.view);
        Require(OutputPlane(recovered, plane) == original_output, "copy did not recover");
    }
    auto frame = Rgba4444Frame::Copy(source.view);
    Reject<std::invalid_argument>([&] { frame.plane(static_cast<Channel>(-1)); });
    Reject<std::invalid_argument>([&] { frame.plane(static_cast<Channel>(3)); });
    Require(frame.fourth_plane().data() != frame.plane(Channel::Red).data() &&
            frame.fourth_plane().data() != frame.plane(Channel::Green).data() &&
            frame.fourth_plane().data() != frame.plane(Channel::Blue).data(),
            "fourth plane aliases a colour plane");
}
} // namespace
int main(int argc, char** argv) {
    try {
        if (argc != 2) throw std::runtime_error("expected storage or rejection test selector");
        const std::string test = argv[1];
        if (test == "storage") Storage();
        else if (test == "rejection") Invalid();
        else throw std::runtime_error("unknown test selector");
        std::cout << "PASS RGBA4444 " << test << ": " << checks << " checks\n";
        return 0;
    } catch (const std::exception& error) { std::cerr << error.what() << '\n'; return 1; }
}
