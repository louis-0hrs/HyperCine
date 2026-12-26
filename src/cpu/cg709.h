// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once
#include "cpu_isa.h"
#include "hypercine/filmscan3.h"

namespace hypercine { namespace standalone { namespace detail {
using Cg709Converter = decltype(&ConvertFilmScan3Bgra);
bool Cg709Built() noexcept;
Cg709Converter SelectCg709(hypercine::detail::CpuIsa isa);
std::uint64_t Cg709Calls(hypercine::detail::CpuIsa isa) noexcept;
std::shared_ptr<Frontend> CpuFrontendWithCg709(FilmScan3Geometry geometry, WaveletIsa wavelet,
                                               hypercine::detail::CpuIsa color);
}}}
