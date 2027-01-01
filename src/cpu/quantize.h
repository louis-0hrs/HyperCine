// Copyright (c) 2026 HyperCine Contributors.
// Dual-licensed under the MIT License or Apache License, Version 2.0.
// See LICENSE-MIT and LICENSE-APACHE for details.
#pragma once
#include "cpu_isa.h"
#include "hypercine/filmscan3.h"

namespace hypercine { namespace standalone { namespace detail {
using BlockQuantizer = decltype(&QuantizeFilmScan3Block);
bool QuantizeSimdBuilt() noexcept;
BlockQuantizer SelectQuantizer(hypercine::detail::CpuIsa isa);
std::uint64_t QuantizeCalls(hypercine::detail::CpuIsa isa) noexcept;
}}}
