// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
//
// Host-only model coverage. No Metal, GPU allocation or admission change.
#include "../src/core/filmscan3_memory.h"
#include "hypercine/filmscan3.h"
#include "hypercine/standalone.h"

#include <cstdio>
#include <limits>
#include <stdexcept>
#include <string>

namespace {
using namespace hypercine::standalone;
using namespace hypercine::standalone::detail;

int checks = 0;
int failures = 0;

void Check(bool ok, const std::string& what) {
    ++checks;
    if (!ok) {
        ++failures;
        std::printf("FAIL %s\n", what.c_str());
    }
}

struct Row {
    const char* name;
    std::size_t width;
    std::size_t height;
    std::size_t stride;
    std::size_t resident;
    std::size_t largest;
    std::size_t sample_capacity;
    bool sample_fits_writer;
};

bool RejectedGeometry(int width, int height) {
    FilmScan3Geometry g{};
    g.width = width;
    g.height = height;
    try {
        ValidateFilmScan3Geometry(g);
        return false;
    } catch (const std::exception&) {
        return true;
    }
}
} // namespace

int main() {
    const Row rows[] = {
        {"1080p", 1920, 1080, 7680, 31622400, 8294400, 16605184, true},
        {"4K", 3840, 2160, 15360, 126489600, 33177600, 66371584, true},
        {"8K", 7680, 4320, 30720, 505958400, 132710400, 265437184, false},
        {"12K", 12288, 8040, 49152, 1506631680, 395182080, 790380544, false},
        {"17K", 17520, 8040, 70080, 2148545280, 563443200, 1126902784, false},
    };
    FilmScan3WorkspaceModel models[5];

    for (int i = 0; i < 5; ++i) {
        const Row& r = rows[i];
        const auto model = ModelFilmScan3Workspace(r.width, r.height);
        models[i] = model;
        Check(model.ok, std::string(r.name) + " arithmetic model ok");
        Check(model.input_buffers == 1 && model.color_buffers == 3 &&
                  model.band_buffers == 36 && model.scratch_buffers == 2,
              std::string(r.name) + " 1+3+36+2 inventory");
        Check(model.buffer_count == 42, std::string(r.name) + " buffer count 42");
        Check(model.input_stride == r.stride,
              std::string(r.name) + " padded input stride");
        Check(model.resident_bytes == r.resident,
              std::string(r.name) + " resident bytes");
        Check(model.largest_buffer_bytes == r.largest,
              std::string(r.name) + " largest buffer");
        Check(model.input_index_product == r.stride * r.height &&
                  model.input_index_fits_uint32,
              std::string(r.name) + " input index product fits uint32");
        Check(model.sample_capacity_bytes == r.sample_capacity,
              std::string(r.name) + " sample capacity");
        Check(model.sample_capacity_fits_writer == r.sample_fits_writer,
              std::string(r.name) + " sample capacity vs writer limit");
        std::printf(
            "%s %zux%zu stride=%zu buffers=%zu resident=%zu largest=%zu "
            "input_index=%zu sample_cap=%zu writer_fit=%d\n",
            r.name, r.width, r.height, model.input_stride, model.buffer_count,
            model.resident_bytes, model.largest_buffer_bytes,
            model.input_index_product, model.sample_capacity_bytes,
            model.sample_capacity_fits_writer ? 1 : 0);
    }

    // The 42-buffer inventory is a checked query, not a comment.
    Check(FilmScan3WorkspaceBufferCountOk(42), "42-buffer count accepted");
    Check(!FilmScan3WorkspaceBufferCountOk(41), "41-buffer count rejected");
    Check(!FilmScan3WorkspaceBufferCountOk(43), "43-buffer count rejected");
    // The BGRA gate above still requires exactly 42. A native upload goes
    // straight into the color surfaces, so its largest allocation is luma.
    constexpr auto native = FilmScan3WorkspaceInput::NativePlanes;
    const auto planes = ModelFilmScan3Workspace(1920, 1080, 0, native);
    Check(planes.ok && planes.buffer_count == 41 && planes.input_buffers == 0 &&
          planes.color_buffers == 3 && planes.band_buffers == 36 && planes.scratch_buffers == 2,
          "native surface inventory");
    Check(planes.resident_bytes == 23328000 && planes.largest_buffer_bytes == 4147200 &&
          planes.input_stride == 0 && planes.input_row_bytes == 0 &&
          planes.input_index_product == 2073600 && planes.input_index_fits_uint32 &&
          planes.sample_capacity_bytes == 16605184 && planes.sample_capacity_fits_writer,
          "native footprint, element indexing and unchanged writer bound");
    Check(!ModelFilmScan3Workspace(1920, 1080, 16, native).ok,
          "caller plane padding cannot become a BGRA input");
    Check(!ModelFilmScan3Workspace(std::numeric_limits<std::size_t>::max(), 24, 0, native).ok,
          "native aligned surface overflow");
    const auto wide = ModelFilmScan3Workspace(65536, 65536, 0, native);
    Check(!wide.ok || (!wide.input_index_fits_uint32 && !wide.sample_capacity_fits_writer),
          "native addressing and writer limits");

    // Padding accounting: 16 extra bytes per row changes only the input copy
    // by 16*(height-1); +/-1 around the alignment must be rejected.
    const auto padded = ModelFilmScan3Workspace(3840, 2160, 16);
    Check(padded.ok, "4K padded input model ok");
    Check(padded.input_row_bytes == 3840u * 4u, "4K input row bytes");
    Check(padded.input_stride == 3840u * 4u + 16u, "4K padded input stride");
    Check(padded.resident_bytes - models[1].resident_bytes ==
              16u * (2160u - 1u),
          "4K padding accounting 16*(height-1)");
    Check(!ModelFilmScan3Workspace(3840, 2160, 1).ok,
          "padding +1 rejected");
    Check(!ModelFilmScan3Workspace(3840, 2160, 15).ok,
          "padding -1 from 16-byte alignment rejected");
    Check(!ModelFilmScan3Workspace(3840, 2160, 17).ok,
          "padding +1 from 16-byte alignment rejected");
    Check(!ModelFilmScan3Workspace(
               3840, 2160, std::numeric_limits<std::size_t>::max()).ok,
          "padding size_t overflow rejected");

    // Atomic replacement overlap is old+new resident bytes, checked.
    struct Transition {
        const char* name;
        int old_index;
        int new_index;
        std::size_t bytes;
    };
    const Transition transitions[] = {
        {"1080p->4K", 0, 1, 158112000},
        {"4K->8K", 1, 2, 632448000},
        {"8K->12K", 2, 3, 2012590080},
        {"12K->17K", 3, 4, 3655176960},
    };
    for (const auto& t : transitions) {
        const auto overlap = FilmScan3WorkspaceReplacementOverlap(
            models[t.old_index], models[t.new_index]);
        Check(overlap.ok && overlap.bytes == t.bytes,
              std::string(t.name) + " overlap bytes");
        Check(FilmScan3WorkspaceOverlapOk(
                  models[t.old_index], models[t.new_index], t.bytes),
              std::string(t.name) + " checked overlap accepted");
        std::printf("overlap %s=%zu\n", t.name, overlap.bytes);
    }
    // Missing overlap (0, one side only, or one byte short) must fail.
    Check(!FilmScan3WorkspaceOverlapOk(models[0], models[1], 0),
          "missing overlap 0 rejected");
    Check(!FilmScan3WorkspaceOverlapOk(
              models[0], models[1], models[0].resident_bytes),
          "old-only overlap rejected");
    Check(!FilmScan3WorkspaceOverlapOk(
              models[0], models[1], models[1].resident_bytes),
          "new-only overlap rejected");
    Check(!FilmScan3WorkspaceOverlapOk(models[0], models[1], 158112000 - 1),
          "one byte short overlap rejected");
    Check(!FilmScan3WorkspaceReplacementOverlap(
              FilmScan3WorkspaceModel{}, models[1]).ok,
          "overlap with invalid old workspace rejected");

    // size_t overflow must fail before any value is reported as valid.
    const auto max = std::numeric_limits<std::size_t>::max();
    Check(!ModelFilmScan3Workspace(max, 1080).ok,
          "width*4 size_t overflow rejected");
    Check(!ModelFilmScan3Workspace(max / 4 + 1, 1).ok,
          "input row size_t overflow rejected");
    Check(!ModelFilmScan3Workspace(1024, max).ok,
          "surface product size_t overflow rejected");

    // Writer chunk limit: 0xffffff words = 67,108,860 bytes.
    Check(kFilmScan3WriterChunkByteLimit == 67108860u,
          "writer byte limit 67108860");
    Check(FilmScan3SampleCapacityFitsWriter(67108860u),
          "exact writer chunk limit accepted");
    Check(!FilmScan3SampleCapacityFitsWriter(67108860u + 4u),
          "writer chunk limit +1 word rejected");
    Check(!models[2].sample_capacity_fits_writer, "8K sample cap above limit");
    Check(!models[3].sample_capacity_fits_writer, "12K sample cap above limit");
    Check(!models[4].sample_capacity_fits_writer, "17K sample cap above limit");

    // No admission change in this slice: 4K stays legal, 8K/12K/17K stay out,
    // and the bounded storage constant is unchanged.
    Check(kMaxPlaneElements == 3840u * 2160u,
          "kMaxPlaneElements remains 3840*2160");
    Check(!RejectedGeometry(3840, 2160), "4K geometry remains accepted");
    Check(RejectedGeometry(7680, 4320), "8K geometry remains rejected");
    Check(RejectedGeometry(12288, 8040), "12K geometry remains rejected");
    Check(RejectedGeometry(17520, 8040), "17K geometry remains rejected");

    std::printf("FILMSCAN3-MEMORY %s checks=%d failures=%d\n",
                failures == 0 ? "PASS" : "FAIL", checks, failures);
    return failures == 0 ? 0 : 1;
}
