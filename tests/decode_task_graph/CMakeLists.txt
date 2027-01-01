# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE.
add_library(hypercine_decode_task_graph STATIC ../../src/core/decode_task_graph.cpp)
target_compile_features(hypercine_decode_task_graph PUBLIC cxx_std_17)
set_target_properties(hypercine_decode_task_graph PROPERTIES CXX_EXTENSIONS OFF)
target_include_directories(hypercine_decode_task_graph PUBLIC ../../src/core)
target_link_libraries(hypercine_decode_task_graph PUBLIC Threads::Threads)
add_library(hypercine_decode_spatial_attachment STATIC
    ../../src/core/decode_s3_attachment.cpp
    ../../src/core/decode_s3_consumer.cpp
    ../../src/cpu/decode_spatial_scalar.cpp)
target_include_directories(hypercine_decode_spatial_attachment PRIVATE ../../src/cpu)
# #144 slice 3: MakeTemporalLowpassTask reuses the slice-2 descale unit, so
# the attachment library carries that dependency for every test that links it.
target_link_libraries(hypercine_decode_spatial_attachment PUBLIC
    hypercine_decode_task_graph hypercine_descale_research)
target_compile_features(hypercine_decode_spatial_attachment PUBLIC cxx_std_17)
# Test-only publication seam and wait observation (see decode_task_graph.h).
# It is a compile-time switch: a build without this definition has no seam.
if(HYPERCINE_BUILD_TESTS)
    target_compile_definitions(hypercine_decode_task_graph PRIVATE
        HYPERCINE_DECODE_TASK_GRAPH_TEST_HOOK=1)
endif()
if(HYPERCINE_BUILD_TESTS)
    enable_testing()
    add_executable(test_decoder_attachment_292 test_decoder_attachment_292.cpp)
    target_include_directories(test_decoder_attachment_292 PRIVATE ../../src/cpu)
    target_link_libraries(test_decoder_attachment_292 PRIVATE hypercine_decode_spatial_attachment)
    foreach(workers 1 2 4 16)
        add_test(NAME decoder_attachment_292_workers_${workers}
            COMMAND test_decoder_attachment_292 ${workers})
        set_tests_properties(decoder_attachment_292_workers_${workers}
            PROPERTIES TIMEOUT 30 LABELS "scheduler;s3")
    endforeach()
    find_package(Python3 QUIET COMPONENTS Interpreter)
    add_executable(replay_original_s3_144 replay_original_s3_144.cpp)
    target_include_directories(replay_original_s3_144 PRIVATE ../../src/cpu)
    target_link_libraries(replay_original_s3_144 PRIVATE hypercine_decode_spatial_attachment)
    set(HYPERCINE_S3_ORIGINAL_ROOT "" CACHE PATH "Optional immutable original six-pair S3 replay corpus")
    if(HYPERCINE_S3_ORIGINAL_ROOT AND NOT Python3_Interpreter_FOUND)
        message(FATAL_ERROR "Requested original S3 replay requires Python validation tooling")
    endif()
    if(Python3_Interpreter_FOUND)
        add_test(NAME s3_original_replay_protocol
            COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tests/test_spatial_attachment_replay_144.py"
                --probe $<TARGET_FILE:replay_original_s3_144>)
        set_tests_properties(s3_original_replay_protocol PROPERTIES TIMEOUT 120 LABELS "scheduler;validation")
        if(HYPERCINE_S3_ORIGINAL_ROOT)
            add_test(NAME s3_original_stage_144
                COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tests/validate_spatial_attachment_144.py"
                    --probe $<TARGET_FILE:replay_original_s3_144> --golden-dir "${HYPERCINE_S3_ORIGINAL_ROOT}")
            set_tests_properties(s3_original_stage_144 PROPERTIES TIMEOUT 300 LABELS "scheduler;original-stage")
        endif()
        # #144 slice 1: the documented descale rules are executable before any
        # C++ unit exists, so a later implementation cannot be graded against
        # itself. Losing this registration would silently restore that gap.
        add_test(NAME spatial_descale_contract
            COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tests/test_spatial_descale_contract.py")
        add_test(NAME spatial_descale_contract_optimized
            COMMAND "${Python3_EXECUTABLE}" -B -O "${PROJECT_SOURCE_DIR}/tests/test_spatial_descale_contract.py")
        # Each rule also has to be load-bearing in the shipped oracle, not only
        # distinguishable from a same-author alternative rule.
        add_test(NAME spatial_descale_contract_mutations
            COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tests/test_spatial_descale_contract_mutations.py")
        add_test(NAME spatial_descale_contract_mutations_optimized
            COMMAND "${Python3_EXECUTABLE}" -B -O "${PROJECT_SOURCE_DIR}/tests/test_spatial_descale_contract_mutations.py")
        set_tests_properties(spatial_descale_contract spatial_descale_contract_optimized
            spatial_descale_contract_mutations spatial_descale_contract_mutations_optimized
            PROPERTIES TIMEOUT 60 LABELS "scheduler;validation")
    endif()
    if(Python3_Interpreter_FOUND)
        add_test(NAME rca160_public_evidence
            COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tests/rca160/test_evidence.py")
        set_tests_properties(rca160_public_evidence PROPERTIES TIMEOUT 30 LABELS "validation;rca160")
        # #195 S4: the band-0 producer relation is re-derived from the wrapper
        # task-graph source; a loosened guard or a cited reference-tree path
        # turns this red. Registered here so the graph-only configuration and
        # the regular/standalone builds all see the same registration.
        add_test(NAME test_rca195_band0_relation_contract
            COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tests/test_rca195_band0_relation.py")
        set_tests_properties(test_rca195_band0_relation_contract
            PROPERTIES TIMEOUT 60 LABELS "validation")
    endif()
    add_executable(test_decode_task_graph ../test_decode_task_graph.cpp)
    target_link_libraries(test_decode_task_graph PRIVATE hypercine_decode_task_graph)
    foreach(workers 1 2 4 16)
        add_test(NAME decode_task_graph_workers_${workers} COMMAND test_decode_task_graph ${workers})
        # A test-process watchdog, NOT a promise to kill in-process C++ workers.
        set_tests_properties(decode_task_graph_workers_${workers} PROPERTIES TIMEOUT 30)
    endforeach()

    # Scheduler contract derived from RCA-195 (PR #197). Every rule is REQUIRED:
    # the executable prints HOLDS / BROKEN per rule and exits non-zero on any
    # unmet rule, so there is no path that prints PASS over a known shortfall.
    # Reporting a gap as a pass is the defect RCA-195 itself is about.
    #
    # The worker count is a real parameter, not decoration: 1 worker exercises
    # the inline serial order, 16 exercises contention over the single ready
    # queue. All four counts are required -- a concurrency rule proven only at
    # one width is an untested rule at the others.
    add_executable(test_scheduler_contract_195 ../test_scheduler_contract_195.cpp)
    target_link_libraries(test_scheduler_contract_195 PRIVATE hypercine_decode_task_graph)
    foreach(workers 1 2 4 16)
        add_test(NAME scheduler_contract_195_workers_${workers}
                 COMMAND test_scheduler_contract_195 ${workers})
        set_tests_properties(scheduler_contract_195_workers_${workers} PROPERTIES
            TIMEOUT 120
            PASS_REGULAR_EXPRESSION "SCHEDULER-CONTRACT PASS")
    endforeach()

    # #195 S3: the gate's own wait must not spin. wait_for() used
    # std::this_thread::yield(); it now parks on a condition variable
    # (tests/scheduler_wait_195.h). This measured Linux witness fails when the
    # spin is restored, while the scheduler contract rules above still HOLD.
    # getrusage is Linux/POSIX, so it is registered only on Linux.
    if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
        add_executable(test_scheduler_no_spin_195 test_scheduler_no_spin_195.cpp)
        target_link_libraries(test_scheduler_no_spin_195 PRIVATE Threads::Threads)
        add_test(NAME scheduler_no_spin_195 COMMAND test_scheduler_no_spin_195)
        set_tests_properties(scheduler_no_spin_195 PROPERTIES
            TIMEOUT 30
            PASS_REGULAR_EXPRESSION "S3-NO-SPIN PASS")
    endif()

    # T1/T2 gate for issues #144 and #195: topology rejected before the first
    # worker, versioned publication with release/acquire, bounded consumer wait
    # and a write-once error slot. A rule that does not hold exits non-zero.
    add_executable(test_scheduler_t1_t2_144 test_scheduler_t1_t2_144.cpp)
    target_link_libraries(test_scheduler_t1_t2_144 PRIVATE hypercine_decode_task_graph)
    # Same macro as the library, so the test sees set_publish_seam().
    target_compile_definitions(test_scheduler_t1_t2_144 PRIVATE
        HYPERCINE_DECODE_TASK_GRAPH_TEST_HOOK=1)
    foreach(workers 1 2 4 16)
        add_test(NAME scheduler_t1_t2_144_workers_${workers}
                 COMMAND test_scheduler_t1_t2_144 ${workers})
        set_tests_properties(scheduler_t1_t2_144_workers_${workers} PROPERTIES
            TIMEOUT 120
            PASS_REGULAR_EXPRESSION "SCHEDULER-T1T2 PASS")
    endforeach()

    # S2 output completion: a callback return is not a result. Completion is a
    # BufferVersion of this generation retained by the graph. Same worker matrix
    # as the T1/T2 gate. Synthetic only; no decoder integration.
    # S2 liveness (issue #195): run() returning is a drain, not a checkpoint.
    # Every fixture is an S2 topology shape already used by the gates above.
    # In both arms -- success (true) and abort (false) -- every node must be
    # terminal (Completed/Failed/Canceled) and quiescent() must hold at every
    # worker width. Removing the terminal/quiescent requirement must fail this
    # gate.
    add_executable(test_scheduler_progress_195 test_scheduler_progress_195.cpp)
    target_link_libraries(test_scheduler_progress_195 PRIVATE hypercine_decode_task_graph)
    foreach(workers 1 2 4 16)
        add_test(NAME scheduler_progress_195_workers_${workers}
                 COMMAND test_scheduler_progress_195 ${workers})
        set_tests_properties(scheduler_progress_195_workers_${workers} PROPERTIES
            TIMEOUT 120
            PASS_REGULAR_EXPRESSION "SCHEDULER-PROGRESS-195 PASS")
    endforeach()

    add_executable(test_scheduler_s2_output_144 test_scheduler_s2_output_144.cpp)
    target_link_libraries(test_scheduler_s2_output_144 PRIVATE hypercine_decode_task_graph)
    foreach(workers 1 2 4 16)
        add_test(NAME scheduler_s2_output_144_workers_${workers}
                 COMMAND test_scheduler_s2_output_144 ${workers})
        set_tests_properties(scheduler_s2_output_144_workers_${workers} PROPERTIES
            TIMEOUT 120
            PASS_REGULAR_EXPRESSION "SCHEDULER-S2-OUTPUT PASS")
    endforeach()

    # S3 signed-plane attachment (issues #144 / #195). Synthetic only:
    # typed extent, channel/band match, bounded wavelet5 consumer, and the
    # existing S2 publication rule. Not a GoPro/CFHD integration.
    # Removing the short-extent comparison must fail S3-extent-negative.
    add_executable(test_decode_s3_plane
        test_decode_s3_plane.cpp
        ../../src/core/decode_s3_consumer.cpp
        ../../src/cpu/decode_spatial_scalar.cpp)
    target_include_directories(test_decode_s3_plane PRIVATE ../../src/cpu)
    target_link_libraries(test_decode_s3_plane PRIVATE hypercine_decode_task_graph)
    add_test(NAME decode_s3_plane COMMAND test_decode_s3_plane)
    set_tests_properties(decode_s3_plane PROPERTIES
        TIMEOUT 30
        PASS_REGULAR_EXPRESSION "DECODE-S3 PASS")

    # S1 producer relation (issue #195). Synthetic only: the reported case is
    # a consumer that declares {band 1, band 0} and reads band 1 under the
    # name band 0. The typed overloads admit the declared producer key
    # instead of the ordinal. Removing that key admission (falling back to the
    # ordinal path) must turn S1-typed-band0 red.
    add_executable(test_scheduler_band0_relation_195 test_scheduler_band0_relation_195.cpp)
    target_link_libraries(test_scheduler_band0_relation_195
        PRIVATE hypercine_decode_task_graph)
    foreach(workers 1 2 4 16)
        add_test(NAME scheduler_band0_relation_195_workers_${workers}
                 COMMAND test_scheduler_band0_relation_195 ${workers})
        set_tests_properties(scheduler_band0_relation_195_workers_${workers} PROPERTIES
            TIMEOUT 120
            PASS_REGULAR_EXPRESSION "SCHEDULER-BAND0 PASS")
    endforeach()

    # #195 S5: full supported research-unit plane extents (480x270 bands,
    # 960x540 lowpass, padded 32-byte pitches) through the typed producer
    # relation. Not a 1080p/4K frame path and not a decoder integration.
    # Exit status alone decides: a PASS marker cannot mask a non-zero exit.
    add_executable(test_scheduler_full_plane_195 test_scheduler_full_plane_195.cpp)
    target_compile_definitions(test_scheduler_full_plane_195 PRIVATE
        HYPERCINE_DECODE_TASK_GRAPH_TEST_HOOK=1)
    target_link_libraries(test_scheduler_full_plane_195
        PRIVATE hypercine_decode_task_graph)
    foreach(workers 1 2 4 16)
        add_test(NAME scheduler_full_plane_195_workers_${workers}
                 COMMAND test_scheduler_full_plane_195 ${workers})
        set_tests_properties(scheduler_full_plane_195_workers_${workers} PROPERTIES
            TIMEOUT 120)
    endforeach()

    # T4 plane dependency (issue #144). Synthetic four-band edge plus the
    # generation budget. Not a decoder and not a fix for the #195 SDK races.
    # Guards: T4-EXTENT, T4-BUDGET, T4-KEY, T4-STALE, T4-IDENTITY, T4-GEOMETRY.
    add_executable(test_scheduler_t4_plane_144 test_scheduler_t4_plane_144.cpp)
    target_link_libraries(test_scheduler_t4_plane_144 PRIVATE hypercine_decode_task_graph)
    foreach(workers 1 2 4 8)
        add_test(NAME scheduler_t4_plane_144_workers_${workers}
                 COMMAND test_scheduler_t4_plane_144 ${workers})
        set_tests_properties(scheduler_t4_plane_144_workers_${workers} PROPERTIES
            TIMEOUT 120
            PASS_REGULAR_EXPRESSION "SCHEDULER-T4 PASS")
    endforeach()

    # T5 publication-after-decision (issue #144, after #275). The existing gates
    # prove a published buffer is unreadable after stop/error; none measures
    # whether the producer may still install a publication after that decision.
    # Guards: T5-A cancel, T5-B recorded error, T5-C plane form, T5-D empty record.
    # Removing the stop_/error_ admission from publish() must fail T5-A..C.
    add_executable(test_scheduler_t5_publish_after_stop_144
        test_scheduler_t5_publish_after_stop_144.cpp)
    target_link_libraries(test_scheduler_t5_publish_after_stop_144
        PRIVATE hypercine_decode_task_graph)
    foreach(workers 1 2 4 16)
        add_test(NAME scheduler_t5_publish_after_stop_144_workers_${workers}
                 COMMAND test_scheduler_t5_publish_after_stop_144 ${workers})
        set_tests_properties(scheduler_t5_publish_after_stop_144_workers_${workers} PROPERTIES
            TIMEOUT 120
            PASS_REGULAR_EXPRESSION "SCHEDULER-T5 PASS")
    endforeach()

    # #160 S3: synthetic premature band read. The existing publish seam holds a
    # band-0 publish_plane() after its payload record and before the version
    # release-store. A consumer without a band-0 completion requirement reads
    # the stale pre-existing plane; declaring band 0 as an input and waiting
    # removes the stale read. The broken-requirement arm restores it as the
    # induced positive control. Test-only; no decoder, SDK, corpus or upstream.
    add_executable(test_scheduler_premature_read_160
        test_scheduler_premature_read_160.cpp)
    target_compile_definitions(test_scheduler_premature_read_160 PRIVATE
        HYPERCINE_DECODE_TASK_GRAPH_TEST_HOOK=1)
    target_link_libraries(test_scheduler_premature_read_160
        PRIVATE hypercine_decode_task_graph)
    foreach(workers 2 4 16)
        add_test(NAME scheduler_premature_read_160_workers_${workers}
                 COMMAND test_scheduler_premature_read_160 ${workers})
        set_tests_properties(scheduler_premature_read_160_workers_${workers} PROPERTIES
            TIMEOUT 120
            PASS_REGULAR_EXPRESSION "SCHEDULER-160-S3 PASS")
    endforeach()

    # #144 slice 2: the private Descale2 unit, graded by the slice-1 rules.
    # Synthetic only; no decoder profile, SDK or GPU dependency. C++ tests, so
    # they stay outside the Python-interpreter guard.
    add_library(hypercine_descale_research STATIC
        ../../src/cpu/decode_spatial_descale.cpp)
    target_include_directories(hypercine_descale_research PUBLIC ../../src/cpu PRIVATE ../../src/core)
    target_compile_features(hypercine_descale_research PUBLIC cxx_std_17)
    set_target_properties(hypercine_descale_research PROPERTIES CXX_EXTENSIONS OFF)
    add_executable(test_decode_spatial_descale ../test_decode_spatial_descale.cpp)
    target_link_libraries(test_decode_spatial_descale
        PRIVATE hypercine_descale_research hypercine_decode_spatial_attachment
                hypercine_decode_task_graph)
    foreach(mode arithmetic rejection cancellation)
        add_test(NAME spatial_descale_${mode}
                 COMMAND test_decode_spatial_descale ${mode})
        set_tests_properties(spatial_descale_${mode} PROPERTIES
            TIMEOUT 120 LABELS "scheduler;validation")
    endforeach()
    foreach(workers 1 2 4 16)
        add_test(NAME spatial_descale_graph_workers_${workers}
                 COMMAND test_decode_spatial_descale ${workers})
        set_tests_properties(spatial_descale_graph_workers_${workers} PROPERTIES
            TIMEOUT 120 LABELS "scheduler;validation")
    endforeach()

    # #144 slice 3: the temporal attachment (wavelet4 bands 0..3 -> wavelet2
    # band 0) over the graph-owned plane publication. It reuses the slice-2
    # descale unit; losing any worker width would leave the fourth edge or a
    # mutant untested.
    add_executable(test_temporal_attachment_144 test_temporal_attachment_144.cpp)
    target_include_directories(test_temporal_attachment_144 PRIVATE ../../src/cpu)
    target_link_libraries(test_temporal_attachment_144
        PRIVATE hypercine_descale_research hypercine_decode_spatial_attachment
                hypercine_decode_task_graph)
    foreach(workers 1 2 4 16)
        add_test(NAME temporal_attachment_144_workers_${workers}
                 COMMAND test_temporal_attachment_144 ${workers})
        set_tests_properties(temporal_attachment_144_workers_${workers} PROPERTIES
            TIMEOUT 120 LABELS "scheduler;s3")
    endforeach()

    # #144 slice 4: the two-stage spatial->temporal generation budget. A real
    # admitted chain over three channels with padded 2 MiB inputs must fit the
    # 54 MiB ceiling, and the over-budget plane must be refused before the
    # copy. Losing any worker width would leave a chain or refusal untested.
    add_executable(test_scheduler_generation_budget_144
        test_scheduler_generation_budget_144.cpp)
    target_include_directories(test_scheduler_generation_budget_144 PRIVATE ../../src/cpu)
    target_link_libraries(test_scheduler_generation_budget_144
        PRIVATE hypercine_descale_research hypercine_decode_spatial_attachment
                hypercine_decode_task_graph)
    # PASS_REGULAR_EXPRESSION alone masks a non-zero exit once the marker
    # matches. Route these four through the wrapper that prints the marker only
    # after exit 0 and the marker hit (same gate as #653).
    foreach(workers 1 2 4 16)
        add_test(NAME scheduler_generation_budget_144_workers_${workers}
                 COMMAND "${CMAKE_COMMAND}"
                     "-DTEST_EXECUTABLE=$<TARGET_FILE:test_scheduler_generation_budget_144>"
                     "-DTEST_ARGUMENTS=${workers}"
                     "-DTEST_MARKER=SCHEDULER-GENERATION-BUDGET PASS"
                     "-DTEST_NAME=scheduler_generation_budget_144_workers_${workers}"
                     -P "${PROJECT_SOURCE_DIR}/cmake/require_success_marker.cmake")
        set_tests_properties(scheduler_generation_budget_144_workers_${workers} PROPERTIES
            TIMEOUT 180 LABELS "scheduler;validation"
            PASS_REGULAR_EXPRESSION "SCHEDULER-GENERATION-BUDGET PASS")
    endforeach()

    # #144 slice 5: cancellation and first-error precedence across a chain of
    # two stages. T5 covers one stage; this covers cancel between stages, a
    # failed producer that published, sticky first error and the worker join.
    # Losing any worker width would leave a chain ordering untested.
    add_executable(test_scheduler_t6_chain_144 test_scheduler_t6_chain_144.cpp)
    target_link_libraries(test_scheduler_t6_chain_144
        PRIVATE hypercine_decode_task_graph)
    # Same exit-zero-checking marker wrapper as the generation-budget gate:
    # a T6 binary that prints PASS and exits 1 must fail CTest.
    foreach(workers 1 2 4 16)
        add_test(NAME scheduler_t6_chain_144_workers_${workers}
                 COMMAND "${CMAKE_COMMAND}"
                     "-DTEST_EXECUTABLE=$<TARGET_FILE:test_scheduler_t6_chain_144>"
                     "-DTEST_ARGUMENTS=${workers}"
                     "-DTEST_MARKER=SCHEDULER-T6 PASS"
                     "-DTEST_NAME=scheduler_t6_chain_144_workers_${workers}"
                     -P "${PROJECT_SOURCE_DIR}/cmake/require_success_marker.cmake")
        set_tests_properties(scheduler_t6_chain_144_workers_${workers} PROPERTIES
            TIMEOUT 120 LABELS "scheduler;validation"
            PASS_REGULAR_EXPRESSION "SCHEDULER-T6 PASS")
    endforeach()
endif()
