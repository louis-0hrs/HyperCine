# Issue #16 S1: decoder facade and progressive GOP-1 foundation.
# Forward-ported as new files from Phase 3A-F (9eb9e3d5). The CPU/CUDA-off
# stubs live under src/cpu/ (moved from the Phase src/cuda/*_stub.cpp layout)
# so the strict standalone compile database stays free of /src/cuda/ paths.
# They keep the facade buildable everywhere and report BackendUnavailable
# until the CUDA implementation is carried forward in a later slice.
function(hypercine_add_decoder_foundation)
    if(TARGET hypercine_decoder)
        return()
    endif()
    find_package(Threads REQUIRED)
    add_library(hypercine_decode_core STATIC
        ${CMAKE_SOURCE_DIR}/src/core/decode_parser.cpp
        ${CMAKE_SOURCE_DIR}/src/core/decode_thread_pool.cpp
        ${CMAKE_SOURCE_DIR}/src/cpu/decode_gpu_index_stub.cpp
        ${CMAKE_SOURCE_DIR}/src/cpu/decode_inverse_stub.cpp
        ${CMAKE_SOURCE_DIR}/src/cpu/decode_phase2b_stub.cpp
        ${CMAKE_SOURCE_DIR}/src/cpu/decode_phase2c_stub.cpp
        ${CMAKE_SOURCE_DIR}/src/cpu/decode_phase2d_stub.cpp
        ${CMAKE_SOURCE_DIR}/src/cpu/decode_phase2e_stub.cpp)
    target_include_directories(hypercine_decode_core PUBLIC ${CMAKE_SOURCE_DIR}/include)
    target_compile_features(hypercine_decode_core PUBLIC cxx_std_17)
    target_link_libraries(hypercine_decode_core PRIVATE Threads::Threads)
    add_library(hypercine_decoder STATIC
        ${CMAKE_SOURCE_DIR}/src/core/decoder.cpp
        ${CMAKE_SOURCE_DIR}/src/core/decode_dispatch.cpp)
    target_include_directories(hypercine_decoder PUBLIC ${CMAKE_SOURCE_DIR}/include)
    target_compile_features(hypercine_decoder PUBLIC cxx_std_17)
    target_link_libraries(hypercine_decoder PRIVATE hypercine_decode_core)
    add_library(HyperCine::Decoder ALIAS hypercine_decoder)
endfunction()
