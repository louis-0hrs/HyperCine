# HyperCine Benchmark Suite CMakeLists.txt

include_directories(
    ${CMAKE_CURRENT_SOURCE_DIR}
    ${CMAKE_SOURCE_DIR}/include
    ${CMAKE_SOURCE_DIR}/upstream/Common
    ${CMAKE_SOURCE_DIR}/upstream/Codec
    ${CMAKE_SOURCE_DIR}/upstream/EncoderSDK
    ${CMAKE_SOURCE_DIR}/upstream/DecoderSDK
)

# Record the real compiler that built this binary instead of a hardcoded
# toolchain string, so Linux/macOS runs report truthful metadata.
function(hypercine_bench_compiler_metadata target)
    target_compile_definitions(${target} PRIVATE
        HYPERCINE_BENCH_COMPILER="${CMAKE_CXX_COMPILER_ID} ${CMAKE_CXX_COMPILER_VERSION}"
        HYPERCINE_BENCH_BUILD_TYPE="$<CONFIG>")
endfunction()

# Issue #253: benchmark_codec links the frozen CFHDCodecStatic archive, which
# only the upstream build defines. Guarded so -DHYPERCINE_BUILD_UPSTREAM=OFF
# reports the omission at configure time instead of emitting
# `cannot find -lCFHDCodecStatic` from the linker.
if(TARGET CFHDCodecStatic)
    add_executable(benchmark_codec
        benchmark_codec.cpp
    )

    target_link_libraries(benchmark_codec PRIVATE CFHDCodecStatic)

# The directory-level include_directories() above injects upstream/Codec, whose
# cpuid.h claims the same _CPUID_H guard as the toolchain header. benchmark_codec
# only needs CFHDEncoder.h/CFHDDecoder.h from upstream/Common, so the CPUID
# brand-string probe would silently resolve the frozen GoPro header and lose
# __get_cpuid/__get_cpuid_max. Restore an explicit, minimal search path for this
# target only; real CineForm SDK consumers keep the upstream directories.
target_include_directories(benchmark_codec PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}
    ${CMAKE_SOURCE_DIR}/include
    ${CMAKE_SOURCE_DIR}/upstream/Common)
set_property(TARGET benchmark_codec PROPERTY INCLUDE_DIRECTORIES
    ${CMAKE_CURRENT_SOURCE_DIR}
    ${CMAKE_SOURCE_DIR}/include
    ${CMAKE_SOURCE_DIR}/upstream/Common)

hypercine_bench_compiler_metadata(benchmark_codec)

if(WIN32)
    target_link_libraries(benchmark_codec PRIVATE psapi)
endif()
else()
    message(STATUS
        "HYPERCINE_BUILD_UPSTREAM=OFF: benchmark_codec is unavailable and was not "
        "registered (it links the frozen CFHDCodecStatic archive).")
endif()

if(HYPERCINE_ENABLE_CUDA AND TARGET CFHDCodecStatic)
    add_executable(benchmark_wavelet
        benchmark_wavelet.cpp
    )
    # Link the wavelet archive before CFHDCodecStatic. hypercine_core lists
    # the codec archive first, and GNU ld then drops decoder symbols that
    # only the wavelet objects reference.
    target_link_libraries(benchmark_wavelet PRIVATE hypercine_wavelet CFHDCodecStatic)
    hypercine_bench_compiler_metadata(benchmark_wavelet)

    add_executable(benchmark_phase1b
        benchmark_phase1b.cpp
    )
    target_link_libraries(benchmark_phase1b PRIVATE hypercine_wavelet CFHDCodecStatic)
    hypercine_bench_compiler_metadata(benchmark_phase1b)

    add_executable(profile_encoder
        profile_encoder.cpp
    )
    target_link_libraries(profile_encoder PRIVATE hypercine_wavelet CFHDCodecStatic)

    add_executable(benchmark_phase1c
        benchmark_phase1c.cpp
    )
    target_link_libraries(benchmark_phase1c PRIVATE hypercine_wavelet CFHDCodecStatic)
    hypercine_bench_compiler_metadata(benchmark_phase1c)

    add_executable(benchmark_phase2a
        benchmark_phase2a.cpp
    )
    target_link_libraries(benchmark_phase2a PRIVATE hypercine_wavelet CFHDCodecStatic)

    add_executable(benchmark_phase2b
        benchmark_phase2b.cpp
    )
    target_link_libraries(benchmark_phase2b PRIVATE hypercine_wavelet CFHDCodecStatic)

    add_executable(benchmark_phase2c
        benchmark_phase2c.cpp
    )
    target_link_libraries(benchmark_phase2c PRIVATE hypercine_wavelet CFHDCodecStatic)

    add_executable(benchmark_phase2d
        benchmark_phase2d.cpp
    )
    target_link_libraries(benchmark_phase2d PRIVATE hypercine_wavelet CFHDCodecStatic)

    add_executable(benchmark_phase3a
        benchmark_phase3a.cpp
    )
    target_link_libraries(benchmark_phase3a PRIVATE hypercine_wavelet CFHDCodecStatic)

    add_executable(gpu_diagnostic_probe
        gpu_diagnostic_probe.cpp
        gpu_diagnostic_report.cpp
    )
    find_package(CUDAToolkit REQUIRED)
    target_link_libraries(gpu_diagnostic_probe PRIVATE hypercine_core CFHDCodecStatic)
    target_include_directories(gpu_diagnostic_probe PRIVATE ${CUDAToolkit_INCLUDE_DIRS})
    target_compile_definitions(gpu_diagnostic_probe PRIVATE
        HYPERCINE_SOURCE_COMMIT="${HYPERCINE_SOURCE_COMMIT}"
        HYPERCINE_SOURCE_DIRTY=${HYPERCINE_SOURCE_DIRTY}
        HYPERCINE_COMPILER_ID="${CMAKE_CXX_COMPILER_ID}"
        HYPERCINE_COMPILER_VERSION="${CMAKE_CXX_COMPILER_VERSION}"
        HYPERCINE_BUILD_TYPE="$<CONFIG>"
        HYPERCINE_CUDA_COMPILER_VERSION="${CMAKE_CUDA_COMPILER_VERSION}")
    if(WIN32)
        target_link_libraries(gpu_diagnostic_probe PRIVATE psapi)
    endif()

    if(HYPERCINE_BUILD_TESTS)
        # Registered here, not in tests/: tests/ is configured before
        # benchmarks/, so a TARGET guard there never fires.
        add_test(NAME gpu_diagnostic_probe_cli
            COMMAND "${CMAKE_COMMAND}"
                "-DPROBE=$<TARGET_FILE:gpu_diagnostic_probe>"
                "-DWORK_DIR=${CMAKE_CURRENT_BINARY_DIR}/gpu_diagnostic_probe_cli"
                -P "${CMAKE_CURRENT_SOURCE_DIR}/verify_gpu_diagnostic_probe_cli.cmake")
        set_tests_properties(gpu_diagnostic_probe_cli PROPERTIES LABELS "diagnostics")
    endif()

    add_executable(benchmark_phase3a1
        benchmark_phase3a1.cpp
    )
    target_link_libraries(benchmark_phase3a1 PRIVATE hypercine_wavelet CFHDCodecStatic)
    string(REPLACE ";" "," HYPERCINE_CUDA_ARCH_STR "${CMAKE_CUDA_ARCHITECTURES}")
    target_compile_definitions(benchmark_phase3a1 PRIVATE
        HYPERCINE_COMPILER_ID="${CMAKE_CXX_COMPILER_ID}"
        HYPERCINE_COMPILER_VERSION="${CMAKE_CXX_COMPILER_VERSION}"
        HYPERCINE_CUDA_COMPILER_VERSION="${CMAKE_CUDA_COMPILER_VERSION}"
        HYPERCINE_BUILD_TYPE="$<CONFIG>"
        HYPERCINE_CMAKE_CUDA_ARCH="${HYPERCINE_CUDA_ARCH_STR}"
        HYPERCINE_TARGET_CUDA_ARCH="$<JOIN:$<TARGET_PROPERTY:hypercine_wavelet,CUDA_ARCHITECTURES>,;>"
        HYPERCINE_CMAKE_OPTS="HYPERCINE_ENABLE_CUDA=${HYPERCINE_ENABLE_CUDA},HYPERCINE_BUILD_UPSTREAM=${HYPERCINE_BUILD_UPSTREAM},HYPERCINE_BUILD_TESTS=${HYPERCINE_BUILD_TESTS},HYPERCINE_BUILD_BENCHMARKS=${HYPERCINE_BUILD_BENCHMARKS}")

    # Issue #34 slice S7: per-device real measurement (CPU and CUDA kept
    # separate, implicit pageable-copy staging and sync waits explicit) and
    # the measured-performance selection seam. The seam is compiled into this
    # target directly; hypercine_standalone compiles the same TU for its own
    # contract test.
    add_executable(benchmark_media_measurement
        benchmark_media_measurement.cpp
        ${CMAKE_SOURCE_DIR}/src/core/measured_backend_selection.cpp
    )
    target_include_directories(benchmark_media_measurement PRIVATE
        ${CMAKE_SOURCE_DIR}/src)
    target_link_libraries(benchmark_media_measurement PRIVATE hypercine_wavelet CFHDCodecStatic)
    hypercine_bench_compiler_metadata(benchmark_media_measurement)

    if(WIN32)
        target_link_libraries(benchmark_wavelet PRIVATE psapi)
        target_link_libraries(benchmark_phase1b PRIVATE psapi)
        target_link_libraries(profile_encoder PRIVATE psapi)
        target_link_libraries(benchmark_phase1c PRIVATE psapi)
        target_link_libraries(benchmark_phase2a PRIVATE psapi)
        target_link_libraries(benchmark_phase2b PRIVATE psapi)
        target_link_libraries(benchmark_phase2c PRIVATE psapi)
        target_link_libraries(benchmark_phase2d PRIVATE psapi)
        target_link_libraries(benchmark_phase3a PRIVATE psapi)
        target_link_libraries(benchmark_phase3a1 PRIVATE psapi)
        target_link_libraries(benchmark_media_measurement PRIVATE psapi)
    endif()
elseif(HYPERCINE_ENABLE_CUDA)
    message(STATUS
        "HYPERCINE_BUILD_UPSTREAM=OFF: the CUDA benchmarks are unavailable and were "
        "not registered (they link the frozen CFHDCodecStatic archive).")
endif()

if(TARGET CFHDCodecThreaded)
    add_executable(benchmark_upstream_threaded EXCLUDE_FROM_ALL benchmark_upstream_threaded.cpp)
    target_link_libraries(benchmark_upstream_threaded PRIVATE CFHDCodecThreaded)
    target_include_directories(benchmark_upstream_threaded PRIVATE
        ${CMAKE_SOURCE_DIR}/include
        ${CMAKE_SOURCE_DIR}/upstream/Common)
    if(WIN32)
        target_link_libraries(benchmark_upstream_threaded PRIVATE psapi)
    endif()
endif()


# Issue #33: the benchmark tool must not report success when its measurement
# artifact was not written. Registered here, after the target exists; the
# tests/ directory is configured before benchmarks/, so the guard cannot live
# there. Skipped when tests are disabled.
if(HYPERCINE_BUILD_TESTS AND TARGET benchmark_codec)
    add_test(NAME benchmark_artifact_contract
        COMMAND "${CMAKE_COMMAND}"
            "-DBENCH=$<TARGET_FILE:benchmark_codec>"
            "-DWORK=${CMAKE_CURRENT_BINARY_DIR}/benchmark-artifact-contract"
            -P "${CMAKE_SOURCE_DIR}/tests/verify_benchmark_artifact_contract.cmake")
    set_tests_properties(benchmark_artifact_contract PROPERTIES TIMEOUT 600)

    # Same contract for the CUDA benchmark tools that can run a single 1080p
    # configuration. Registered only when those targets exist (CUDA ON); the
    # tests/ directory is configured before benchmarks/, so this stays here.
    # Each run checks a writable nested path, a directory sink, and a character
    # device (/dev/null or NUL), and parses the artifact with string(JSON).
    # Heavier suites (phase 2C/2D/3A/3A1) still fail closed, but their full
    # measurement is not a ctest default.
    if(TARGET benchmark_wavelet)
        add_test(NAME benchmark_wavelet_artifact_contract
            COMMAND "${CMAKE_COMMAND}"
                "-DBENCH=$<TARGET_FILE:benchmark_wavelet>"
                "-DWORK=${CMAKE_CURRENT_BINARY_DIR}/benchmark-wavelet-artifact-contract"
                "-DEXTRA_ARG=--1080p-only"
                "-DSUCCESS_BANNER=Saved benchmark results"
                "-DJSON_KEY=benchmarks"
                -P "${CMAKE_SOURCE_DIR}/tests/verify_benchmark_fail_closed.cmake")
        set_tests_properties(benchmark_wavelet_artifact_contract PROPERTIES TIMEOUT 600)
    endif()
    if(TARGET benchmark_phase1b)
        add_test(NAME benchmark_phase1b_artifact_contract
            COMMAND "${CMAKE_COMMAND}"
                "-DBENCH=$<TARGET_FILE:benchmark_phase1b>"
                "-DWORK=${CMAKE_CURRENT_BINARY_DIR}/benchmark-phase1b-artifact-contract"
                "-DEXTRA_ARG=--1080p-only"
                "-DSUCCESS_BANNER=Successfully saved"
                "-DJSON_KEY=benchmarks"
                -P "${CMAKE_SOURCE_DIR}/tests/verify_benchmark_fail_closed.cmake")
        set_tests_properties(benchmark_phase1b_artifact_contract PROPERTIES TIMEOUT 600)
    endif()
endif()

# Issue #34 slice S7: the per-device measurement artifact is fail-closed on
# every sink, and the real artifact must pass the schema and selection
# validator. Both are GPU-required: a host without a usable device fails, it
# never skips as a pass. Registered outside the benchmark_codec block so a
# missing codec target cannot silently drop them.
if(HYPERCINE_BUILD_TESTS AND TARGET benchmark_media_measurement)
    add_test(NAME media_measurement_artifact_contract
        COMMAND "${CMAKE_COMMAND}"
            "-DBENCH=$<TARGET_FILE:benchmark_media_measurement>"
            "-DWORK=${CMAKE_CURRENT_BINARY_DIR}/media-measurement-artifact-contract"
            "-DSUCCESS_BANNER=Saved media measurement"
            "-DJSON_KEY=measurements"
            -P "${CMAKE_SOURCE_DIR}/tests/verify_benchmark_fail_closed.cmake")
    set_tests_properties(media_measurement_artifact_contract PROPERTIES
        LABELS "cuda;gpu-required;measurement" RUN_SERIAL TRUE TIMEOUT 600)

    add_test(NAME media_measurement_real_artifact_contract
        COMMAND "${CMAKE_COMMAND}"
            "-DBENCH=$<TARGET_FILE:benchmark_media_measurement>"
            "-DWORK=${CMAKE_CURRENT_BINARY_DIR}/media-measurement-real-artifact-contract"
            "-DPYTHON=${Python3_EXECUTABLE}"
            "-DVERIFIER=${CMAKE_SOURCE_DIR}/tests/test_measurement_artifact_contract.py"
            -P "${CMAKE_SOURCE_DIR}/tests/verify_measurement_artifact_contract.cmake")
    set_tests_properties(media_measurement_real_artifact_contract PROPERTIES
        LABELS "cuda;gpu-required;measurement;schema" RUN_SERIAL TRUE TIMEOUT 600)
endif()
