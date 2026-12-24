# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
cmake_minimum_required(VERSION 3.25)
if(CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR)
    project(HyperCineGeometryAudit NONE)
endif()
enable_testing()
find_package(Python3 REQUIRED COMPONENTS Interpreter)
add_test(NAME extreme_geometry_c0_arithmetic
    COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/test_audit.py")
add_test(NAME extreme_geometry_c0_report
    COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/audit.py"
        --verify "${CMAKE_CURRENT_SOURCE_DIR}/../../docs/validation/extreme-geometry-c0.json")
set_tests_properties(extreme_geometry_c0_arithmetic extreme_geometry_c0_report
    PROPERTIES LABELS "geometry;validation" TIMEOUT 60)
