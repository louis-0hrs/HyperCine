# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
# Issue #782 first slice: test-only reduced-resolution geometry and CPU
# synthetic-band reference. Research only: no production decoder API/profile,
# SDK or GPU dependency, and no packet/quality claim.
add_library(hypercine_reduced_decode_reference STATIC
    reduced_decode_plan.cpp
    reduced_decode_cpu.cpp)
target_include_directories(hypercine_reduced_decode_reference PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR} ../../src/cpu ../../src/core
    PRIVATE "${PROJECT_SOURCE_DIR}/include")
target_compile_features(hypercine_reduced_decode_reference PUBLIC cxx_std_17)
set_target_properties(hypercine_reduced_decode_reference PROPERTIES CXX_EXTENSIONS OFF)

add_executable(test_reduced_decode_reference test_reduced_decode_reference.cpp)
target_link_libraries(test_reduced_decode_reference PRIVATE
    hypercine_reduced_decode_reference
    hypercine_scalar_inverse_research
    hypercine_decode_task_graph)
target_compile_definitions(test_reduced_decode_reference PRIVATE
    HYPERCINE_REDUCED_REFERENCE_SOURCE_DIR="${CMAKE_SOURCE_DIR}")
add_test(NAME reduced_decode_reference COMMAND test_reduced_decode_reference)
set_tests_properties(reduced_decode_reference PROPERTIES
    LABELS "scheduler;validation" TIMEOUT 60)
