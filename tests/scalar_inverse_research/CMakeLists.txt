# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
# Research-only arithmetic: no decoder API/profile, SDK or GPU dependencies.
add_library(hypercine_scalar_inverse_research STATIC ../../src/cpu/decode_spatial_scalar.cpp)
target_include_directories(hypercine_scalar_inverse_research PUBLIC ../../src/cpu PRIVATE ../../src/core)
target_compile_features(hypercine_scalar_inverse_research PUBLIC cxx_std_17)
set_target_properties(hypercine_scalar_inverse_research PROPERTIES CXX_EXTENSIONS OFF)
add_executable(test_decode_spatial_scalar ../test_decode_spatial_scalar.cpp)
target_link_libraries(test_decode_spatial_scalar PRIVATE hypercine_scalar_inverse_research hypercine_decode_task_graph)
foreach(mode arithmetic rejection)
    add_test(NAME scalar_inverse_${mode} COMMAND test_decode_spatial_scalar ${mode})
endforeach()
foreach(workers 1 2 4 16)
    add_test(NAME scalar_inverse_graph_workers_${workers} COMMAND test_decode_spatial_scalar ${workers})
    set_tests_properties(scalar_inverse_graph_workers_${workers} PROPERTIES
        LABELS "scheduler;validation" TIMEOUT 30)
endforeach()
set_tests_properties(scalar_inverse_arithmetic scalar_inverse_rejection
    PROPERTIES LABELS "scheduler;validation" TIMEOUT 60)
add_test(NAME scalar_inverse_vectors COMMAND "${Python3_EXECUTABLE}"
    "${CMAKE_SOURCE_DIR}/tests/reference_scalar_inverse/generate_vectors.py" --check)
# #542: the five independent scalar-oracle deviations are re-derived from the
# signed-narrowing/wrap anchors of decode_spatial_scalar.cpp; a loosened
# anchor, a changed expected sample or a stale record turns this red.
add_test(NAME scalar_inverse_oracle_derivation_contract COMMAND "${Python3_EXECUTABLE}"
    -B "${CMAKE_SOURCE_DIR}/tests/test_issue542_scalar_oracle_derivation.py")
add_test(NAME scalar_inverse_replay_contract COMMAND "${Python3_EXECUTABLE}"
    "${CMAKE_SOURCE_DIR}/tests/test_scalar_inverse_replay.py" --probe $<TARGET_FILE:test_decode_spatial_scalar>)
set_tests_properties(scalar_inverse_vectors scalar_inverse_replay_contract
    PROPERTIES LABELS "scheduler;validation" TIMEOUT 120)
set_tests_properties(scalar_inverse_oracle_derivation_contract
    PROPERTIES LABELS "scheduler;validation" TIMEOUT 120)
set(HYPERCINE_SCALAR_ORACLE_ROOT "" CACHE PATH "Optional read-only original six-pair scalar corpus")
if(HYPERCINE_SCALAR_ORACLE_ROOT)
    add_test(NAME scalar_inverse_original_six_pairs COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_SOURCE_DIR}/tests/validate_decode_spatial_scalar.py"
        --probe $<TARGET_FILE:test_decode_spatial_scalar> --golden-dir "${HYPERCINE_SCALAR_ORACLE_ROOT}")
    set_tests_properties(scalar_inverse_original_six_pairs PROPERTIES TIMEOUT 300)
endif()
