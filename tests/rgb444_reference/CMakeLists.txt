# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
cmake_minimum_required(VERSION 3.25)
if(CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR)
    project(Rgb444P12Reference LANGUAGES CXX)
    enable_testing()
endif()
add_library(hypercine_rgb444_reference STATIC rgb444_p12_reference.cpp)
target_include_directories(hypercine_rgb444_reference PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}"
    "${PROJECT_SOURCE_DIR}/include")
target_compile_features(hypercine_rgb444_reference PUBLIC cxx_std_17)
target_link_libraries(hypercine_rgb444_reference
    PUBLIC hypercine_rgb444_frame
    PRIVATE hypercine_rgb444_transform hypercine_rgb444_quality hypercine_standalone)
add_executable(test_rgb444_p12_reference test_rgb444_p12_reference.cpp)
target_link_libraries(test_rgb444_p12_reference PRIVATE
    hypercine_rgb444_reference hypercine_rgb444_frame hypercine_rgb444_quality)
add_test(NAME rgb444_p12_reference
    COMMAND test_rgb444_p12_reference
        "${PROJECT_SOURCE_DIR}/benchmarks/results/issue17_rgb444_p12_reference_model.json")
set_tests_properties(rgb444_p12_reference PROPERTIES
    LABELS "cpu;rgb444;reference" TIMEOUT 300)
add_library(hypercine_rgb444_entropy STATIC rgb444_p12_entropy.cpp)
target_include_directories(hypercine_rgb444_entropy PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}"
    "${PROJECT_SOURCE_DIR}/include")
target_compile_features(hypercine_rgb444_entropy PUBLIC cxx_std_17)
add_executable(test_rgb444_p12_entropy test_rgb444_p12_entropy.cpp)
target_link_libraries(test_rgb444_p12_entropy PRIVATE
    hypercine_rgb444_entropy hypercine_standalone)
add_test(NAME rgb444_p12_entropy
    COMMAND test_rgb444_p12_entropy
        "${PROJECT_SOURCE_DIR}/upstream/Example/videos/CFHDsample444.AVI"
        "${PROJECT_SOURCE_DIR}/benchmarks/results/issue17_rgb444_p12_entropy_model.json")
set_tests_properties(rgb444_p12_entropy PROPERTIES
    LABELS "cpu;rgb444;entropy;reference" TIMEOUT 300)
# Issue #17 S4: six malformed inputs must be refused by the S2 reference
# model and the S3 entropy frontend: truncated payload, one extra payload
# byte, num_channels=4, precision=10, wrong subband count and wrong band
# geometry. The unmodified inputs are accepted first.
add_executable(test_rgb444_p12_negative test_rgb444_p12_negative.cpp)
target_link_libraries(test_rgb444_p12_negative PRIVATE
    hypercine_rgb444_reference hypercine_rgb444_entropy hypercine_standalone)
add_test(NAME rgb444_p12_negative
    COMMAND test_rgb444_p12_negative
        "${PROJECT_SOURCE_DIR}/upstream/Example/videos/CFHDsample444.AVI")
set_tests_properties(rgb444_p12_negative PROPERTIES
    LABELS "cpu;negative-control;rgb444;reference" TIMEOUT 120)
