cmake_minimum_required(VERSION 3.16...3.31)
project(HyperCine VERSION 0.1.0 LANGUAGES C CXX)

execute_process(COMMAND git rev-parse HEAD WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR} OUTPUT_VARIABLE HYPERCINE_SOURCE_COMMIT OUTPUT_STRIP_TRAILING_WHITESPACE ERROR_QUIET)
if(NOT HYPERCINE_SOURCE_COMMIT)
    set(HYPERCINE_SOURCE_COMMIT unknown)
endif()
execute_process(COMMAND git status --porcelain WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR} OUTPUT_VARIABLE HYPERCINE_SOURCE_STATUS OUTPUT_STRIP_TRAILING_WHITESPACE ERROR_QUIET)
if(HYPERCINE_SOURCE_STATUS)
    set(HYPERCINE_SOURCE_DIRTY true)
else()
    set(HYPERCINE_SOURCE_DIRTY false)
endif()

set(CMAKE_C_STANDARD 11)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

# Global options
option(HYPERCINE_BUILD_UPSTREAM "Build upstream CineForm SDK reference components" ON)
option(HYPERCINE_BUILD_TESTS "Build HyperCine reference tests" ON)
option(HYPERCINE_BUILD_BENCHMARKS "Build HyperCine benchmark tool" ON)
option(HYPERCINE_ENABLE_CUDA "Enable CUDA acceleration backends" OFF)
option(HYPERCINE_CUDA_TEST_FAULT_INJECTION "Compile test-only CUDA fault-injection hooks into the CUDA path" OFF)
option(HYPERCINE_ENABLE_METAL "Enable experimental Apple Metal FilmScan3 frontend" OFF)
option(HYPERCINE_ENABLE_OPENCL "Enable experimental OpenCL stage frontend" OFF)
option(HYPERCINE_ENABLE_VULKAN_S23_QUALIFICATION "Register the named Linux NVIDIA A2/Mesa S23 test; requires HYPERCINE_S23_QUALIFIED_ENV=device=22 at test time" OFF)
option(HYPERCINE_BUILD_QUALITY_STATE_ONLY "Build only the portable quality-state calculator and its tests" OFF)
# Declared here, ahead of the CUDA configure block, so the policy guards below can
# see it. The standalone path itself still lives further down; only the option
# declaration moved.
option(HYPERCINE_BUILD_STANDALONE "Build experimental SDK-free fixed-profile encoder" OFF)

# The fault-injection seam is compiled into hypercine_wavelet only to qualify
# the CUDA allocation/error paths. That artifact is test-instrumented, so an
# ON configuration must actually have the SDK-backed test tree and its required
# qualification entry; otherwise reject it instead of emitting an unqualified
# instrumented library.
if(HYPERCINE_CUDA_TEST_FAULT_INJECTION)
    if(NOT HYPERCINE_ENABLE_CUDA)
        message(FATAL_ERROR
            "HYPERCINE_CUDA_TEST_FAULT_INJECTION=ON requires HYPERCINE_ENABLE_CUDA=ON")
    endif()
    if(NOT HYPERCINE_BUILD_TESTS)
        message(FATAL_ERROR
            "HYPERCINE_CUDA_TEST_FAULT_INJECTION=ON builds a test-instrumented library; "
            "enable HYPERCINE_BUILD_TESTS=ON or build without fault injection")
    endif()
    if(HYPERCINE_BUILD_STANDALONE)
        message(FATAL_ERROR
            "HYPERCINE_CUDA_TEST_FAULT_INJECTION=ON is qualified only in the SDK-backed "
            "test tree; use HYPERCINE_BUILD_STANDALONE=OFF")
    endif()
endif()

# Policy guards run BEFORE CUDA compiler detection, and that ordering is the point.
# If detection ran first, a host without nvcc would fail with "no CUDA compiler was
# detected", which masks the real reason the configuration is unsupported. The
# contract tests assert the specific message, so the specific reason has to be the
# one that surfaces.
if(HYPERCINE_BUILD_QUALITY_STATE_ONLY AND
   (HYPERCINE_BUILD_STANDALONE OR HYPERCINE_ENABLE_CUDA OR HYPERCINE_ENABLE_METAL OR
    HYPERCINE_ENABLE_VULKAN OR HYPERCINE_ENABLE_OPENCL OR HYPERCINE_REQUIRE_EXTERNAL_DECODE))
    message(FATAL_ERROR
        "Quality-state-only cannot satisfy standalone, CUDA, Metal, Vulkan, OpenCL or external decode requests")
endif()
if(HYPERCINE_ENABLE_CUDA AND NOT HYPERCINE_BUILD_UPSTREAM AND NOT HYPERCINE_BUILD_STANDALONE)
    message(FATAL_ERROR
        "CUDA requires HYPERCINE_BUILD_UPSTREAM=ON outside SDK-free standalone mode; hypercine_wavelet still depends on frozen SDK encoder symbols")
endif()

# Configure CUDA before the standalone early-return path. The standalone
# FilmScan3 target below deliberately uses only HyperCine's SDK-free scalar
# frontend/writer and CUDA wavelet sources; it never links the GoPro wrapper.
if(HYPERCINE_ENABLE_CUDA)
    include(CheckLanguage)
    check_language(CUDA)
    if(NOT CMAKE_CUDA_COMPILER AND DEFINED ENV{CUDA_PATH})
        if(EXISTS "$ENV{CUDA_PATH}/bin/nvcc.exe")
            set(CMAKE_CUDA_COMPILER "$ENV{CUDA_PATH}/bin/nvcc.exe" CACHE FILEPATH "CUDA compiler" FORCE)
        elseif(EXISTS "$ENV{CUDA_PATH}/bin/nvcc")
            set(CMAKE_CUDA_COMPILER "$ENV{CUDA_PATH}/bin/nvcc" CACHE FILEPATH "CUDA compiler" FORCE)
        endif()
    endif()
    if(CMAKE_CUDA_COMPILER)
        if(NOT DEFINED CMAKE_CUDA_ARCHITECTURES OR "${CMAKE_CUDA_ARCHITECTURES}" STREQUAL "")
            set(CMAKE_CUDA_ARCHITECTURES native CACHE STRING "Target CUDA architectures" FORCE)
        endif()
        enable_language(CUDA)
        set(CMAKE_CUDA_STANDARD 17)
        set(CMAKE_CUDA_STANDARD_REQUIRED ON)
        # Refuse a split toolchain now, not as an 'undefined reference to
        # __cxa_call_terminate' during the link of the whole tree. The check runs
        # after language enablement because nvcc reports its host compiler only
        # then, and before any target is generated.
        include("${CMAKE_CURRENT_SOURCE_DIR}/cmake/cuda_host_compiler.cmake")
        if(CMAKE_CUDA_HOST_COMPILER)
            set(hypercine_cuda_host_compiler "${CMAKE_CUDA_HOST_COMPILER}")
        else()
            set(hypercine_cuda_host_compiler "${CMAKE_CUDA_HOST_LINK_LAUNCHER}")
        endif()
        hypercine_require_consistent_cuda_host_compiler(
            "${CMAKE_CXX_COMPILER_ID}" "${CMAKE_CXX_COMPILER_VERSION}"
            "${CMAKE_CUDA_HOST_COMPILER_ID}" "${CMAKE_CUDA_HOST_COMPILER_VERSION}"
            "${hypercine_cuda_host_compiler}")
        message(STATUS "CUDA enabled. Compiler: ${CMAKE_CUDA_COMPILER} (Version: ${CMAKE_CUDA_COMPILER_VERSION}, Architectures: ${CMAKE_CUDA_ARCHITECTURES}, host ${CMAKE_CUDA_HOST_COMPILER_ID} ${CMAKE_CUDA_HOST_COMPILER_VERSION})")
    else()
        message(FATAL_ERROR "HYPERCINE_ENABLE_CUDA is ON, but no CUDA compiler was detected on this system.")
    endif()
endif()

function(hypercine_register_quality_state_corpus_contracts)
    set(test_file "${PROJECT_SOURCE_DIR}/tests/test_quality_state_corpus.py")
    add_test(NAME quality_state_corpus_contract COMMAND "${Python3_EXECUTABLE}" -B "${test_file}")
    add_test(NAME quality_state_corpus_contract_optimized
        COMMAND "${Python3_EXECUTABLE}" -B -O "${test_file}")
    set_tests_properties(quality_state_corpus_contract quality_state_corpus_contract_optimized
        PROPERTIES LABELS "quality;oracle-contract" TIMEOUT 30)
endfunction()

# #111 S6: the claim/approval interpretation matrix must stay consistent with
# itself and with its Markdown companion. Registered only when tests and a
# Python interpreter are both enabled.
function(hypercine_register_claim_approval_matrix_contracts)
    set(test_file "${PROJECT_SOURCE_DIR}/ci/test_claim_approval_matrix.py")
    add_test(NAME claim_approval_matrix_contract
        COMMAND "${Python3_EXECUTABLE}" -B "${test_file}")
    add_test(NAME claim_approval_matrix_contract_optimized
        COMMAND "${Python3_EXECUTABLE}" -B -O "${test_file}")
    set_tests_properties(claim_approval_matrix_contract claim_approval_matrix_contract_optimized
        PROPERTIES LABELS "validation;claim-approval" TIMEOUT 30)
endfunction()

# SDK-free contracts, registered by both the regular test tree and the
# standalone build, which returns before add_subdirectory(tests). Kept in one
# function so the two build modes cannot drift apart.
function(hypercine_register_sdk_free_contracts)
    # Isolated C++17 dialect capability proof independent of Python and runtime codec.
    add_executable(test_dialect_capability_proof
        "${PROJECT_SOURCE_DIR}/internal/contract_proofs/dialect_capability/test_contract.cpp")
    add_test(NAME dialect_capability_proof COMMAND test_dialect_capability_proof)

    find_package(Python3 REQUIRED COMPONENTS Interpreter)
    hypercine_register_quality_state_corpus_contracts()
    include("${PROJECT_SOURCE_DIR}/cmake/vc5_contract_inventory.cmake")
    hypercine_require_vc5_contract_files("${PROJECT_SOURCE_DIR}")
    add_test(NAME test_vc5_inspect COMMAND "${Python3_EXECUTABLE}" -B
        "${PROJECT_SOURCE_DIR}/tests/test_vc5_inspect.py")
    add_test(NAME test_vc5_inspect_optimized COMMAND "${Python3_EXECUTABLE}" -B -O
        "${PROJECT_SOURCE_DIR}/tests/test_vc5_inspect.py")
    add_test(NAME test_vc5_inspect_mutations COMMAND "${Python3_EXECUTABLE}" -B
        "${PROJECT_SOURCE_DIR}/tests/test_vc5_inspect_mutations.py")
    add_test(NAME test_vc5_synthetic_ledger COMMAND "${Python3_EXECUTABLE}" -B
        "${PROJECT_SOURCE_DIR}/tests/test_vc5_synthetic_ledger.py")
    add_test(NAME test_vc5_synthetic_ledger_optimized COMMAND "${Python3_EXECUTABLE}" -B -O
        "${PROJECT_SOURCE_DIR}/tests/test_vc5_synthetic_ledger.py")
    add_test(NAME test_vc5_inspect_mutations_optimized COMMAND "${Python3_EXECUTABLE}" -B -O
        "${PROJECT_SOURCE_DIR}/tests/test_vc5_inspect_mutations.py")
    set_tests_properties(test_vc5_inspect test_vc5_inspect_optimized
        test_vc5_inspect_mutations test_vc5_inspect_mutations_optimized
        test_vc5_synthetic_ledger test_vc5_synthetic_ledger_optimized
        PROPERTIES LABELS "validation;vc5-structure" TIMEOUT 30)
    set_tests_properties(test_vc5_synthetic_ledger test_vc5_synthetic_ledger_optimized
        PROPERTIES TIMEOUT 360)
    add_test(NAME test_vc5_artifact_scan COMMAND "${Python3_EXECUTABLE}" -B
        "${PROJECT_SOURCE_DIR}/tests/test_vc5_artifact_scan.py")
    add_test(NAME test_vc5_artifact_scan_optimized COMMAND "${Python3_EXECUTABLE}" -B -O
        "${PROJECT_SOURCE_DIR}/tests/test_vc5_artifact_scan.py")
    add_test(NAME test_vc5_artifact_scan_mutations COMMAND "${Python3_EXECUTABLE}" -B
        "${PROJECT_SOURCE_DIR}/tests/test_vc5_artifact_scan_mutations.py")
    add_test(NAME test_vc5_artifact_scan_mutations_optimized COMMAND "${Python3_EXECUTABLE}" -B -O
        "${PROJECT_SOURCE_DIR}/tests/test_vc5_artifact_scan_mutations.py")
    set_tests_properties(test_vc5_artifact_scan test_vc5_artifact_scan_optimized
        test_vc5_artifact_scan_mutations test_vc5_artifact_scan_mutations_optimized
        PROPERTIES LABELS "validation;vc5-structure" TIMEOUT 30)
    set_tests_properties(test_vc5_artifact_scan_mutations
        test_vc5_artifact_scan_mutations_optimized PROPERTIES TIMEOUT 45)
    add_test(NAME s26_s25_output_parser COMMAND "${Python3_EXECUTABLE}" -B
        "${PROJECT_SOURCE_DIR}/tests/test_s26_s25_output_parser.py")
    add_test(NAME s26_s25_output_parser_optimized COMMAND "${Python3_EXECUTABLE}" -B -O
        "${PROJECT_SOURCE_DIR}/tests/test_s26_s25_output_parser.py")
    set_tests_properties(s26_s25_output_parser s26_s25_output_parser_optimized
        PROPERTIES LABELS "validation;s26-llvmpipe-parser" TIMEOUT 30)
    # S27: the llvmpipe ceilings lane and its S26 predecessor share one
    # explicit opt-in. Default configurations register neither; an explicit
    # invalid/missing ICD stays registered and fails closed at run time.
    add_test(NAME s27_llvmpipe_inventory COMMAND "${Python3_EXECUTABLE}" -B
        "${PROJECT_SOURCE_DIR}/tests/test_s27_llvmpipe_inventory.py")
    add_test(NAME s27_llvmpipe_inventory_optimized COMMAND "${Python3_EXECUTABLE}" -B -O
        "${PROJECT_SOURCE_DIR}/tests/test_s27_llvmpipe_inventory.py")
    set_tests_properties(s27_llvmpipe_inventory s27_llvmpipe_inventory_optimized
        PROPERTIES LABELS "validation;s27-llvmpipe-inventory" TIMEOUT 120)
    # S28: the A2 ceilings controls are pure-Python contract checks and stay
    # registered unconditionally; the hardware ceiling test itself is gated
    # on an explicit HYPERCINE_A2_ICD opt-in above.
    add_test(NAME s28_a2_ceilings_controls COMMAND "${Python3_EXECUTABLE}" -B
        "${PROJECT_SOURCE_DIR}/tests/test_vulkan_host_cached_memory_4k_a2_ceilings_controls.py")
    add_test(NAME s28_a2_ceilings_controls_optimized COMMAND "${Python3_EXECUTABLE}" -B -O
        "${PROJECT_SOURCE_DIR}/tests/test_vulkan_host_cached_memory_4k_a2_ceilings_controls.py")
    set_tests_properties(s28_a2_ceilings_controls s28_a2_ceilings_controls_optimized
        PROPERTIES LABELS "validation;s28-a2-controls" TIMEOUT 120)
    # S29: wrapper and opt-in inventory controls are pure-Python contract
    # checks and stay registered unconditionally; the two-device hardware proof
    # itself is gated on the explicit A2 + llvmpipe ICD opt-ins above.
    add_test(NAME s29_host_memory_type_controls COMMAND "${Python3_EXECUTABLE}" -B
        "${PROJECT_SOURCE_DIR}/tests/test_vulkan_host_memory_type_controls.py")
    add_test(NAME s29_host_memory_type_controls_optimized COMMAND "${Python3_EXECUTABLE}" -B -O
        "${PROJECT_SOURCE_DIR}/tests/test_vulkan_host_memory_type_controls.py")
    set_tests_properties(s29_host_memory_type_controls s29_host_memory_type_controls_optimized
        PROPERTIES LABELS "validation;s29-host-memory-controls" TIMEOUT 120)
    # #259: the CUDA multigeometry test reads the two tool paths from its
    # environment. Pin the actual registration contract without CUDA or a GPU.
    add_test(NAME cuda_multigeometry_tools_registration COMMAND "${Python3_EXECUTABLE}" -B
        "${PROJECT_SOURCE_DIR}/tests/test_cuda_multigeometry_tools_registration.py")
    add_test(NAME cuda_multigeometry_tools_registration_optimized COMMAND "${Python3_EXECUTABLE}" -B -O
        "${PROJECT_SOURCE_DIR}/tests/test_cuda_multigeometry_tools_registration.py")
    set_tests_properties(cuda_multigeometry_tools_registration
        cuda_multigeometry_tools_registration_optimized
        PROPERTIES LABELS "validation;cuda;registration-contract" TIMEOUT 120)
    # #381: the oracle subprocess and privacy controls are mandatory in both
    # Python modes; actual Debian identity remains host-dependent, never fake PASS.
    if(NOT EXISTS "${PROJECT_SOURCE_DIR}/tests/test_ffmpeg_oracle_qualification.py" OR
       NOT EXISTS "${PROJECT_SOURCE_DIR}/tests/qualify_ffmpeg_oracle.py")
        message(FATAL_ERROR "Required FFmpeg oracle qualification source missing")
    endif()
    add_test(NAME ffmpeg_oracle_process_contract
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tests/test_ffmpeg_oracle_qualification.py")
    add_test(NAME ffmpeg_oracle_process_contract_optimized
        COMMAND "${Python3_EXECUTABLE}" -B -O "${PROJECT_SOURCE_DIR}/tests/test_ffmpeg_oracle_qualification.py")
    set_tests_properties(ffmpeg_oracle_process_contract
        ffmpeg_oracle_process_contract_optimized PROPERTIES
        LABELS "validation;reference-oracle" TIMEOUT 120)
    # Issue #10 slice 2: the committed corpus manifests must stay schema-conform.
    # Runner-free: reads only the committed JSON; HYPERCINE_REFERENCE_CORPUS_ROOT
    # optionally enables the artifact existence and byte-length checks. Registered
    # here so the standalone build does not return without these two tests.
    add_test(NAME reference_corpus_manifest_contract
        COMMAND "${Python3_EXECUTABLE}" -B
            "${PROJECT_SOURCE_DIR}/tests/test_reference_corpus_manifest.py")
    add_test(NAME reference_corpus_manifest_contract_optimized
        COMMAND "${Python3_EXECUTABLE}" -B -O
            "${PROJECT_SOURCE_DIR}/tests/test_reference_corpus_manifest.py")
    set_tests_properties(reference_corpus_manifest_contract
        reference_corpus_manifest_contract_optimized
        PROPERTIES LABELS "validation;reference-oracle" TIMEOUT 120)
    # Issue #23 slice L2: the committed Windows corpus manifests are validated
    # as data without a golden archive, encoder, or Windows binary. 128x128
    # frames remain NOT_ORACLE; the runner reads only the committed JSON.
    add_test(NAME filmscan3_corpus_manifest
        COMMAND "${Python3_EXECUTABLE}" -B
            "${PROJECT_SOURCE_DIR}/tests/test_filmscan3_corpus_manifest.py")
    set_tests_properties(filmscan3_corpus_manifest PROPERTIES
        LABELS "validation;reference-oracle" TIMEOUT 120)
    set(contracts "${PROJECT_SOURCE_DIR}/tests")
    foreach(required_file IN ITEMS
            "${PROJECT_SOURCE_DIR}/tests/test_compat_qualification.py"
            "${PROJECT_SOURCE_DIR}/tools/compat_qualification.py"
            "${PROJECT_SOURCE_DIR}/tools/compat_process.py"
            "${PROJECT_SOURCE_DIR}/tools/metal_packet_capture.py"
            "${PROJECT_SOURCE_DIR}/tests/test_metal_packet_capture.py"
            "${PROJECT_SOURCE_DIR}/docs/validation/metal-packet-capture-381-20261117.json"
            "${PROJECT_SOURCE_DIR}/docs/validation/metal-packet-capture-381-20261118.json"
            "${PROJECT_SOURCE_DIR}/tests/compatibility/matrix.json"
            "${PROJECT_SOURCE_DIR}/tests/compatibility/matrix-windows-ffmpeg-9.0.2.json"
            "${PROJECT_SOURCE_DIR}/tests/test_compat_windows_matrix.py")
        if(NOT EXISTS "${required_file}" OR IS_DIRECTORY "${required_file}")
            message(FATAL_ERROR "Required compatibility contract file missing: ${required_file}")
        endif()
    endforeach()
    add_test(NAME compat_qualification_matrix
        COMMAND "${Python3_EXECUTABLE}" -B "${contracts}/test_compat_qualification.py")
    add_test(NAME compat_qualification_matrix_optimized
        COMMAND "${Python3_EXECUTABLE}" -B -O "${contracts}/test_compat_qualification.py")
    add_test(NAME compat_qualification_committed_matrix
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/compat_qualification.py"
            --verify "${contracts}/compatibility/matrix.json" --fixtures "${contracts}/fixtures")
    set_tests_properties(compat_qualification_matrix compat_qualification_matrix_optimized
        compat_qualification_committed_matrix PROPERTIES LABELS "contract" TIMEOUT 300)
    # #381: the Windows FFmpeg 9.0.2 record is re-derived, never regenerated.
    add_test(NAME compat_qualification_windows_record
        COMMAND "${Python3_EXECUTABLE}" -B "${contracts}/test_compat_windows_matrix.py")
    add_test(NAME compat_qualification_windows_record_optimized
        COMMAND "${Python3_EXECUTABLE}" -B -O "${contracts}/test_compat_windows_matrix.py")
    set_tests_properties(compat_qualification_windows_record
        compat_qualification_windows_record_optimized PROPERTIES
        LABELS "contract" TIMEOUT 120)
    # #34 S6: fixed-function video ASIC adapters (NVENC/AMF/oneVPL/VideoToolbox)
    # stay outside the CFHD sample path. The contract binds the architecture
    # page to tests/compatibility/asic-boundary.json and scans the product and
    # sample roots for the declared factory identifiers; no hardware needed.
    foreach(required_file IN ITEMS
            "${PROJECT_SOURCE_DIR}/tests/test_media_asic_boundary.py"
            "${PROJECT_SOURCE_DIR}/tests/compatibility/asic-boundary.json"
            "${PROJECT_SOURCE_DIR}/docs/architecture/MEDIA_ASIC_BOUNDARY.md")
        if(NOT EXISTS "${required_file}" OR IS_DIRECTORY "${required_file}")
            message(FATAL_ERROR "Required media ASIC boundary contract file missing: ${required_file}")
        endif()
    endforeach()
    add_test(NAME media_asic_boundary_contract
        COMMAND "${Python3_EXECUTABLE}" -B "${contracts}/test_media_asic_boundary.py")
    add_test(NAME media_asic_boundary_contract_optimized
        COMMAND "${Python3_EXECUTABLE}" -B -O "${contracts}/test_media_asic_boundary.py")
    set_tests_properties(media_asic_boundary_contract media_asic_boundary_contract_optimized
        PROPERTIES LABELS "architecture;contract;validation" TIMEOUT 120)
    # #381: one bounded decoded-pixel capture of the committed Metal packet.
    add_test(NAME metal_packet_capture_contract
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tests/test_metal_packet_capture.py")
    add_test(NAME metal_packet_capture_contract_optimized
        COMMAND "${Python3_EXECUTABLE}" -B -O "${PROJECT_SOURCE_DIR}/tests/test_metal_packet_capture.py")
    add_test(NAME metal_packet_capture_evidence
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/metal_packet_capture.py"
            --verify "${PROJECT_SOURCE_DIR}/docs/validation/metal-packet-capture-381-20261118.json"
            --packet "${contracts}/fixtures/macos-filmscan3/flat.cfhd"
            --manifest "${contracts}/fixtures/macos-filmscan3/manifest.json")
    set_tests_properties(metal_packet_capture_contract metal_packet_capture_contract_optimized
        metal_packet_capture_evidence PROPERTIES LABELS "contract" TIMEOUT 120)
    # #363: a clean checkout is not proof of an unchanged committed SDK.
    add_test(NAME upstream_immutable
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/ci/check_upstream_immutable.py"
            --repo "${PROJECT_SOURCE_DIR}")
    add_test(NAME upstream_immutable_guardrails
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/ci/test_upstream_immutable.py")
    set_tests_properties(upstream_immutable upstream_immutable_guardrails PROPERTIES
        LABELS "validation;reference-oracle" TIMEOUT 120)
    add_test(NAME windows_sdk_corpus_contract
        COMMAND "${Python3_EXECUTABLE}" -B "${contracts}/test_windows_sdk_corpus.py")
    add_test(NAME windows_sdk_snapshot_contract
        COMMAND "${Python3_EXECUTABLE}" -B "${contracts}/test_windows_sdk_snapshots.py")
    add_test(NAME windows_sdk_snapshot_optimized
        COMMAND "${Python3_EXECUTABLE}" -B -O "${contracts}/test_windows_sdk_snapshots.py")
    set_tests_properties(windows_sdk_corpus_contract windows_sdk_snapshot_contract
        windows_sdk_snapshot_optimized PROPERTIES LABELS "validation;reference-oracle" TIMEOUT 120)
    # The P6 replay gates consume a corpus artifact after verifying it and hand
    # the encoder child its inputs. Both must use the verified snapshot, so
    # these controls are mandatory rather than corpus-dependent.
    add_test(NAME p6_sdk_snapshot_contract
        COMMAND "${Python3_EXECUTABLE}" -B "${contracts}/test_p6_sdk_snapshot.py")
    add_test(NAME p6_sdk_snapshot_optimized
        COMMAND "${Python3_EXECUTABLE}" -B -O "${contracts}/test_p6_sdk_snapshot.py")
    set_tests_properties(p6_sdk_snapshot_contract p6_sdk_snapshot_optimized
        PROPERTIES LABELS "validation;reference-oracle;negative-control" TIMEOUT 120)
    # #364: the SDK gap generator must consume from the snapshot it verified.
    add_test(NAME sdk_gap_corpus_snapshot_contract
        COMMAND "${Python3_EXECUTABLE}" -B "${contracts}/test_sdk_gap_corpus_snapshot.py")
    add_test(NAME sdk_gap_corpus_snapshot_optimized
        COMMAND "${Python3_EXECUTABLE}" -B -O "${contracts}/test_sdk_gap_corpus_snapshot.py")
    set_tests_properties(sdk_gap_corpus_snapshot_contract sdk_gap_corpus_snapshot_optimized
        PROPERTIES LABELS "validation;reference-oracle" TIMEOUT 120)
    add_test(NAME qualification_report_contract
        COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/ci/test_summarize_qualification.py")
    set_tests_properties(qualification_report_contract PROPERTIES LABELS "validation;reference-oracle")
    add_test(NAME windows_reference_process_contract
        COMMAND "${Python3_EXECUTABLE}" -B "${contracts}/test_windows_reference_process.py")
    set_tests_properties(windows_reference_process_contract PROPERTIES LABELS "validation;reference-oracle")
    add_test(NAME cuda_output_dir_platform_contract
        COMMAND "${Python3_EXECUTABLE}" -B "${contracts}/test_cuda_output_dir_platform.py")
    add_test(NAME test_reference_release_inventory
        COMMAND "${Python3_EXECUTABLE}" "${contracts}/test_reference_release.py")
    set_tests_properties(test_reference_release_inventory PROPERTIES LABELS "reference-oracle")
    add_test(NAME test_compare_sdk_oracle
        COMMAND "${Python3_EXECUTABLE}" "${contracts}/test_compare_sdk_oracle.py")
    add_test(NAME test_compare_sdk_oracle_optimized
        COMMAND "${Python3_EXECUTABLE}" -B -O "${contracts}/test_compare_sdk_oracle.py")
    set_tests_properties(test_compare_sdk_oracle test_compare_sdk_oracle_optimized
        PROPERTIES LABELS "reference-oracle")
    # Synthetic generation measurement controls; no codec qualification implied.
    add_test(NAME test_generation_control
        COMMAND "${Python3_EXECUTABLE}" -B "${contracts}/test_generation_control.py")
    add_test(NAME test_generation_control_optimized
        COMMAND "${Python3_EXECUTABLE}" -B -O "${contracts}/test_generation_control.py")
    set_tests_properties(test_generation_control test_generation_control_optimized
        PROPERTIES LABELS "validation;quality-control" TIMEOUT 900)
    # Recorded RCA-159 band-0 witness (#234). Recomputed statistics and the
    # sanitized records only; no private corpus and no GPU are involved.
    add_test(NAME test_rca159_witness_contract
        COMMAND "${Python3_EXECUTABLE}" "${contracts}/test_rca159_witness.py")
    set_tests_properties(test_rca159_witness_contract PROPERTIES LABELS "validation")
    # RCA-160 all-channel readiness contract. Re-derives the source facts the
    # 2026-10-28 report rests on from the frozen tree; mutates scratch copies to
    # prove each claim can fail. No decode, no packet, no GPU.
    add_test(NAME test_rca160_all_channel_contract
        COMMAND "${Python3_EXECUTABLE}" -B "${contracts}/test_rca160_all_channel_contract.py")
    set_tests_properties(test_rca160_all_channel_contract PROPERTIES LABELS "validation")
    # #160: independent arithmetic recomputation of the now-committed public
    # 28-call and 96-call ledgers. Missing files are an explicit CTest FAIL.
    add_test(NAME test_rca160_ledger_audit
        COMMAND "${Python3_EXECUTABLE}" -B "${contracts}/test_rca160_ledger_audit.py")
    set_tests_properties(test_rca160_ledger_audit PROPERTIES LABELS "validation;recorded-ledger")
    # #161 decision board (slice N2). Binds every board row and its evidence
    # line to the unchanged recorded-ledger audit; no decode or GPU.
    add_test(NAME test_rca161_board_contract
        COMMAND "${Python3_EXECUTABLE}" -B "${contracts}/rca161/test_board_contract.py")
    set_tests_properties(test_rca161_board_contract PROPERTIES LABELS "validation")
    # #161 hash-domain literals (slice N3). Binds each board digest to exactly
    # one domain literal and its witness line; mutates scratch copies. No decode.
    add_test(NAME test_rca161_domain_literals_contract
        COMMAND "${Python3_EXECUTABLE}" -B "${contracts}/rca161/test_domain_literals.py")
    set_tests_properties(test_rca161_domain_literals_contract PROPERTIES LABELS "validation")
    # #161 blocked matrix (slice N4). Keeps the private-corpus replay blocked
    # in every environment and binds the recorded arm rates to their sources;
    # mutates scratch copies to prove each claim can fail. No decode or GPU.
    add_test(NAME test_rca161_blocked_matrix_contract
        COMMAND "${Python3_EXECUTABLE}" -B "${contracts}/rca161/test_blocked_matrix.py")
    set_tests_properties(test_rca161_blocked_matrix_contract PROPERTIES LABELS "validation")
    # #161 gate boundaries (slice N5). Records #120/#195/#187/#2/#13/#16 and
    # the separate #157-#160 lanes; rejects forbidden claim tokens and mutates
    # scratch copies to prove each claim can fail. No decode or GPU.
    add_test(NAME test_rca161_gate_claims_contract
        COMMAND "${Python3_EXECUTABLE}" -B "${contracts}/rca161/test_gate_claims.py")
    set_tests_properties(test_rca161_gate_claims_contract PROPERTIES LABELS "validation")
    # #161 worker-path anchor contract. Pins the single TAG_CPU_MAX parse site
    # and the capabilities -> entropy pool -> threading chain in the frozen
    # tree; mutates scratch copies to prove each claim can fail. No decode.
    add_test(NAME test_rca160_worker_anchor_contract
        COMMAND "${Python3_EXECUTABLE}" -B "${contracts}/rca160/test_worker_anchor.py")
    set_tests_properties(test_rca160_worker_anchor_contract PROPERTIES LABELS "validation")
    # CUDA host-compiler consistency. A C++ front end newer than nvcc's host
    # compiler cannot link its own objects, because nvcc puts the host compiler's
    # libstdc++ first (`undefined reference to __cxa_call_terminate`). The guard in
    # cmake/cuda_host_compiler.cmake refuses that configuration; this contract
    # proves the refusal happens at configure time and only for that pair.
    add_test(NAME test_cuda_host_compiler_contract
        COMMAND "${Python3_EXECUTABLE}" -B "${contracts}/../ci/test_cuda_host_compiler.py")
    set_tests_properties(test_cuda_host_compiler_contract PROPERTIES
        LABELS "validation;toolchain" TIMEOUT 900)
    # Issue #10 slice 1: bind README reference-corpus claims to committed metadata.
    # Runner-free and stdlib-only; absent archive/raw bytes stay PENDING.
    # Registered here so the standalone build, which returns before
    # add_subdirectory(tests), also reaches both names exactly once.
    add_test(NAME reference_corpus_claim_binding_contract
        COMMAND "${Python3_EXECUTABLE}" -B
            "${PROJECT_SOURCE_DIR}/tests/test_reference_corpus_claims.py")
    add_test(NAME reference_corpus_claim_binding_contract_optimized
        COMMAND "${Python3_EXECUTABLE}" -B -O
            "${PROJECT_SOURCE_DIR}/tests/test_reference_corpus_claims.py")
    set_tests_properties(reference_corpus_claim_binding_contract
        reference_corpus_claim_binding_contract_optimized
        PROPERTIES LABELS "validation;reference-oracle" TIMEOUT 120)
    # Issue #34 slice S4: the internal surface seam stays SDK-free and no public
    # header exposes it or includes an SDK header. Both Python modes run the
    # same scanner with planted-match controls; no SDK, GPU or corpus involved.
    add_test(NAME media_surface_include_boundary_contract
        COMMAND "${Python3_EXECUTABLE}" -B
            "${contracts}/test_media_surface_include_boundary.py")
    add_test(NAME media_surface_include_boundary_contract_optimized
        COMMAND "${Python3_EXECUTABLE}" -B -O
            "${contracts}/test_media_surface_include_boundary.py")
    set_tests_properties(media_surface_include_boundary_contract
        media_surface_include_boundary_contract_optimized
        PROPERTIES LABELS "cpu;api;header;surface" TIMEOUT 120)
    # Issue #34 slice S7: schema and selection verifier for the per-device
    # measurement artifact. Synthetic controls only here; no GPU is probed.
    add_test(NAME media_measurement_schema_contract
        COMMAND "${Python3_EXECUTABLE}" -B
            "${contracts}/test_measurement_artifact_contract.py")
    add_test(NAME media_measurement_schema_contract_optimized
        COMMAND "${Python3_EXECUTABLE}" -B -O
            "${contracts}/test_measurement_artifact_contract.py")
    set_tests_properties(media_measurement_schema_contract
        media_measurement_schema_contract_optimized
        PROPERTIES LABELS "cpu;measurement;schema" TIMEOUT 120)
    # #647: the existing S23 failure-diagnostic wrapper already refuses to
    # echo private values in both Python modes. Register both CPU-only controls
    # so the default suite cannot silently stop exercising them.
    add_test(NAME vulkan_s23_diagnostic_privacy
        COMMAND "${Python3_EXECUTABLE}" -B
            "${PROJECT_SOURCE_DIR}/tests/test_vulkan_s23_diagnostic_privacy.py")
    add_test(NAME vulkan_s23_diagnostic_privacy_optimized
        COMMAND "${Python3_EXECUTABLE}" -B -O
            "${PROJECT_SOURCE_DIR}/tests/test_vulkan_s23_diagnostic_privacy.py")
    set_tests_properties(vulkan_s23_diagnostic_privacy
        vulkan_s23_diagnostic_privacy_optimized
        PROPERTIES LABELS "validation;s23-diagnostic-privacy" TIMEOUT 30)
endfunction()

# Issue #36 stage F1 format-corpus helpers are header-only and need no CineForm
# SDK. Register their unit test from both the regular test tree and the
# standalone branch, which returns before add_subdirectory(tests). Windows uses
# CNG bcrypt; non-Windows uses the portable FIPS 180-4 path in the header.
function(hypercine_register_format_corpus_helper_test)
    if(TARGET test_format_corpus_export)
        return()
    endif()
    add_executable(test_format_corpus_export
        "${PROJECT_SOURCE_DIR}/tests/test_format_corpus_export.cpp")
    if(WIN32)
        target_link_libraries(test_format_corpus_export PRIVATE bcrypt)
    endif()
    add_test(NAME format_corpus_export_helpers COMMAND test_format_corpus_export)
endfunction()

# Private synthetic scheduler: no SDK, codec kernels or GPU linkage.
option(HYPERCINE_BUILD_DECODE_TASK_GRAPH_ONLY "Build only the synthetic decode task graph" OFF)
if(HYPERCINE_BUILD_TESTS OR HYPERCINE_BUILD_DECODE_TASK_GRAPH_ONLY)
    find_package(Threads REQUIRED)
    add_subdirectory(tests/decode_task_graph)
endif()
if(HYPERCINE_BUILD_DECODE_TASK_GRAPH_ONLY)
    # Keep the regular SDK/CPU tests on the project's advertised CMake range.
    cmake_minimum_required(VERSION 3.25)
    if(HYPERCINE_BUILD_UPSTREAM OR HYPERCINE_ENABLE_CUDA OR HYPERCINE_ENABLE_METAL OR HYPERCINE_ENABLE_OPENCL OR
       HYPERCINE_BUILD_STANDALONE OR HYPERCINE_BUILD_QUALITY_STATE_ONLY OR HYPERCINE_REQUIRE_EXTERNAL_DECODE)
        message(FATAL_ERROR "Task graph only mode requires SDK/GPU/other standalone modes OFF")
    endif()
    if(HYPERCINE_BUILD_TESTS)
        enable_testing()
    endif()
    return()
endif()

# Internal P0 probe/selection boundary, built without ISA flags or SDK headers.
# Codec targets deliberately do not dispatch through it until lane validation.
add_library(hypercine_cpu_isa STATIC src/cpu/cpu_isa.cpp)
target_include_directories(hypercine_cpu_isa PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/src")
if(HYPERCINE_BUILD_TESTS)
    enable_testing()
    add_subdirectory(tests/geometry_extreme)
    find_package(Python3 COMPONENTS Interpreter QUIET)
    if(Python3_Interpreter_FOUND)
        hypercine_register_claim_approval_matrix_contracts()
        # #364: the fixed-input 1080p reader must stay within its pin in both modes.
        add_test(NAME independent_ffmpeg_1080_contract COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_observe_ffmpeg_1080.py")
        add_test(NAME independent_ffmpeg_1080_optimized COMMAND "${Python3_EXECUTABLE}" -B -O
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_observe_ffmpeg_1080.py")
        # Issue #303 S10: bind both Python modes to labels and timeout.
        set_tests_properties(independent_ffmpeg_1080_contract independent_ffmpeg_1080_optimized
            PROPERTIES LABELS "external-decode;validation" TIMEOUT 120)
        # Corpus-free Windows provenance/origin/toolchain adversarial controls (#321).
        add_test(NAME issue321_provenance_contract COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_issue321_provenance.py")
        # Bounded corpus-free qualification ledger from the committed receipts (#321).
        add_test(NAME issue321_ledger_contract COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_issue321_ledger.py")
        # Strict test-only decoder evidence classifier, no original SDK needed.
        add_test(NAME reference_decode_contract COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/reference_decode/test_contract.py")
        set_tests_properties(reference_decode_contract PROPERTIES
            LABELS "synthetic;reference-decoder-contract" TIMEOUT 120)
        add_test(NAME diagnostic_summary_contract COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_diagnostic_summary.py")
        add_test(NAME decoder_differential_metrics COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/decoder_differential/test_compare.py")
    endif()
    add_executable(test_cpu_isa tests/test_cpu_isa.cpp)
    target_include_directories(test_cpu_isa PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/src")
    target_link_libraries(test_cpu_isa PRIVATE hypercine_cpu_isa)
    add_test(NAME cpu_isa_selection COMMAND test_cpu_isa)

    # Direct public CPU entry points must enforce the same bounds as dispatchers.
    # Link only this translation unit so deterministic allocation failure stays
    # local to the test process and does not pull in any SDK or GPU backend.
    add_executable(test_wavelet_cpu_bounds tests/test_wavelet_cpu_bounds.cpp src/cpu/wavelet_cpu.cpp)
    target_include_directories(test_wavelet_cpu_bounds PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/include")
    add_test(NAME wavelet_cpu_bounds COMMAND test_wavelet_cpu_bounds)
    set_tests_properties(wavelet_cpu_bounds PROPERTIES LABELS "cpu;api;memory-safety")

    # Host-only boundary control for the optimized CUDA tile halo arithmetic.
    add_executable(test_cuda_wavelet_tile_bounds tests/test_cuda_wavelet_tile_bounds.cpp)
    target_include_directories(test_cuda_wavelet_tile_bounds PRIVATE
        "${CMAKE_CURRENT_SOURCE_DIR}/src/cuda")
    add_test(NAME cuda_wavelet_tile_bounds_host COMMAND test_cuda_wavelet_tile_bounds)
    set_tests_properties(cuda_wavelet_tile_bounds_host PROPERTIES
        LABELS "cpu;wavelet;arithmetic;cuda-host" TIMEOUT 60)
    # Issue #542 S1/S2. S2 is pure host admission: geometry, pointer, stride,
    # buffer and alias rules in one Vulkan-header-free, loader-free translation
    # unit, so every refusal is unit- and mutation-testable without a device.
    # S1 freezes one generic 2-6 inverse spatial level against the scalar
    # oracle and links only that CPU translation unit plus the admission module.
    # No shader, no dispatch, no device and no Vulkan header is involved.
    add_library(hypercine_inverse_spatial_admission STATIC src/core/inverse_spatial_admission.cpp)
    target_include_directories(hypercine_inverse_spatial_admission PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}/src")
    target_compile_features(hypercine_inverse_spatial_admission PUBLIC cxx_std_17)
    set_target_properties(hypercine_inverse_spatial_admission PROPERTIES CXX_EXTENSIONS OFF)
    if(NOT HYPERCINE_BUILD_UPSTREAM)
        # Keep the admission build free of any SDK include directory.
        set_property(TARGET hypercine_inverse_spatial_admission PROPERTY INCLUDE_DIRECTORIES
            "${CMAKE_CURRENT_SOURCE_DIR}/src")
    endif()

    add_executable(test_inverse_spatial_admission tests/test_inverse_spatial_admission.cpp)
    target_link_libraries(test_inverse_spatial_admission PRIVATE hypercine_inverse_spatial_admission)
    add_test(NAME inverse_spatial26_admission COMMAND test_inverse_spatial_admission)
    set_tests_properties(inverse_spatial26_admission PROPERTIES LABELS "cpu;host-admission;scalar-inverse")

    add_executable(test_inverse_spatial26_contract tests/test_inverse_spatial26_contract.cpp
        src/cpu/wavelet_cpu.cpp)
    target_include_directories(test_inverse_spatial26_contract PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/include")
    target_link_libraries(test_inverse_spatial26_contract PRIVATE hypercine_inverse_spatial_admission)
    add_test(NAME inverse_spatial26_contract COMMAND test_inverse_spatial26_contract)
    set_tests_properties(inverse_spatial26_contract PROPERTIES LABELS "cpu;scalar-inverse;contract")

    # Issue #542: the multilevel composition of the frozen one-level 2-6
    # spatial inverse, pinned for the opt-in backend comparison. Same local
    # translation unit, no SDK, GPU or driver in the test process.
    add_executable(test_inverse_spatial_multilevel
        tests/test_inverse_spatial_multilevel.cpp src/cpu/wavelet_cpu.cpp)
    target_include_directories(test_inverse_spatial_multilevel PRIVATE
        "${CMAKE_CURRENT_SOURCE_DIR}/include")
    add_test(NAME inverse_spatial_multilevel COMMAND test_inverse_spatial_multilevel)
    set_tests_properties(inverse_spatial_multilevel PROPERTIES
        LABELS "cpu;wavelet;contract" TIMEOUT 60)

    # Issue #47: pin the scalar CPU arithmetic witness on a synthetic flat
    # 4:2:2 fixture. No wire-contract or Metal claim.
    add_executable(test_inverse_cpu_arithmetic tests/test_inverse_cpu_arithmetic.cpp src/cpu/wavelet_cpu.cpp)
    target_include_directories(test_inverse_cpu_arithmetic PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/include")
    add_test(NAME cpu_inverse_arithmetic_discriminator COMMAND test_inverse_cpu_arithmetic)
    set_tests_properties(cpu_inverse_arithmetic_discriminator PROPERTIES
        LABELS "cpu;wavelet;arithmetic" TIMEOUT 60)

    # Issue #47 diagnostic: replay the actual gradient/canonical fixture bands
    # and pin the remaining p10-plane tail/border differences and intermediate
    # values. This is a diagnostic witness, not an inverse change and not an
    # Apple, wire-contract or qualified-picture claim.
    add_executable(test_inverse_plane_tail tests/test_inverse_plane_tail.cpp src/cpu/wavelet_cpu.cpp)
    target_include_directories(test_inverse_plane_tail PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/include")
    target_compile_definitions(test_inverse_plane_tail PRIVATE
        "HYPERCINE_INVERSE_TAIL_FIXTURES=\"${CMAKE_CURRENT_SOURCE_DIR}/tests/fixtures\"")
    add_test(NAME cpu_inverse_plane_tail COMMAND test_inverse_plane_tail)
    set_tests_properties(cpu_inverse_plane_tail PROPERTIES
        LABELS "cpu;wavelet;arithmetic" TIMEOUT 60)

    # hypercine.h exposes upstream type definitions. Check it only in SDK mode;
    # the strict standalone compile database must remain entirely SDK-free.
    if(HYPERCINE_BUILD_UPSTREAM AND NOT HYPERCINE_BUILD_STANDALONE AND NOT HYPERCINE_BUILD_QUALITY_STATE_ONLY)
        foreach(language IN ITEMS c cpp)
            add_executable(test_public_header_${language} tests/test_public_header.${language})
            target_include_directories(test_public_header_${language} PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/include" "${CMAKE_CURRENT_SOURCE_DIR}/upstream/Common")
            # Optimizers can inline the version call and hide C linkage defects.
            if(MSVC)
                target_compile_options(test_public_header_${language} PRIVATE /Od)
            else()
                target_compile_options(test_public_header_${language} PRIVATE -O0)
            endif()
            add_test(NAME public_header_${language} COMMAND test_public_header_${language})
            set_tests_properties(public_header_${language} PROPERTIES LABELS "cpu;api;header")
        endforeach()
    endif()
endif()

option(HYPERCINE_ENABLE_VULKAN "Enable experimental Vulkan compute FilmScan3 frontend" OFF)
option(HYPERCINE_ENABLE_VULKAN_S24_A2_QUALIFICATION "Register the NVIDIA A2 S24 host-cached-memory qualification test" OFF)
option(HYPERCINE_ENABLE_VULKAN_S25_A2_QUALIFICATION "Register the NVIDIA A2 S25 4K host-cached-memory qualification test" OFF)
# S26 is an opt-in llvmpipe qualification lane, not a generic Linux test. The
# manifest path comes only from an explicit cache value or environment variable;
# when neither is set, the live test is not registered at all. The wrapper
# still fails closed (Exit 1, never 77) if it is invoked without that variable.
set(HYPERCINE_LLVMPIPE_ICD "" CACHE FILEPATH
    "Explicit llvmpipe Vulkan ICD manifest for the opt-in S26 software gate")
if(NOT HYPERCINE_LLVMPIPE_ICD AND DEFINED ENV{HYPERCINE_LLVMPIPE_ICD})
    if(NOT "$ENV{HYPERCINE_LLVMPIPE_ICD}" STREQUAL "")
        set(HYPERCINE_LLVMPIPE_ICD "$ENV{HYPERCINE_LLVMPIPE_ICD}" CACHE FILEPATH
            "Explicit llvmpipe Vulkan ICD manifest for the opt-in S26 software gate" FORCE)
    endif()
endif()
# S28 is an opt-in NVIDIA A2 qualification lane, not a generic Linux test. The
# manifest path comes only from an explicit cache value or environment variable;
# when neither is set, the A2 ceiling test is not registered at all. The wrapper
# still fails closed (Exit 1, never 77) if it is invoked without that variable.
set(HYPERCINE_A2_ICD "" CACHE FILEPATH
    "Explicit NVIDIA A2 Vulkan ICD manifest for the opt-in S28 A2 ceiling gate")
if(NOT HYPERCINE_A2_ICD AND DEFINED ENV{HYPERCINE_A2_ICD})
    if(NOT "$ENV{HYPERCINE_A2_ICD}" STREQUAL "")
        set(HYPERCINE_A2_ICD "$ENV{HYPERCINE_A2_ICD}" CACHE FILEPATH
            "Explicit NVIDIA A2 Vulkan ICD manifest for the opt-in S28 A2 ceiling gate" FORCE)
    endif()
endif()
option(HYPERCINE_ENABLE_VULKAN_INVERSE "Enable internal Vulkan inverse 2-6 experiment" OFF)
if(HYPERCINE_ENABLE_VULKAN_INVERSE AND (NOT HYPERCINE_ENABLE_VULKAN OR NOT HYPERCINE_BUILD_STANDALONE))
    message(FATAL_ERROR "Vulkan inverse requires HYPERCINE_ENABLE_VULKAN=ON and HYPERCINE_BUILD_STANDALONE=ON")
endif()
# HYPERCINE_BUILD_STANDALONE is declared once, at the top, because the policy
# guards above run before CUDA compiler detection. A second declaration here
# would silently shadow it (and could reset a cache value mid-configure).
option(HYPERCINE_REQUIRE_EXTERNAL_DECODE "Require standalone FFmpeg decode tests" OFF)
# This path intentionally returns before any SDK include directory or target.
set(HYPERCINE_QUALITY_ORACLE_ROOT "" CACHE PATH "Optional verified Windows quality-profile corpus root")
set(HYPERCINE_ISSUE46_GROUP_A_CORPUS "" CACHE PATH
    "Optional 120-frame Windows sequence corpus (group-a-sequences) for the #46 packet-table replay")
add_library(hypercine_quality_state STATIC src/core/quality_state.cpp)
target_include_directories(hypercine_quality_state PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}/include")
target_compile_features(hypercine_quality_state PUBLIC cxx_std_17)
# Issue #37: format-specific RGB444 p12 band tables. Deliberately a separate
# target from hypercine_quality_state, which models the p10 YUV 4:2:2 path and
# rejects 12-bit input by construction.
add_library(hypercine_rgb444_quality STATIC src/core/rgb444_quality.cpp)
target_include_directories(hypercine_rgb444_quality PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}/include")
target_compile_features(hypercine_rgb444_quality PUBLIC cxx_std_17)
# The incompatibility guard for quality-state-only moved to the top of the file so
# it runs before CUDA compiler detection; this block only builds that mode.
if(HYPERCINE_BUILD_QUALITY_STATE_ONLY)
    add_executable(quality_state_probe tests/quality_state_probe.cpp)
    target_link_libraries(quality_state_probe PRIVATE hypercine_quality_state)
    if(NOT HYPERCINE_BUILD_TESTS)
        return()
    endif()
    enable_testing()
    add_executable(test_quality_state tests/test_quality_state.cpp)
    target_link_libraries(test_quality_state PRIVATE hypercine_quality_state)
    add_test(NAME quality_state_unit COMMAND test_quality_state)
    add_executable(test_overbitrate_hysteresis tests/test_overbitrate_hysteresis.cpp)
    target_link_libraries(test_overbitrate_hysteresis PRIVATE hypercine_quality_state)
    add_test(NAME overbitrate_hysteresis_sdk_sequence COMMAND test_overbitrate_hysteresis)
    find_package(Python3 COMPONENTS Interpreter REQUIRED)
    hypercine_register_quality_state_corpus_contracts()
    add_test(NAME quality_state_probe_arguments COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_quality_state_probe.py"
        $<TARGET_FILE:quality_state_probe>)
    add_test(NAME quality_cmake_mode_contract COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/ci/test_quality_cmake_mode.py")
    # Corpus-free adversarial regression: malformed private packet tables must
    # never produce a green oracle result, even on public CI hosts.
    add_test(NAME issue46_group_a_verifier_contract COMMAND "${Python3_EXECUTABLE}"
        -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_issue46_group_a_verifier.py")
    set_tests_properties(issue46_group_a_verifier_contract PROPERTIES
        LABELS "quality;oracle-contract")
    if(HYPERCINE_QUALITY_ORACLE_ROOT)
        find_package(Python3 COMPONENTS Interpreter REQUIRED)
        add_test(NAME quality_state_windows_oracle COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_quality_state_corpus.py"
            --probe $<TARGET_FILE:quality_state_probe> --corpus "${HYPERCINE_QUALITY_ORACLE_ROOT}")
        set_tests_properties(quality_state_windows_oracle PROPERTIES
            ENVIRONMENT "HYPERCINE_TEST_COMPILER=${CMAKE_CXX_COMPILER_ID} ${CMAKE_CXX_COMPILER_VERSION}"
            TIMEOUT 3600)
    endif()
    # Issue #46: the four 120-frame Windows sequences, compared frame by frame
    # against the band tables parsed out of each packet. Separate from the
    # manifest replay above because it answers a different question: that one
    # checks a pinned derivation, this one checks the observable packet tables.
    if(HYPERCINE_ISSUE46_GROUP_A_CORPUS)
        find_package(Python3 COMPONENTS Interpreter REQUIRED)
        add_test(NAME issue46_group_a_packet_tables COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tools/verify_issue46_group_a.py"
            --probe $<TARGET_FILE:quality_state_probe>
            --corpus "${HYPERCINE_ISSUE46_GROUP_A_CORPUS}")
        set_tests_properties(issue46_group_a_packet_tables PROPERTIES
            LABELS "quality;windows-oracle" TIMEOUT 3600)
    endif()
    return()
endif()
include(cmake/wavelet_simd.cmake)
# Issue #16 S1: decoder facade and progressive GOP-1 foundation, shared by the
# standalone and default lanes. CPU/CUDA-off stubs only in this slice.
include(cmake/decoder_foundation.cmake)
hypercine_add_decoder_foundation()
# Issue #65 S2: per-stage Scalar/AVX2/AVX-512 kernel timing in the default
# (non-standalone) lane. benchmark_wavelet_simd is registered only inside the
# standalone block below, which returns before benchmarks/ is added, so the
# default lane had no SIMD kernel timing target. Registered here, after
# hypercine_wavelet_simd exists and before either lane branches, so both lanes
# build it from the same definition. It links only hypercine_wavelet_simd: no
# session, no production dispatch and no Auto/registry change.
if(HYPERCINE_BUILD_BENCHMARKS)
    add_executable(benchmark_wavelet_simd_isolated benchmarks/benchmark_wavelet_simd_isolated.cpp)
    target_link_libraries(benchmark_wavelet_simd_isolated PRIVATE hypercine_wavelet_simd)
endif()
if(HYPERCINE_REQUIRE_EXTERNAL_DECODE AND (NOT HYPERCINE_BUILD_STANDALONE OR NOT HYPERCINE_BUILD_TESTS))
    message(FATAL_ERROR "External decode gate requires standalone mode and tests")
endif()
if(HYPERCINE_ENABLE_METAL AND (NOT APPLE OR NOT HYPERCINE_BUILD_STANDALONE))
    message(FATAL_ERROR "Metal requires Apple and the SDK-free standalone build")
endif()
if(HYPERCINE_ENABLE_VULKAN AND NOT HYPERCINE_BUILD_STANDALONE)
    message(FATAL_ERROR "The Vulkan FilmScan3 frontend requires the SDK-free standalone build")
endif()
if(HYPERCINE_ENABLE_OPENCL AND NOT HYPERCINE_BUILD_STANDALONE)
    message(FATAL_ERROR "The OpenCL stage frontend requires the SDK-free standalone build")
endif()
if(HYPERCINE_BUILD_STANDALONE)
    cmake_minimum_required(VERSION 3.25)
    if(HYPERCINE_BUILD_UPSTREAM)
        message(FATAL_ERROR "Standalone requires HYPERCINE_BUILD_UPSTREAM=OFF")
    endif()
    # Issue #37: SDK-free RGB444 source storage only, no CFHD RGB encoder.
    add_library(hypercine_rgb444_frame STATIC src/cpu/rgb444_frontend.cpp)
    target_include_directories(hypercine_rgb444_frame PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}/include")
    target_compile_features(hypercine_rgb444_frame PUBLIC cxx_std_17)
    add_library(hypercine_standalone STATIC
        src/cpu/wavelet_cpu.cpp
        src/cpu/standalone_frontend.cpp
        src/core/standalone_encoder.cpp
        src/cpu/filmscan3_frontend.cpp
        src/core/filmscan3_encoder.cpp
        src/core/filmscan3_backend.cpp
        src/core/filmscan3_memory.cpp
        src/core/quality_profile_bridge.cpp
        src/core/encoder_capability.cpp
        src/core/encoder_backend_selection.cpp
        src/core/media_surface.cpp
        src/core/measured_backend_selection.cpp
        src/core/encoder_wire_request.cpp)
    target_include_directories(hypercine_standalone PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}/include")
    # Explicit cg709 requests only. Keep ISA flags local to the two target files.
    option(HYPERCINE_BUILD_X86_CG709 "Build experimental x86 cg709 kernels" ON)
    target_sources(hypercine_standalone PRIVATE src/cpu/cg709_simd.cpp)
    target_link_libraries(hypercine_standalone PRIVATE hypercine_cpu_isa)
    if(HYPERCINE_BUILD_X86_CG709
       AND CMAKE_SYSTEM_PROCESSOR MATCHES "^(AMD64|amd64|x86_64|X86_64|i.86)$"
       AND NOT CMAKE_GENERATOR_PLATFORM MATCHES "[Aa][Rr][Mm]"
       AND NOT CMAKE_OSX_ARCHITECTURES MATCHES "arm64")
        target_sources(hypercine_standalone PRIVATE src/cpu/cg709_avx2.cpp src/cpu/cg709_avx512.cpp)
        target_compile_definitions(hypercine_standalone PRIVATE HYPERCINE_CG709_X86=1)
        if(MSVC)
            set_source_files_properties(src/cpu/cg709_avx2.cpp PROPERTIES COMPILE_OPTIONS "/arch:AVX2")
            set_source_files_properties(src/cpu/cg709_avx512.cpp PROPERTIES COMPILE_OPTIONS "/arch:AVX512")
        else()
            set_source_files_properties(src/cpu/cg709_avx2.cpp PROPERTIES COMPILE_OPTIONS "-mavx2")
            set_source_files_properties(src/cpu/cg709_avx512.cpp PROPERTIES
                COMPILE_OPTIONS "-mavx512f;-mavx512bw;-mavx512vl")
        endif()
    endif()
    # The six-profile quality mathematics lives in one shared SDK-free library
    # (#29). The encoder consumes it instead of keeping a second table set.
    target_link_libraries(hypercine_standalone PRIVATE hypercine_quality_state)
    option(HYPERCINE_ENABLE_AVX_SESSIONS "Allow explicit experimental x86 wavelet sessions" OFF)
    if(HYPERCINE_ENABLE_AVX_SESSIONS)
        target_link_libraries(hypercine_standalone PRIVATE hypercine_wavelet_simd)
        target_compile_definitions(hypercine_standalone PRIVATE HYPERCINE_ENABLE_AVX_SESSIONS=1)
    endif()
    # Issue #37: the RGB444 p12 transformation stage. Separate from the p10 YUV
    # writer on purpose: the family differs before quantisation (three full-
    # resolution channels, and a prescale table whose 12-bit form declares one
    # more non-zero entry than the 10-bit one). It links the frame storage and the
    # shared wavelet, and nothing else.
    add_library(hypercine_rgb444_transform STATIC src/cpu/rgb444_transform.cpp)
    target_include_directories(hypercine_rgb444_transform PUBLIC
        "${CMAKE_CURRENT_SOURCE_DIR}/include")
    target_compile_features(hypercine_rgb444_transform PUBLIC cxx_std_17)
    target_link_libraries(hypercine_rgb444_transform
        PUBLIC hypercine_rgb444_frame
        PRIVATE hypercine_standalone)
    # Explicit quantize requests only. Keep ISA flags local to the two target files.
    option(HYPERCINE_BUILD_X86_QUANTIZE "Build experimental x86 quantize kernels" ON)
    target_sources(hypercine_standalone PRIVATE src/cpu/quantize_simd.cpp)
    target_link_libraries(hypercine_standalone PRIVATE hypercine_cpu_isa)
    if(HYPERCINE_BUILD_X86_QUANTIZE
       AND CMAKE_SYSTEM_PROCESSOR MATCHES "^(AMD64|amd64|x86_64|X86_64|i.86)$"
       AND NOT CMAKE_GENERATOR_PLATFORM MATCHES "[Aa][Rr][Mm]"
       AND NOT CMAKE_OSX_ARCHITECTURES MATCHES "arm64")
        target_sources(hypercine_standalone PRIVATE src/cpu/quantize_avx2.cpp src/cpu/quantize_avx512.cpp)
        target_compile_definitions(hypercine_standalone PRIVATE HYPERCINE_QUANTIZE_X86=1)
        if(MSVC)
            set_source_files_properties(src/cpu/quantize_avx2.cpp PROPERTIES COMPILE_OPTIONS "/arch:AVX2")
            set_source_files_properties(src/cpu/quantize_avx512.cpp PROPERTIES COMPILE_OPTIONS "/arch:AVX512")
        else()
            set_source_files_properties(src/cpu/quantize_avx2.cpp PROPERTIES COMPILE_OPTIONS "-mavx2")
            set_source_files_properties(src/cpu/quantize_avx512.cpp PROPERTIES
                COMPILE_OPTIONS "-mavx512f;-mavx512bw;-mavx512vl")
        endif()
    endif()
    if(HYPERCINE_BUILD_BENCHMARKS)
        find_package(Threads REQUIRED)
        add_executable(benchmark_wavelet_simd benchmarks/benchmark_wavelet_simd.cpp)
        target_link_libraries(benchmark_wavelet_simd PRIVATE
            hypercine_wavelet_simd hypercine_standalone Threads::Threads)
        if(HYPERCINE_ENABLE_AVX_SESSIONS)
            target_compile_definitions(benchmark_wavelet_simd PRIVATE HYPERCINE_ENABLE_AVX_SESSIONS=1)
        endif()
        if(WIN32)
            target_link_libraries(benchmark_wavelet_simd PRIVATE psapi)
        endif()
        # #257 S2 measures host timing only when explicitly requested.
        add_executable(benchmark_entropy_pack benchmarks/benchmark_entropy_pack.cpp)
        target_link_libraries(benchmark_entropy_pack PRIVATE hypercine_standalone)
    endif()
    if(HYPERCINE_ENABLE_CUDA)
        find_package(CUDAToolkit REQUIRED)
        target_sources(hypercine_standalone PRIVATE
            src/cuda/wavelet_cuda_reference.cu
            src/cuda/wavelet_cuda_optimized.cu
            src/cuda/wavelet_cuda_api.cu
            src/cuda/filmscan3_cuda_frontend.cpp)
        target_include_directories(hypercine_standalone PRIVATE
            "${CMAKE_CURRENT_SOURCE_DIR}/src/cuda"
            ${CMAKE_CUDA_TOOLKIT_INCLUDE_DIRECTORIES})
        target_compile_definitions(hypercine_standalone PRIVATE HYPERCINE_CUDA_AVAILABLE=1)
        target_link_libraries(hypercine_standalone PUBLIC CUDA::cudart)
        set_target_properties(hypercine_standalone PROPERTIES
            CUDA_STANDARD 17
            CUDA_STANDARD_REQUIRED ON
            CUDA_SEPARABLE_COMPILATION OFF)
    endif()
    if(HYPERCINE_ENABLE_VULKAN)
        # Vulkan is loaded through dlopen at runtime, so only the headers are a
        # build dependency; VK_NO_PROTOTYPES removes every link-time symbol.
        find_package(Vulkan REQUIRED)
        find_package(Threads REQUIRED)
        set(VULKAN_SHADER_DIR "${CMAKE_CURRENT_SOURCE_DIR}/src/vulkan/shaders")
        set(VULKAN_GEN_DIR "${CMAKE_CURRENT_BINARY_DIR}/generated")
        set(VULKAN_SHADER_SOURCES
            "${VULKAN_SHADER_DIR}/color_cg709.comp"
            "${VULKAN_SHADER_DIR}/wavelet_h26.comp"
            "${VULKAN_SHADER_DIR}/wavelet_v26.comp")
        if(HYPERCINE_ENABLE_VULKAN_INVERSE)
            list(APPEND VULKAN_SHADER_SOURCES "${VULKAN_SHADER_DIR}/inverse_spatial26.comp")
            target_compile_definitions(hypercine_standalone PRIVATE HYPERCINE_VULKAN_INVERSE_AVAILABLE=1)
        endif()
        # Deterministic GLSL -> SPIR-V embedder; dlopen("libshaderc") keeps the
        # shader compiler optional on the build host (see the tool's header).
        add_executable(vulkan_spirv_embed tools/vulkan_spirv_embed.cpp)
        target_link_libraries(vulkan_spirv_embed PRIVATE ${CMAKE_DL_LIBS})
        add_custom_command(
            OUTPUT "${VULKAN_GEN_DIR}/vulkan_shaders_generated.h"
                   "${VULKAN_GEN_DIR}/vulkan_spirv_manifest.txt"
            COMMAND ${CMAKE_COMMAND} -E make_directory "${VULKAN_GEN_DIR}"
            COMMAND $<TARGET_FILE:vulkan_spirv_embed>
                    --out "${VULKAN_GEN_DIR}/vulkan_shaders_generated.h"
                    --manifest "${VULKAN_GEN_DIR}/vulkan_spirv_manifest.txt"
                    ${VULKAN_SHADER_SOURCES}
            DEPENDS vulkan_spirv_embed ${VULKAN_SHADER_SOURCES}
            COMMENT "Embedding HyperCine Vulkan compute shaders (SPIR-V)"
            VERBATIM)
        add_custom_target(hypercine_vulkan_shaders DEPENDS
            "${VULKAN_GEN_DIR}/vulkan_shaders_generated.h")
        add_dependencies(hypercine_standalone hypercine_vulkan_shaders)
        # #419: the admission/geometry guards live in their own Vulkan-free TU so
        # that every rejection rule is unit- and mutation-testable without a
        # driver. vulkan_frontend.cpp calls them before it allocates anything.
        target_sources(hypercine_standalone PRIVATE
            src/vulkan/vulkan_frontend.cpp
            src/vulkan/vulkan_admission.cpp
            src/vulkan/vulkan_lifetime.cpp)
        target_include_directories(hypercine_standalone PRIVATE
            "${VULKAN_GEN_DIR}" ${Vulkan_INCLUDE_DIRS})
        target_compile_definitions(hypercine_standalone PRIVATE
            HYPERCINE_VULKAN_AVAILABLE=1 VK_NO_PROTOTYPES)
        set_property(GLOBAL PROPERTY HYPERCINE_HAS_VULKAN TRUE)
    endif()
    if(HYPERCINE_ENABLE_OPENCL)
        # No OpenCL SDK is required: no Khronos header is included (the stable
        # ABI subset is private to src/opencl) and no library is linked. The ICD
        # loader is resolved at runtime; tests/test_opencl_sdk_free.py checks
        # that the produced binary really has no link-time OpenCL dependency.
        target_sources(hypercine_standalone PRIVATE src/opencl/opencl_frontend.cpp)
        target_compile_definitions(hypercine_standalone PRIVATE HYPERCINE_OPENCL_AVAILABLE=1)
        target_link_libraries(hypercine_standalone PRIVATE ${CMAKE_DL_LIBS})
    endif()
    if(HYPERCINE_ENABLE_METAL)
        enable_language(OBJCXX)
        set(CMAKE_OBJCXX_STANDARD 17)
        set(CMAKE_OBJCXX_STANDARD_REQUIRED ON)
        file(READ "${CMAKE_CURRENT_SOURCE_DIR}/src/metal/filmscan3.metal" HYPERCINE_FILMSCAN3_MSL)
        set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "src/metal/filmscan3.metal")
        configure_file(src/metal/filmscan3_msl.h.in generated/filmscan3_msl.h @ONLY)
        file(READ "${CMAKE_CURRENT_SOURCE_DIR}/src/metal/inverse26.metal" HYPERCINE_INVERSE26_MSL)
        set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "src/metal/inverse26.metal")
        configure_file(src/metal/inverse26_msl.h.in generated/inverse26_msl.h @ONLY)
        target_sources(hypercine_standalone PRIVATE
            src/metal/filmscan3_metal.mm
            src/metal/inverse26_metal.mm)
        target_include_directories(hypercine_standalone PRIVATE "${CMAKE_CURRENT_BINARY_DIR}/generated")
        set_source_files_properties(src/metal/filmscan3_metal.mm src/metal/inverse26_metal.mm
            PROPERTIES COMPILE_OPTIONS "-fobjc-arc")
        target_compile_definitions(hypercine_standalone PRIVATE HYPERCINE_METAL_AVAILABLE=1)
        target_link_libraries(hypercine_standalone PRIVATE "-framework Metal" "-framework Foundation")
    endif()
    add_executable(hypercine_encode_smoke tools/hypercine_encode_smoke.cpp)
    target_link_libraries(hypercine_encode_smoke PRIVATE hypercine_standalone)
    add_executable(hypercine_encode_filmscan3 tools/hypercine_encode_filmscan3.cpp)
    target_link_libraries(hypercine_encode_filmscan3 PRIVATE hypercine_standalone)
    add_executable(hypercine_reference_probe tools/hypercine_reference_probe.cpp)
    target_link_libraries(hypercine_reference_probe PRIVATE hypercine_standalone)
    if(HYPERCINE_BUILD_BENCHMARKS AND HYPERCINE_ENABLE_METAL)
        # Native SDK-free encode benchmark; legacy SDK benchmark remains below
        # the standalone early return and is never linked into this target.
        add_executable(benchmark_codec benchmarks/benchmark_metal_p2.cpp)
        target_link_libraries(benchmark_codec PRIVATE hypercine_standalone)
    endif()
    if(HYPERCINE_BUILD_BENCHMARKS)
        # Issue #70: NEON vs scalar, kernel and whole frame. Registered here and
        # not in benchmarks/CMakeLists.txt because the standalone build returns
        # before add_subdirectory(benchmarks), so a registration there would
        # silently never produce a target. It is a benchmark, not a gate: built,
        # not run by ctest.
        add_executable(benchmark_neon_wavelet benchmarks/benchmark_neon_wavelet.cpp)
        target_link_libraries(benchmark_neon_wavelet PRIVATE hypercine_standalone)
        set_property(TARGET benchmark_neon_wavelet PROPERTY INCLUDE_DIRECTORIES
            "${CMAKE_CURRENT_SOURCE_DIR}/benchmarks"
            "${CMAKE_CURRENT_SOURCE_DIR}/include")
        # Issue #257 S1 measures real pairs only when requested. The
        # deterministic admission test below runs without a timed matrix.
        add_executable(benchmark_hash_cost benchmarks/benchmark_hash_cost.cpp)
        target_link_libraries(benchmark_hash_cost PRIVATE hypercine_standalone)
        set_property(TARGET benchmark_hash_cost PROPERTY INCLUDE_DIRECTORIES
            "${CMAKE_CURRENT_SOURCE_DIR}/benchmarks"
            "${CMAKE_CURRENT_SOURCE_DIR}/include")
    endif()
    if(HYPERCINE_BUILD_TESTS)
        enable_testing()
        # #115: the telemetry sampler/writer tests compile source slices of the
        # actual standalone encoder and benchmark writers. Registered here, not
        # before the quality-state-only branch: that mode must keep its own
        # contract and must not gain telemetry targets (review 6048815961, item 3).
        include(cmake/TelemetryTests.cmake)
        add_executable(test_wavelet_simd_packets tests/test_wavelet_simd_packets.cpp)
        find_package(Threads REQUIRED)
        target_link_libraries(test_wavelet_simd_packets PRIVATE
            hypercine_wavelet_simd hypercine_standalone Threads::Threads)
        if(HYPERCINE_ENABLE_AVX_SESSIONS)
            target_compile_definitions(test_wavelet_simd_packets PRIVATE HYPERCINE_ENABLE_AVX_SESSIONS=1)
        endif()
        add_test(NAME wavelet_simd_packets COMMAND test_wavelet_simd_packets
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/fixtures/macos-filmscan3/flat.cfhd")
        # This branch returns before add_subdirectory(tests), so the SDK-free
        # contracts must be registered here as well.
        hypercine_register_format_corpus_helper_test()
        hypercine_register_sdk_free_contracts()
        # Issue #16 S1: the decoder facade must stay registered in the strict
        # standalone inventory; its causal control fails if the CPU/CUDA-off
        # stub starts reporting backend success.
        add_executable(test_decoder_cpu tests/test_decoder_cpu.cpp)
        target_link_libraries(test_decoder_cpu PRIVATE HyperCine::Decoder)
        add_test(NAME test_decoder_cpu COMMAND test_decoder_cpu)
        set_tests_properties(test_decoder_cpu PROPERTIES
            LABELS "cpu;decoder" TIMEOUT 60)
        hypercine_add_cpu_host_picture_test()
        # #782: compare all four CPU output levels with fresh scalar CFHD packets.
        add_executable(test_cpu_host_encoder_packets tests/test_cpu_host_encoder_packets.cpp)
        target_link_libraries(test_cpu_host_encoder_packets PRIVATE HyperCine::Decoder hypercine_standalone)
        add_test(NAME cpu_host_encoder_packets COMMAND test_cpu_host_encoder_packets)
        set_tests_properties(cpu_host_encoder_packets PROPERTIES LABELS "cpu;decoder" TIMEOUT 180)
        # Issue #303 S4: bind the real standalone encoder artifact to the
        # real scanner. These two CTests live only in the standalone test
        # block; the regular build returns before add_subdirectory(tests).
        # No SKIP_RETURN_CODE and no skip-as-pass: a missing target or a
        # missing encoder argument fails instead of hiding the tests.
        # The guard is fail-closed so renaming/removing the target cannot
        # silently drop the encoder scan. Measured on this lane: encoder
        # writes 3444 bytes with prefix 00 01 00 09 (flat, 128x128).
        if(TARGET hypercine_encode_smoke)
            add_test(NAME test_vc5_artifact_scan_encoder
                COMMAND "${Python3_EXECUTABLE}" -B
                "${PROJECT_SOURCE_DIR}/tests/test_vc5_artifact_scan_encoder.py"
                $<TARGET_FILE:hypercine_encode_smoke>)
            add_test(NAME test_vc5_artifact_scan_encoder_optimized
                COMMAND "${Python3_EXECUTABLE}" -B -O
                "${PROJECT_SOURCE_DIR}/tests/test_vc5_artifact_scan_encoder.py"
                $<TARGET_FILE:hypercine_encode_smoke>)
            set_tests_properties(test_vc5_artifact_scan_encoder
                test_vc5_artifact_scan_encoder_optimized
                PROPERTIES LABELS "validation;vc5-structure" TIMEOUT 30)
        else()
            message(FATAL_ERROR
                "Required VC-5 artifact-scan encoder target hypercine_encode_smoke is missing")
        endif()
        # Issue #70: NEON proof. Registered from the SDK-free block so it runs in
        # the configuration CI actually uses.
        #
        # No SKIP_RETURN_CODE on purpose. The mandatory standalone matrix treats a
        # skip as a failure, and that is correct: a skipped test proves nothing
        # about the build it ran in. The test therefore asserts the architecture
        # contract instead -- real NEON-vs-scalar comparison on arm64, and
        # NOT_SUPPORTED plus an intact scalar path everywhere else.
        add_executable(test_neon_wavelet tests/test_neon_wavelet.cpp)
        target_link_libraries(test_neon_wavelet PRIVATE hypercine_standalone)
        add_test(NAME neon_wavelet_bitexact COMMAND test_neon_wavelet)
        set_tests_properties(neon_wavelet_bitexact PROPERTIES
            LABELS "cpu;neon" TIMEOUT 600)

        # Issue #362 S2: the direct NEON forward entry points apply the scalar
        # plane-extent/stride preflight before arithmetic, allocation or store,
        # and the horizontal scratch allocation is contained as OUT_OF_MEMORY.
        # Link only this translation unit so deterministic allocation failure
        # stays local to the test process (no SDK, GPU or standalone library).
        add_executable(test_wavelet_neon_bounds tests/test_wavelet_neon_bounds.cpp src/cpu/wavelet_cpu.cpp)
        target_include_directories(test_wavelet_neon_bounds PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/include")
        add_test(NAME wavelet_neon_bounds COMMAND test_wavelet_neon_bounds)
        set_tests_properties(wavelet_neon_bounds PROPERTIES
            LABELS "cpu;neon;api;memory-safety" TIMEOUT 300)

        # Issue #65 P3: explicit NEON inverse. Same rule as the forward proof:
        # bit-exact where NEON is compiled in, fail-closed otherwise. No skip.
        add_executable(test_neon_inverse_wavelet tests/test_neon_inverse_wavelet.cpp)
        target_link_libraries(test_neon_inverse_wavelet PRIVATE hypercine_standalone)
        add_test(NAME neon_inverse_wavelet_bitexact COMMAND test_neon_inverse_wavelet)
        set_tests_properties(neon_inverse_wavelet_bitexact PROPERTIES
            LABELS "cpu;neon" TIMEOUT 600)

        add_executable(test_neon_cg709 tests/test_neon_cg709.cpp)
        target_link_libraries(test_neon_cg709 PRIVATE hypercine_standalone)
        add_test(NAME filmscan3_cg709_neon COMMAND test_neon_cg709)
        set_tests_properties(filmscan3_cg709_neon PROPERTIES
            LABELS "cpu;filmscan3;neon" TIMEOUT 120)

        # Issue #70 / #259: the dispatch switch was a process-global plain bool.
        # This binary answers two questions that an atomic does not answer by
        # itself: does ThreadSanitizer see a race (it must not), and does one
        # session actually own its kernel (it does not -- proven, not described).
        find_package(Threads REQUIRED)
        add_executable(test_neon_concurrency tests/test_neon_concurrency.cpp)
        target_link_libraries(test_neon_concurrency PRIVATE hypercine_standalone Threads::Threads)
        add_test(NAME neon_concurrency_contract COMMAND test_neon_concurrency)
        set_tests_properties(neon_concurrency_contract PROPERTIES
            LABELS "cpu;neon;concurrency" TIMEOUT 900)

        # Issue #70 / #259: a session owns its ISA policy. The two kernels are
        # bit-exact, so neither the packet nor a timestamp can show which one ran;
        # the test asserts the dispatch decision itself. Registered in the SDK-free
        # block so it runs in the configuration CI actually uses.
        add_executable(test_wavelet_isa_policy tests/test_wavelet_isa_policy.cpp)
        target_link_libraries(test_wavelet_isa_policy PRIVATE hypercine_standalone Threads::Threads)
        add_test(NAME wavelet_isa_session_policy COMMAND test_wavelet_isa_policy)
        set_tests_properties(wavelet_isa_session_policy PROPERTIES
            LABELS "cpu;neon;concurrency" TIMEOUT 600)

        # Issue #45: a constructor failure after one live worker must join and
        # return through the existing error contract. Also the scalar-vs-NEON
        # CG709 composition on one writer and one wavelet.
        add_executable(test_launch_guard tests/test_launch_guard.cpp)
        target_include_directories(test_launch_guard PRIVATE
            "${CMAKE_CURRENT_SOURCE_DIR}/src/core"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests")
        target_link_libraries(test_launch_guard PRIVATE hypercine_standalone Threads::Threads)
        add_test(NAME launch_guard_and_cg709_compose COMMAND test_launch_guard)
        set_tests_properties(launch_guard_and_cg709_compose PROPERTIES
            LABELS "cpu;neon;concurrency" TIMEOUT 600)
        # Issue #70 / #259, M1 task C: the scenario is not "one session keeps its
        # kernel" but "two complete encoders run at the same time with different
        # ISAs". A per-call decision over shared state can pass the single-session
        # test in some interleavings; it cannot pass this one.
        add_executable(test_wavelet_isa_parallel_sessions tests/test_wavelet_isa_parallel_sessions.cpp)
        target_link_libraries(test_wavelet_isa_parallel_sessions PRIVATE hypercine_standalone Threads::Threads)
        add_test(NAME wavelet_isa_parallel_sessions COMMAND test_wavelet_isa_parallel_sessions)
        set_tests_properties(wavelet_isa_parallel_sessions PROPERTIES
            LABELS "cpu;neon;concurrency" TIMEOUT 900)
        add_executable(test_rgb444_frame tests/test_rgb444_frame.cpp)
        target_link_libraries(test_rgb444_frame PRIVATE hypercine_rgb444_frame)
        add_test(NAME rgb444_frame_storage COMMAND test_rgb444_frame storage)
        add_test(NAME rgb444_frame_rejection COMMAND test_rgb444_frame rejection)
        # Issue #18 S6: four-plane p12 source storage under the same 16 MiB budget.
        add_executable(test_rgba4444_frame tests/test_rgba4444_frame.cpp)
        target_link_libraries(test_rgba4444_frame PRIVATE hypercine_rgb444_frame)
        add_test(NAME rgba4444_frame_storage COMMAND test_rgba4444_frame storage)
        add_test(NAME rgba4444_frame_rejection COMMAND test_rgba4444_frame rejection)
        add_executable(test_rgb444_rg48 tests/test_rgb444_rg48.cpp)
        target_link_libraries(test_rgb444_rg48 PRIVATE hypercine_rgb444_frame)
        add_test(NAME rgb444_rg48_import COMMAND test_rgb444_rg48 import)
        add_test(NAME rgb444_rg48_rejection COMMAND test_rgb444_rg48 rejection)
        # Keep allocation failure injection isolated to the exact importer.
        add_executable(test_rgb444_rg48_allocation tests/test_rgb444_rg48_allocation.cpp
            src/cpu/rgb444_frontend.cpp)
        target_include_directories(test_rgb444_rg48_allocation PRIVATE include)
        target_compile_features(test_rgb444_rg48_allocation PRIVATE cxx_std_17)
        add_test(NAME rgb444_rg48_allocation_failure COMMAND test_rgb444_rg48_allocation)
        set_tests_properties(rgb444_rg48_allocation_failure PROPERTIES TIMEOUT 20)
        # Issue #37: the p12 transformation stage. This is the level the family was
        # missing: the merged writer is a p10 YUV path, and the p12 prescale table
        # carries one more non-zero entry than the p10 one. The test pins the
        # measured sequence, proves the stage applies what it records, and rejects
        # a precision it does not model instead of defaulting to p10.
        add_executable(test_rgb444_transform tests/test_rgb444_transform.cpp)
        target_link_libraries(test_rgb444_transform PRIVATE hypercine_rgb444_transform)
        add_test(NAME rgb444_p12_transform_contract COMMAND test_rgb444_transform)
        set_tests_properties(rgb444_p12_transform_contract PROPERTIES
            LABELS "cpu;rgb444;transform" TIMEOUT 300)
        # Issue #37: the prescale mapping itself, audited against the frozen source
        # and against the table the frozen encoder actually emits. It reads the
        # repo's own PrescaleSequenceForPrecision so a silent edit there fails here
        # instead of redefining the expectation it is checked against.
        if(Python3_Interpreter_FOUND)
            add_test(NAME rgb444_p12_prescale_audit
                COMMAND "${Python3_EXECUTABLE}" -B
                    "${CMAKE_CURRENT_SOURCE_DIR}/tools/rgb444_p12_prescale_audit.py")
            set_tests_properties(rgb444_p12_prescale_audit PROPERTIES
                LABELS "rgb444;prescale" TIMEOUT 120)
        endif()
        # Issue #364: both RGB444 tools read the --avi container through one
        # bounded read from an opened parent. A replaced, grown or non-regular
        # sample is refused before it is buffered, and the pinned digest still
        # decides whether the bytes are the sample the audit knows.
        if(Python3_Interpreter_FOUND)
            add_test(NAME rgb444_sample_read_bounds
                COMMAND "${Python3_EXECUTABLE}" -B
                    "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_rgb444_sample_bounds.py")
            add_test(NAME rgb444_sample_read_bounds_optimized
                COMMAND "${Python3_EXECUTABLE}" -B -O
                    "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_rgb444_sample_bounds.py")
            set_tests_properties(rgb444_sample_read_bounds rgb444_sample_read_bounds_optimized
                PROPERTIES LABELS "rgb444;input-safety;negative-control" TIMEOUT 180)
        endif()
        # The Quality-only mode returns before this block; require the same
        # shared arithmetic unit suite in normal SDK-free Standalone builds.
        add_executable(test_quality_state tests/test_quality_state.cpp)
        target_link_libraries(test_quality_state PRIVATE hypercine_quality_state)
        add_test(NAME quality_state_unit COMMAND test_quality_state)
        # Issue #46: SDK overbitrate window 0,2,3,2,1,1,0, including two
        # consecutive holds inside the 80..100 % band.
        add_executable(test_overbitrate_hysteresis tests/test_overbitrate_hysteresis.cpp)
        target_link_libraries(test_overbitrate_hysteresis PRIVATE hypercine_quality_state)
        add_test(NAME overbitrate_hysteresis_sdk_sequence COMMAND test_overbitrate_hysteresis)
        # Issue #37: the measured RGB444 p12 band table, pinned from 112 original
        # packets, plus proof that the p10 YUV calculator cannot produce it.
        add_executable(test_rgb444_p12_quality tests/test_rgb444_quality.cpp)
        target_link_libraries(test_rgb444_p12_quality PRIVATE
            hypercine_rgb444_quality hypercine_quality_state)
        add_test(NAME rgb444_p12_quality_table COMMAND test_rgb444_p12_quality)
        set_tests_properties(rgb444_p12_quality_table PROPERTIES TIMEOUT 30)
        # Independent original RGB444 PlaneView bad_alloc rollback/recovery contract.
        add_subdirectory(tests/rgb444_boundary)
        # Issue #17 S2: research-only scalar reference from synthetic quantized
        # bands to p12 source pixels. It binds the measured B_QUANT/B_SCALE table
        # and the p12 prescale sequence, and pins only hashes, lengths and offsets.
        # Issue #17 S3: research-only entropy frontend for the frozen public
        # sample; it decodes the runlength-coded highpass bands (codebook set 17)
        # and the raw int16 lowpass bands and pins the 720 coefficient hashes.
        # Issue #17 S4: negative controls for the S2/S3 refusals and single-rule
        # mutants compiled in throwaway copies outside the source tree.
        add_subdirectory(tests/rgb444_reference)
        add_executable(test_filmscan3_backend tests/test_filmscan3_backend.cpp)
        target_link_libraries(test_filmscan3_backend PRIVATE hypercine_standalone)
        add_test(NAME filmscan3_backend_selection COMMAND test_filmscan3_backend)
        add_executable(test_encoder_backend_selection tests/test_encoder_backend_selection.cpp)
        target_link_libraries(test_encoder_backend_selection PRIVATE hypercine_standalone Threads::Threads)
        add_test(NAME encoder_backend_selection_contract COMMAND test_encoder_backend_selection contract)
        add_test(NAME encoder_backend_session_packets COMMAND test_encoder_backend_selection packets)
        set_tests_properties(encoder_backend_selection_contract encoder_backend_session_packets PROPERTIES
            LABELS "cpu;encoder;session" TIMEOUT 180)
        # Private wire boundary: normal compiles its own non-NDEBUG adapter;
        # optimized exercises the actual production adapter from the Release library.
        foreach(wire_mode IN ITEMS normal optimized)
            add_executable(test_encoder_wire_request_${wire_mode}
                tests/test_encoder_wire_request.cpp)
            if(wire_mode STREQUAL "normal")
                target_sources(test_encoder_wire_request_${wire_mode} PRIVATE src/core/encoder_wire_request.cpp)
            endif()
            target_link_libraries(test_encoder_wire_request_${wire_mode}
                PRIVATE hypercine_standalone Threads::Threads)
            if(wire_mode STREQUAL "normal")
                if(MSVC)
                    target_compile_options(test_encoder_wire_request_${wire_mode} PRIVATE /UNDEBUG /Od)
                else()
                    target_compile_options(test_encoder_wire_request_${wire_mode} PRIVATE -UNDEBUG -O0)
                endif()
            else()
                target_compile_definitions(test_encoder_wire_request_${wire_mode} PRIVATE NDEBUG)
                if(MSVC)
                    target_compile_options(test_encoder_wire_request_${wire_mode} PRIVATE /O2)
                else()
                    target_compile_options(test_encoder_wire_request_${wire_mode} PRIVATE -O2)
                endif()
            endif()
            add_test(NAME encoder_wire_request_${wire_mode}
                COMMAND test_encoder_wire_request_${wire_mode})
            set_tests_properties(encoder_wire_request_${wire_mode} PROPERTIES
                LABELS "cpu;encoder;session;capability" TIMEOUT 180)
        endforeach()
        # Issue #259: native YUV422p10 plane input as an explicit source domain.
        # Same normal/optimized split as the wire boundary: `normal` compiles its
        # own non-NDEBUG capability/session translation units, `optimized` exercises the
        # actual Release-library copy, so the domain rules are tested in both.
        foreach(planes_mode IN ITEMS normal optimized)
            add_executable(test_encoder_native_planes_${planes_mode}
                tests/test_encoder_native_planes_capability.cpp)
            if(planes_mode STREQUAL "normal")
                target_sources(test_encoder_native_planes_${planes_mode} PRIVATE
                    src/core/encoder_capability.cpp
                    src/core/encoder_backend_selection.cpp
                    src/core/encoder_wire_request.cpp)
            endif()
            target_link_libraries(test_encoder_native_planes_${planes_mode}
                PRIVATE hypercine_standalone Threads::Threads)
            if(planes_mode STREQUAL "normal")
                if(MSVC)
                    target_compile_options(test_encoder_native_planes_${planes_mode} PRIVATE /UNDEBUG /Od)
                else()
                    target_compile_options(test_encoder_native_planes_${planes_mode} PRIVATE -UNDEBUG -O0)
                endif()
            else()
                target_compile_definitions(test_encoder_native_planes_${planes_mode} PRIVATE NDEBUG)
                if(MSVC)
                    target_compile_options(test_encoder_native_planes_${planes_mode} PRIVATE /O2)
                else()
                    target_compile_options(test_encoder_native_planes_${planes_mode} PRIVATE -O2)
                endif()
            endif()
            add_test(NAME encoder_native_planes_${planes_mode}
                COMMAND test_encoder_native_planes_${planes_mode})
            set_tests_properties(encoder_native_planes_${planes_mode} PROPERTIES
                LABELS "cpu;encoder;session;capability" TIMEOUT 180)
        endforeach()
        add_executable(test_encoder_ownership tests/test_encoder_ownership.cpp)
        target_link_libraries(test_encoder_ownership PRIVATE hypercine_standalone)
        add_test(NAME encoder_move_ownership COMMAND test_encoder_ownership)
        set_tests_properties(encoder_move_ownership PROPERTIES
            LABELS "cpu;encoder;session;ownership" TIMEOUT 120)
        # Issue #259 step 3: quality profiles are admitted per backend inside the
        # same capability/session contract. CPU scalar admits the six profiles
        # pinned by #318; Metal/CUDA keep their FilmScan3-only packet evidence and
        # refuse the rest with a dedicated typed reason before any factory call.
        add_executable(test_encoder_profile_sessions tests/test_encoder_profile_sessions.cpp)
        target_link_libraries(test_encoder_profile_sessions PRIVATE hypercine_standalone Threads::Threads)
        add_test(NAME encoder_profile_session_matrix COMMAND test_encoder_profile_sessions)
        set_tests_properties(encoder_profile_session_matrix PROPERTIES
            LABELS "cpu;encoder;session;profile" TIMEOUT 300)
        # Issue #34 slice S1: the backend capability matrix is executable
        # documentation. The rows are declared in
        # docs/architecture/BACKEND_CAPABILITY_MATRIX.md and every one of them is
        # run through the real session query, so a row the library contradicts
        # fails here instead of surviving as prose. Test-only: this file
        # implements no session, geometry or profile rule of its own.
        add_executable(test_backend_capability_matrix
            tests/encoder_capability/test_backend_capability_matrix.cpp
            tests/encoder_capability/backend_capability_matrix_rows.h)
        target_include_directories(test_backend_capability_matrix PRIVATE
            "${CMAKE_CURRENT_SOURCE_DIR}/include"
            "${CMAKE_CURRENT_SOURCE_DIR}/src")
        target_compile_definitions(test_backend_capability_matrix PRIVATE
            "HYPERCINE_CAPABILITY_MATRIX_DOC=\"${CMAKE_CURRENT_SOURCE_DIR}/docs/architecture/BACKEND_CAPABILITY_MATRIX.md\"")
        target_link_libraries(test_backend_capability_matrix PRIVATE hypercine_standalone)
        # #653: PASS_REGULAR_EXPRESSION alone masks a non-zero exit once the
        # marker matches. require_success_marker.cmake prints the marker only
        # after the binary exits 0 and the marker is present in its output.
        add_test(NAME backend_capability_matrix
            COMMAND "${CMAKE_COMMAND}"
                "-DTEST_EXECUTABLE=$<TARGET_FILE:test_backend_capability_matrix>"
                "-DTEST_MARKER=CAPABILITY-MATRIX PASS"
                "-DTEST_NAME=backend_capability_matrix"
                -P "${CMAKE_CURRENT_SOURCE_DIR}/cmake/require_success_marker.cmake")
        set_tests_properties(backend_capability_matrix PROPERTIES
            LABELS "cpu;capability;matrix" TIMEOUT 120
            PASS_REGULAR_EXPRESSION "CAPABILITY-MATRIX PASS")
        # Issue #34 slice S2.2: every documented matrix row also runs through
        # SelectBackend with counted test factories. An ADMITTED row must reach
        # exactly its own factory once; a REFUSED row must reach none and keep
        # the typed session refusal. Test-only: the selection rules stay in
        # src/core/encoder_backend_selection.cpp.
        add_executable(test_backend_capability_selection
            tests/encoder_capability/test_backend_capability_selection.cpp
            tests/encoder_capability/backend_capability_matrix_rows.h)
        target_include_directories(test_backend_capability_selection PRIVATE
            "${CMAKE_CURRENT_SOURCE_DIR}/include"
            "${CMAKE_CURRENT_SOURCE_DIR}/src")
        target_compile_definitions(test_backend_capability_selection PRIVATE
            "HYPERCINE_CAPABILITY_MATRIX_DOC=\"${CMAKE_CURRENT_SOURCE_DIR}/docs/architecture/BACKEND_CAPABILITY_MATRIX.md\"")
        target_link_libraries(test_backend_capability_selection PRIVATE hypercine_standalone)
        add_test(NAME backend_capability_selection
            COMMAND "${CMAKE_COMMAND}"
                "-DTEST_EXECUTABLE=$<TARGET_FILE:test_backend_capability_selection>"
                "-DTEST_MARKER=CAPABILITY-SELECTION PASS"
                "-DTEST_NAME=backend_capability_selection"
                -P "${CMAKE_CURRENT_SOURCE_DIR}/cmake/require_success_marker.cmake")
        set_tests_properties(backend_capability_selection PROPERTIES
            LABELS "cpu;capability;selection" TIMEOUT 120
            PASS_REGULAR_EXPRESSION "CAPABILITY-SELECTION PASS")
        # Issue #34 slice S2.3: negative axes and no silent replacement. The
        # geometry-envelope, pixel-budget, present-Vulkan and native-GPU refusal
        # rows run through SelectBackend with counted factories, and a present
        # GPU with allow_cpu_scalar_fallback must never become a CPU fallback.
        # Test-only: no production admission or selection rule changes.
        add_executable(test_backend_capability_refusals
            tests/encoder_capability/test_backend_capability_refusals.cpp
            tests/encoder_capability/backend_capability_matrix_rows.h)
        target_include_directories(test_backend_capability_refusals PRIVATE
            "${CMAKE_CURRENT_SOURCE_DIR}/include"
            "${CMAKE_CURRENT_SOURCE_DIR}/src")
        target_compile_definitions(test_backend_capability_refusals PRIVATE
            "HYPERCINE_CAPABILITY_MATRIX_DOC=\"${CMAKE_CURRENT_SOURCE_DIR}/docs/architecture/BACKEND_CAPABILITY_MATRIX.md\"")
        target_link_libraries(test_backend_capability_refusals PRIVATE hypercine_standalone)
        add_test(NAME backend_capability_refusals
            COMMAND "${CMAKE_COMMAND}"
                "-DTEST_EXECUTABLE=$<TARGET_FILE:test_backend_capability_refusals>"
                "-DTEST_MARKER=CAPABILITY-REFUSALS PASS"
                "-DTEST_NAME=backend_capability_refusals"
                -P "${CMAKE_CURRENT_SOURCE_DIR}/cmake/require_success_marker.cmake")
        set_tests_properties(backend_capability_refusals PROPERTIES
            LABELS "cpu;capability;refusals" TIMEOUT 120
            PASS_REGULAR_EXPRESSION "CAPABILITY-REFUSALS PASS")
        # Issue #34 slice S4: typed internal surface descriptor, move-only
        # owning handle, and a fail-closed handoff planner that permits
        # zero-copy only on a confirmed same-device identity and otherwise
        # returns a named staging copy recorded in a handoff log. No GPU,
        # no device probe and no second admission rule.
        add_executable(test_media_surface_contract
            tests/encoder_capability/test_media_surface_contract.cpp
            src/core/media_surface.cpp)
        target_include_directories(test_media_surface_contract PRIVATE
            "${CMAKE_CURRENT_SOURCE_DIR}/include"
            "${CMAKE_CURRENT_SOURCE_DIR}/src")
        target_link_libraries(test_media_surface_contract PRIVATE hypercine_standalone)
        add_test(NAME media_surface_contract
            COMMAND "${CMAKE_COMMAND}"
                "-DTEST_EXECUTABLE=$<TARGET_FILE:test_media_surface_contract>"
                "-DTEST_MARKER=MEDIA-SURFACE PASS"
                "-DTEST_NAME=media_surface_contract"
                -P "${CMAKE_CURRENT_SOURCE_DIR}/cmake/require_success_marker.cmake")
        set_tests_properties(media_surface_contract PROPERTIES
            LABELS "cpu;capability;surface;ownership" TIMEOUT 120
            PASS_REGULAR_EXPRESSION "MEDIA-SURFACE PASS")
        # Issue #34 slice S7: measured-performance selection seam, pure function
        # over caller-supplied records. No GPU is probed or executed.
        add_executable(test_measured_backend_selection
            tests/encoder_capability/test_measured_backend_selection.cpp)
        target_include_directories(test_measured_backend_selection PRIVATE
            "${CMAKE_CURRENT_SOURCE_DIR}/include"
            "${CMAKE_CURRENT_SOURCE_DIR}/src")
        target_link_libraries(test_measured_backend_selection PRIVATE hypercine_standalone)
        add_test(NAME measured_backend_selection_contract
            COMMAND "${CMAKE_COMMAND}"
                "-DTEST_EXECUTABLE=$<TARGET_FILE:test_measured_backend_selection>"
                "-DTEST_MARKER=MEDIA-MEASUREMENT-SELECTION PASS"
                "-DTEST_NAME=measured_backend_selection_contract"
                -P "${CMAKE_CURRENT_SOURCE_DIR}/cmake/require_success_marker.cmake")
        set_tests_properties(measured_backend_selection_contract PROPERTIES
            LABELS "cpu;measurement;selection" TIMEOUT 120
            PASS_REGULAR_EXPRESSION "MEDIA-MEASUREMENT-SELECTION PASS")
        if(HYPERCINE_ENABLE_CUDA)
            # Issue #259 step 2: the same capability-gated session, now with the
            # existing internal CUDA frontend. GPU-required, no skip exit: a host
            # with the toolkit but no usable device must fail, not report green.
            add_executable(test_encoder_cuda_session tests/test_encoder_cuda_session.cpp)
            target_include_directories(test_encoder_cuda_session PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/src/core"
                "${CMAKE_CURRENT_SOURCE_DIR}/src/cuda")
            target_link_libraries(test_encoder_cuda_session PRIVATE
                hypercine_standalone CUDA::cudart Threads::Threads)
            add_test(NAME encoder_cuda_session_packets COMMAND test_encoder_cuda_session)
            set_tests_properties(encoder_cuda_session_packets PROPERTIES
                LABELS "cuda;gpu-required;encoder;session" RUN_SERIAL TRUE TIMEOUT 1800)
            add_executable(test_encoder_cuda_native_planes tests/test_encoder_cuda_native_planes.cpp)
            target_link_libraries(test_encoder_cuda_native_planes PRIVATE
                hypercine_standalone CUDA::cudart)
            add_test(NAME encoder_cuda_native_planes COMMAND test_encoder_cuda_native_planes)
            set_tests_properties(encoder_cuda_native_planes PROPERTIES
                LABELS "cuda;gpu-required;encoder;native-planes" RUN_SERIAL TRUE TIMEOUT 300)
            # Measurement only: canonical profile refusal remains in force.
            add_executable(test_encoder_cuda_profile_matrix tests/test_encoder_cuda_profile_matrix.cpp)
            target_include_directories(test_encoder_cuda_profile_matrix PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/src/core"
                "${CMAKE_CURRENT_SOURCE_DIR}/src/cuda")
            target_link_libraries(test_encoder_cuda_profile_matrix PRIVATE
                hypercine_standalone CUDA::cudart Threads::Threads)
            add_test(NAME encoder_cuda_profile_matrix COMMAND test_encoder_cuda_profile_matrix)
            set_tests_properties(encoder_cuda_profile_matrix PROPERTIES
                LABELS "cuda;gpu-required;encoder;profile-measurement" RUN_SERIAL TRUE TIMEOUT 1800)
            # Issue #34 slice S5: one real native CUDA backend proof, fail-closed.
            # GPU-required with no skip exit: device/driver identity, maximum
            # qualified geometry, required-GPU abort, recorded opt-in fallback
            # reason and a real dispatch compared against scalar.
            add_executable(test_encoder_cuda_backend_proof tests/encoder_capability/test_encoder_cuda_backend_proof.cpp)
            target_include_directories(test_encoder_cuda_backend_proof PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/src/core"
                "${CMAKE_CURRENT_SOURCE_DIR}/src/cuda")
            target_link_libraries(test_encoder_cuda_backend_proof PRIVATE
                hypercine_standalone CUDA::cudart Threads::Threads)
            add_test(NAME encoder_cuda_backend_proof COMMAND test_encoder_cuda_backend_proof)
            set_tests_properties(encoder_cuda_backend_proof PROPERTIES
                LABELS "cuda;gpu-required;encoder;backend-proof" RUN_SERIAL TRUE TIMEOUT 900)
        endif()
        if(HYPERCINE_ENABLE_METAL)
            add_executable(test_encoder_metal_session tests/test_encoder_metal_session.cpp)
            target_link_libraries(test_encoder_metal_session PRIVATE hypercine_standalone Threads::Threads)
            add_test(NAME encoder_metal_session_packets COMMAND test_encoder_metal_session)
            set_tests_properties(encoder_metal_session_packets PROPERTIES
                LABELS "metal;gpu-required;encoder;session" RUN_SERIAL TRUE TIMEOUT 600)
            # Native Metal only; no non-Darwin skip stub counted as evidence.
            add_executable(test_encoder_metal_profile_matrix tests/test_encoder_metal_profile_matrix.cpp)
            target_link_libraries(test_encoder_metal_profile_matrix PRIVATE hypercine_standalone Threads::Threads)
            add_test(NAME encoder_metal_profile_matrix COMMAND test_encoder_metal_profile_matrix)
            set_tests_properties(encoder_metal_profile_matrix PROPERTIES
                LABELS "metal;gpu-required;encoder;profile-measurement" RUN_SERIAL TRUE TIMEOUT 1800)
            add_executable(test_metal_filmscan3 tests/test_metal_filmscan3.cpp)
            target_link_libraries(test_metal_filmscan3 PRIVATE hypercine_standalone)
            add_test(NAME filmscan3_metal_required COMMAND test_metal_filmscan3)
            set_tests_properties(filmscan3_metal_required PROPERTIES LABELS "metal;gpu-required")
            # #45: a complete 4K CFHD encoder on Metal. A GPU-wavelet PASS alone is
            # not sufficient, so this compares whole samples and every hash.
            # #45 / #259, M3: several independent sessions at once. A single-session
            # test cannot catch a shared workspace, frame counter or hash state.
            add_executable(test_metal_multisession tests/test_metal_multisession.cpp)
            target_link_libraries(test_metal_multisession PRIVATE hypercine_standalone Threads::Threads)
            add_test(NAME filmscan3_metal_multisession COMMAND test_metal_multisession)
            set_tests_properties(filmscan3_metal_multisession PROPERTIES
                LABELS "metal;gpu-required;concurrency" TIMEOUT 3600)
            # #45 / #259: geometry independence across the qualified shape range.
            # A 1080p+4K pair does not prove the encoder is resolution-agnostic.
            add_executable(test_metal_filmscan3_geometry_matrix tests/test_metal_filmscan3_geometry_matrix.cpp)
            target_link_libraries(test_metal_filmscan3_geometry_matrix PRIVATE hypercine_standalone)
            add_test(NAME filmscan3_metal_geometry_matrix COMMAND test_metal_filmscan3_geometry_matrix)
            set_tests_properties(filmscan3_metal_geometry_matrix PROPERTIES
                LABELS "metal;gpu-required" TIMEOUT 3600)
            add_executable(test_metal_filmscan3_4k tests/test_metal_filmscan3_4k.cpp)
            target_link_libraries(test_metal_filmscan3_4k PRIVATE hypercine_standalone)
            add_test(NAME filmscan3_metal_4k_encoder COMMAND test_metal_filmscan3_4k)
            set_tests_properties(filmscan3_metal_4k_encoder PROPERTIES LABELS "metal;gpu-required" TIMEOUT 1800)
            # #45 S3: workspace admission before any allocation, replacement
            # overlap and rollback observation, and warm-path reuse.
            add_executable(test_metal_filmscan3_workspace tests/test_metal_filmscan3_workspace.cpp)
            target_link_libraries(test_metal_filmscan3_workspace PRIVATE hypercine_standalone)
            add_test(NAME filmscan3_metal_workspace COMMAND test_metal_filmscan3_workspace)
            set_tests_properties(filmscan3_metal_workspace PROPERTIES LABELS "metal;gpu-required;workspace;memory" TIMEOUT 1800)
            add_test(NAME filmscan3_metal_workspace_peak COMMAND test_metal_filmscan3_workspace --peak)
            set_tests_properties(filmscan3_metal_workspace_peak PROPERTIES
                LABELS "metal;gpu-required;workspace;memory" RUN_SERIAL TRUE TIMEOUT 1800)
            # Same host tool/writer, with mandatory Metal and per-stage scalar audit.
            add_executable(test_metal_inverse26 tests/test_metal_inverse26.cpp)
            target_include_directories(test_metal_inverse26 PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/src/metal")
            target_link_libraries(test_metal_inverse26 PRIVATE hypercine_standalone)
            add_test(NAME metal_inverse26_scalar_parity COMMAND test_metal_inverse26)
            set_tests_properties(metal_inverse26_scalar_parity PROPERTIES
                LABELS "metal;gpu-required" SKIP_RETURN_CODE 77 TIMEOUT 600)
            # Experimental only. Chains the existing inverse kernel. Not a public decoder.
            add_executable(test_experimental_reconstruct tests/test_experimental_reconstruct.cpp)
            target_include_directories(test_experimental_reconstruct PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/src/metal")
            target_link_libraries(test_experimental_reconstruct PRIVATE hypercine_standalone)
            add_test(NAME experimental_reconstruct_cpu_parity COMMAND test_experimental_reconstruct)
            set_tests_properties(experimental_reconstruct_cpu_parity PROPERTIES
                LABELS "metal;gpu-required;experimental" SKIP_RETURN_CODE 77 TIMEOUT 600)
            # Scale-2 caller coverage: mixed 0/2/0, null-snapshot carry, zero-only,
            # signed saturation, LL=8200 arithmetic and signed preflight bounds.
            add_executable(test_experimental_chain_scale tests/test_experimental_chain_scale.cpp)
            target_include_directories(test_experimental_chain_scale PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/src/metal")
            target_link_libraries(test_experimental_chain_scale PRIVATE hypercine_standalone)
            add_test(NAME experimental_chain_scale_contract COMMAND test_experimental_chain_scale)
            set_tests_properties(experimental_chain_scale_contract PROPERTIES
                LABELS "metal;gpu-required;experimental" SKIP_RETURN_CODE 77 TIMEOUT 600)
            # Fault injection: only scale_plane4 is absent; unscaled entries stay live.
            add_executable(test_experimental_chain_scale_missing tests/test_experimental_chain_scale_missing.cpp)
            target_include_directories(test_experimental_chain_scale_missing PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/src/metal")
            target_link_libraries(test_experimental_chain_scale_missing PRIVATE hypercine_standalone)
            add_test(NAME experimental_chain_scale_missing_pipeline COMMAND test_experimental_chain_scale_missing)
            set_tests_properties(experimental_chain_scale_missing_pipeline PROPERTIES
                LABELS "metal;gpu-required;experimental" SKIP_RETURN_CODE 77 TIMEOUT 600)
            add_executable(hypercine_encode_filmscan3_metal tools/hypercine_encode_filmscan3.cpp)
            target_compile_definitions(hypercine_encode_filmscan3_metal PRIVATE HYPERCINE_METAL_AUDIT=1)
            target_link_libraries(hypercine_encode_filmscan3_metal PRIVATE hypercine_standalone)
        endif()
        if(HYPERCINE_ENABLE_OPENCL)
            # GPU-required stage parity (no SKIP_RETURN_CODE: a missing GPU is red).
            add_executable(test_opencl_filmscan3 tests/test_opencl_filmscan3.cpp)
            target_link_libraries(test_opencl_filmscan3 PRIVATE hypercine_standalone)
            add_test(NAME opencl_filmscan3_gpu_parity COMMAND test_opencl_filmscan3 --gpu-required)
            set_tests_properties(opencl_filmscan3_gpu_parity PROPERTIES
                LABELS "opencl;gpu-required" TIMEOUT 1800)
            # The SDK-free claim is tested, not just documented: no Khronos header
            # in the tree and no OpenCL library in the binary's import table.
            find_package(Python3 COMPONENTS Interpreter REQUIRED)
            add_test(NAME opencl_sdk_free_contract
                     COMMAND "${Python3_EXECUTABLE}" -B
                     "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_opencl_sdk_free.py"
                     --binary $<TARGET_FILE:test_opencl_filmscan3>
                     --source-root "${CMAKE_CURRENT_SOURCE_DIR}")
            set_tests_properties(opencl_sdk_free_contract PROPERTIES
                LABELS "opencl;packaging" TIMEOUT 120)
        endif()
        if(HYPERCINE_ENABLE_VULKAN)
            add_executable(test_vulkan_packet_parity tests/test_vulkan_packet_parity.cpp)
            target_link_libraries(test_vulkan_packet_parity PRIVATE hypercine_standalone)
            add_test(NAME vulkan_packet_parity COMMAND test_vulkan_packet_parity)
            # Ordinary optional registration: exits 77 without a device. Explicit
            # --gpu-required runs remain separate native evidence.
            set_tests_properties(vulkan_packet_parity PROPERTIES
                LABELS "vulkan;encoder" SKIP_RETURN_CODE 77 TIMEOUT 1800)

            # CPU<->Vulkan parity can run on a software ICD. The separate
            # explicit --gpu-required run needs actual GPU and device-local evidence.
            add_executable(test_vulkan_resident tests/test_vulkan_resident.cpp)
            target_link_libraries(test_vulkan_resident PRIVATE hypercine_standalone)
            add_test(NAME vulkan_resident_parity COMMAND test_vulkan_resident)
            set_tests_properties(vulkan_resident_parity PROPERTIES
                LABELS "vulkan;encoder" SKIP_RETURN_CODE 77 TIMEOUT 1800)
            add_executable(test_vulkan_filmscan3 tests/test_vulkan_filmscan3.cpp)
            target_link_libraries(test_vulkan_filmscan3 PRIVATE hypercine_standalone)
            add_test(NAME vulkan_filmscan3_cpu_parity COMMAND test_vulkan_filmscan3)
            set_tests_properties(vulkan_filmscan3_cpu_parity PROPERTIES
                LABELS "vulkan;gpu-required"
                SKIP_RETURN_CODE 77)
            # Issue #420: that skip is honest on a device-less host, but a
            # required run that refuses and one that was never asked both end up
            # as a skip. This control runs the same binary with and without
            # --gpu-required and binds the two results, so a required run that
            # degrades to a skip fails instead of disappearing.
            add_test(NAME vulkan_filmscan3_device_refusal_control
                COMMAND "${Python3_EXECUTABLE}" -B
                "${PROJECT_SOURCE_DIR}/tests/test_vulkan_device_refusal.py"
                $<TARGET_FILE:test_vulkan_filmscan3>)
            add_test(NAME vulkan_filmscan3_device_refusal_control_optimized
                COMMAND "${Python3_EXECUTABLE}" -B -O
                "${PROJECT_SOURCE_DIR}/tests/test_vulkan_device_refusal.py"
                $<TARGET_FILE:test_vulkan_filmscan3>)
            set_tests_properties(vulkan_filmscan3_device_refusal_control
                vulkan_filmscan3_device_refusal_control_optimized PROPERTIES
                LABELS "vulkan;negative-control" TIMEOUT 1800)
            # #647: synthetic reopened-session identity decisions, no device needed.
            add_test(NAME vulkan_filmscan3_identity_self_test
                COMMAND test_vulkan_filmscan3 --identity-self-test)
            set_tests_properties(vulkan_filmscan3_identity_self_test PROPERTIES
                LABELS "vulkan;cpu-control" TIMEOUT 30)

            # #419: the admission rules and the per-buffer memory-type selector
            # are plain functions, so this gate runs on every host -- including
            # one with no Vulkan loader at all. No SKIP_RETURN_CODE on purpose.
            add_executable(test_vulkan_admission tests/test_vulkan_admission.cpp)
            target_sources(test_vulkan_admission PRIVATE src/vulkan/vulkan_admission.cpp)
            target_include_directories(test_vulkan_admission PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/src/vulkan")
            target_link_libraries(test_vulkan_admission PRIVATE hypercine_standalone Threads::Threads)
            add_test(NAME vulkan_admission_controls COMMAND test_vulkan_admission)
            set_tests_properties(vulkan_admission_controls PROPERTIES
                LABELS "vulkan;negative-control" TIMEOUT 120)

            # #419: fault-injected resource lifetime. Needs a real device because
            # it asserts on balanced create/destroy counts either side of a real
            # driver call, so it skips (77) where none exists.
            add_executable(test_vulkan_resource_faults tests/test_vulkan_resource_faults.cpp)
            target_link_libraries(test_vulkan_resource_faults PRIVATE hypercine_standalone Threads::Threads)
            add_test(NAME vulkan_resource_faults COMMAND test_vulkan_resource_faults)
            set_tests_properties(vulkan_resource_faults PROPERTIES
                LABELS "vulkan;negative-control"
                SKIP_RETURN_CODE 77 TIMEOUT 600)

            # #419: submission ownership and deferred disposal. Vulkan-free on
            # purpose: the arms that matter (wait fails twice, device loss at
            # submit and at wait, persistent unknown completion, missing destroy
            # entry point) must not be provoked by injecting faults into a live
            # driver and then really destroying pending work. The fake driver
            # below records call order instead.
            add_executable(test_vulkan_lifetime tests/test_vulkan_lifetime.cpp)
            target_sources(test_vulkan_lifetime PRIVATE src/vulkan/vulkan_lifetime.cpp)
            target_include_directories(test_vulkan_lifetime PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/src/vulkan")
            add_test(NAME vulkan_lifetime_ownership COMMAND test_vulkan_lifetime)
            set_tests_properties(vulkan_lifetime_ownership PROPERTIES
                LABELS "vulkan;negative-control" TIMEOUT 120)

            if(HYPERCINE_ENABLE_VULKAN_INVERSE)
                add_executable(test_vulkan_inverse_spatial tests/test_vulkan_inverse_spatial.cpp)
                target_include_directories(test_vulkan_inverse_spatial PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/src/vulkan")
                target_link_libraries(test_vulkan_inverse_spatial PRIVATE
                    hypercine_standalone hypercine_decode_spatial_attachment)
                add_test(NAME vulkan_inverse_spatial26 COMMAND test_vulkan_inverse_spatial)
                set_tests_properties(vulkan_inverse_spatial26 PROPERTIES
                    LABELS "vulkan;gpu-required" SKIP_RETURN_CODE 77 TIMEOUT 120)
                # Force a fresh loader process without an ICD on all platforms.
                set(inverse_no_icd "${CMAKE_CURRENT_BINARY_DIR}/missing-vulkan-inverse-icd.json")
                foreach(case IN ITEMS invalid-only expect-no-device)
                    add_test(NAME vulkan_inverse_spatial26_${case}
                        COMMAND ${CMAKE_COMMAND} -E env "VK_DRIVER_FILES=${inverse_no_icd}"
                                "VK_ICD_FILENAMES=${inverse_no_icd}"
                                $<TARGET_FILE:test_vulkan_inverse_spatial> --${case})
                    set_tests_properties(vulkan_inverse_spatial26_${case} PROPERTIES
                        LABELS "vulkan;capability-refusal" TIMEOUT 30)
                endforeach()
            endif()
            # #420 S3: capability-refusal matrix. Test-only; the fake loader is
            # reached through LD_LIBRARY_PATH in fresh child processes, never
            # linked. No SKIP_RETURN_CODE: a missing line or Exit 77 is red.
            # The matrix drives a fake libvulkan.so through LD_LIBRARY_PATH, which only exists on Linux.
            # The platform-neutral Vulkan tests above keep running on Windows.
            if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
                add_executable(test_vulkan_capability_refusal_probe tests/test_vulkan_capability_refusal_probe.cpp)
                target_link_libraries(test_vulkan_capability_refusal_probe PRIVATE hypercine_standalone)
                add_library(vulkan_refusal_fake SHARED tests/vulkan_refusal_fake.cpp)
                set_target_properties(vulkan_refusal_fake PROPERTIES
                    OUTPUT_NAME "vulkan" VERSION 1.0.0 SOVERSION 1)
                target_include_directories(vulkan_refusal_fake PRIVATE ${Vulkan_INCLUDE_DIRS})
                add_test(NAME vulkan_capability_refusal_matrix
                    COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_vulkan_capability_refusal.py"
                            --probe $<TARGET_FILE:test_vulkan_capability_refusal_probe>
                            --fake-dir $<TARGET_FILE_DIR:vulkan_refusal_fake>
                            --filmscan3 $<TARGET_FILE:test_vulkan_filmscan3>)
                set_tests_properties(vulkan_capability_refusal_matrix PROPERTIES
                    LABELS "vulkan;capability-refusal;linux" TIMEOUT 120)
                # #420 S23: named NVIDIA A2 / Mesa loader qualification, not generic Vulkan.
                # Opt in at configure time; the test itself still fails closed unless
                # HYPERCINE_S23_QUALIFIED_ENV=device=22 and its pinned prerequisites hold.
                # The wrapper invokes test_vulkan_filmscan3 with --gpu-required --require-a2
                # so each row binds the reopened discrete A2 session, not only discovery,
                # and accepts exactly one unambiguous stdout RESULT verdict.
                if(HYPERCINE_ENABLE_VULKAN_S23_QUALIFICATION)
                    add_test(NAME vulkan_implicit_layer_enable_environment
                        COMMAND "${Python3_EXECUTABLE}" -B
                            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_vulkan_implicit_layer_enable_environment.py"
                            "$<TARGET_FILE:test_vulkan_filmscan3>")
                    set_tests_properties(vulkan_implicit_layer_enable_environment PROPERTIES
                        LABELS "vulkan;linux;qualification" TIMEOUT 900 RUN_SERIAL TRUE)
                endif()
                # #420 S24: host-cached-memory gate. Test-only; Linux-only.
                add_executable(test_vulkan_host_cached_memory tests/test_vulkan_host_cached_memory.cpp)
                target_link_libraries(test_vulkan_host_cached_memory PRIVATE hypercine_standalone)
                add_test(NAME vulkan_host_cached_memory COMMAND test_vulkan_host_cached_memory)
                set_tests_properties(vulkan_host_cached_memory PROPERTIES
                    LABELS "vulkan;linux" TIMEOUT 300 RUN_SERIAL TRUE)
                # #420 S24 optional NVIDIA A2 qualification entry. OFF keeps the
                # default parity/controls inventory unchanged; ON adds a
                # separate named test that refuses every non-A2 session and
                # requires all three wall ceilings.
                if(HYPERCINE_ENABLE_VULKAN_S24_A2_QUALIFICATION)
                    add_test(NAME vulkan_host_cached_memory_a2
                        COMMAND test_vulkan_host_cached_memory --require-a2)
                    set_tests_properties(vulkan_host_cached_memory_a2 PROPERTIES
                        LABELS "vulkan;a2-qualification;linux" TIMEOUT 300 RUN_SERIAL TRUE)
                endif()
                # #420 S24 selector gate: portable, no Vulkan loader or device.
                # It calls the production admission helper used by
                # pick_buffer_memory_type(), and is separate from the A2 timing
                # gate above.
                add_executable(test_vulkan_memory_selector tests/test_vulkan_memory_selector.cpp)
                target_sources(test_vulkan_memory_selector PRIVATE src/vulkan/vulkan_admission.cpp)
                target_include_directories(test_vulkan_memory_selector PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/src/vulkan")
                target_link_libraries(test_vulkan_memory_selector PRIVATE hypercine_standalone)
                add_test(NAME vulkan_memory_selector_controls COMMAND test_vulkan_memory_selector)
                set_tests_properties(vulkan_memory_selector_controls PROPERTIES
                    LABELS "vulkan;memory-selector;linux" TIMEOUT 120)
            endif()
            if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
                add_executable(test_vulkan_host_cached_memory_4k tests/test_vulkan_host_cached_memory_4k.cpp)
                target_link_libraries(test_vulkan_host_cached_memory_4k PRIVATE hypercine_standalone)
                add_test(NAME vulkan_host_cached_memory_4k COMMAND test_vulkan_host_cached_memory_4k)
                set_tests_properties(vulkan_host_cached_memory_4k PROPERTIES
                    LABELS "vulkan;linux" TIMEOUT 600 RUN_SERIAL TRUE)
                # #420 S25 optional NVIDIA A2 qualification entry. OFF keeps
                # the default correctness inventory (parity/readback and
                # negative controls) green on any Vulkan host; ON adds a
                # separate named test that refuses every non-A2 session and
                # enforces the calibrated 260/150/170 ms 4K ceilings.
                if(HYPERCINE_ENABLE_VULKAN_S25_A2_QUALIFICATION)
                    add_test(NAME vulkan_host_cached_memory_4k_a2
                        COMMAND test_vulkan_host_cached_memory_4k --require-a2)
                    set_tests_properties(vulkan_host_cached_memory_4k_a2 PROPERTIES
                        LABELS "vulkan;a2-qualification;linux" TIMEOUT 600 RUN_SERIAL TRUE)
                endif()
            endif()
            # S26: opt-in llvmpipe qualification lane. On a host without an
            # explicit HYPERCINE_LLVMPIPE_ICD the test is not registered, so
            # it cannot pass for a generic Linux Vulkan test. There is no
            # SKIP_RETURN_CODE: a missing lane or device is red, never skip.
            if(CMAKE_SYSTEM_NAME STREQUAL "Linux" AND HYPERCINE_LLVMPIPE_ICD)
                add_test(NAME vulkan_host_cached_memory_4k_llvmpipe
                    COMMAND "${Python3_EXECUTABLE}" -B
                        "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_vulkan_host_cached_memory_4k_llvmpipe.py"
                        "$<TARGET_FILE:test_vulkan_host_cached_memory_4k>")
                set_tests_properties(vulkan_host_cached_memory_4k_llvmpipe PROPERTIES
                    LABELS "vulkan;linux;software;llvmpipe-opt-in" TIMEOUT 600 RUN_SERIAL TRUE
                    ENVIRONMENT "HYPERCINE_LLVMPIPE_ICD=${HYPERCINE_LLVMPIPE_ICD}")
            endif()
            # S27 shares S26's explicit opt-in: without HYPERCINE_LLVMPIPE_ICD
            # the ceilings lane is not registered, so a supported default
            # Vulkan configuration stays green instead of failing in the
            # wrapper's mandatory ICD check. With the opt-in set (even to a
            # missing/invalid path) both tests stay registered and fail closed
            # at run time; there is no SKIP_RETURN_CODE.
            if(CMAKE_SYSTEM_NAME STREQUAL "Linux" AND HYPERCINE_LLVMPIPE_ICD)
                add_test(NAME vulkan_host_cached_memory_4k_llvmpipe_ceilings
                    COMMAND "${Python3_EXECUTABLE}" -B
                        "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_vulkan_host_cached_memory_4k_llvmpipe_ceilings.py"
                        "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_vulkan_host_cached_memory_4k_llvmpipe.py"
                        "$<TARGET_FILE:test_vulkan_host_cached_memory_4k>")
                set_tests_properties(vulkan_host_cached_memory_4k_llvmpipe_ceilings PROPERTIES
                    LABELS "vulkan;linux;software;llvmpipe-opt-in" TIMEOUT 660 RUN_SERIAL TRUE
                    ENVIRONMENT "HYPERCINE_LLVMPIPE_ICD=${HYPERCINE_LLVMPIPE_ICD}")
            endif()
            # S28: opt-in NVIDIA A2 qualification lane. On a host without an
            # explicit HYPERCINE_A2_ICD the test is not registered, so an
            # unrelated AMD/NVIDIA/software host cannot turn the A2-calibrated
            # ceilings red. There is no SKIP_RETURN_CODE: a requested lane with
            # a missing device or manifest is red, never skip.
            if(CMAKE_SYSTEM_NAME STREQUAL "Linux" AND HYPERCINE_A2_ICD)
                add_test(NAME vulkan_host_cached_memory_4k_a2_ceilings
                    COMMAND "${Python3_EXECUTABLE}" -B
                        "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_vulkan_host_cached_memory_4k_a2_ceilings.py"
                        "$<TARGET_FILE:test_vulkan_host_cached_memory_4k>")
                set_tests_properties(vulkan_host_cached_memory_4k_a2_ceilings PROPERTIES
                    LABELS "vulkan;linux;nvidia-a2-opt-in" TIMEOUT 660 RUN_SERIAL TRUE
                    ENVIRONMENT "HYPERCINE_A2_ICD=${HYPERCINE_A2_ICD}")
            endif()
            # #420 S5a: 1080p throughput table, test-only. S5b rollback
            # accounting is blocked on #423 and is not implemented here.
            add_executable(test_vulkan_throughput_table tests/test_vulkan_throughput_table.cpp)
            target_link_libraries(test_vulkan_throughput_table PRIVATE hypercine_standalone)
            add_test(NAME vulkan_throughput_table COMMAND test_vulkan_throughput_table)
            set_tests_properties(vulkan_throughput_table PROPERTIES
                LABELS "vulkan;throughput;linux"
                TIMEOUT 600)
            if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
                add_executable(test_vulkan_host_memory_type tests/test_vulkan_host_memory_type.cpp)
                target_link_libraries(test_vulkan_host_memory_type PRIVATE hypercine_standalone)
                # S29 shares the explicit A2 and llvmpipe ICD opt-ins: without
                # both HYPERCINE_A2_ICD and HYPERCINE_LLVMPIPE_ICD the
                # two-device wrapper is not registered, so a default Linux
                # Vulkan configuration stays green instead of failing before
                # launch on a host without those specific ICDs. With the
                # opt-ins set (even to missing/invalid paths) the test stays
                # registered and fails closed at run time; there is no
                # SKIP_RETURN_CODE.
                if(HYPERCINE_A2_ICD AND HYPERCINE_LLVMPIPE_ICD)
                    add_test(NAME vulkan_host_memory_type
                        COMMAND "${Python3_EXECUTABLE}" -B
                            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_vulkan_host_memory_type_devices.py"
                            "$<TARGET_FILE:test_vulkan_host_memory_type>")
                    set_tests_properties(vulkan_host_memory_type PROPERTIES
                        LABELS "vulkan;linux;a2-opt-in;llvmpipe-opt-in" TIMEOUT 180 RUN_SERIAL TRUE
                        ENVIRONMENT "HYPERCINE_A2_ICD=${HYPERCINE_A2_ICD};HYPERCINE_LLVMPIPE_ICD=${HYPERCINE_LLVMPIPE_ICD}")
                endif()
            endif()

        endif()
        if(HYPERCINE_ENABLE_CUDA)
            # Test-only archived-input replay. Keep the default CLI CPU-only.
            add_executable(hypercine_encode_filmscan3_cuda_audit tools/hypercine_encode_filmscan3.cpp)
            target_compile_definitions(hypercine_encode_filmscan3_cuda_audit PRIVATE HYPERCINE_CUDA_AUDIT=1)
            target_link_libraries(hypercine_encode_filmscan3_cuda_audit PRIVATE hypercine_standalone CUDA::cudart)
            add_executable(hypercine_cuda_frontend_compare tools/hypercine_cuda_frontend_compare.cpp)
            target_include_directories(hypercine_cuda_frontend_compare PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/src/core")
            string(REPLACE ";" "," HYPERCINE_CUDA_ARCHITECTURES_REPORT "${CMAKE_CUDA_ARCHITECTURES}")
            target_compile_definitions(hypercine_cuda_frontend_compare PRIVATE
                HYPERCINE_CUDA_ARCHITECTURES_STRING="${HYPERCINE_CUDA_ARCHITECTURES_REPORT}")
            target_link_libraries(hypercine_cuda_frontend_compare PRIVATE hypercine_standalone CUDA::cudart)
            add_test(NAME cuda_filmscan3_complete_packet COMMAND hypercine_cuda_frontend_compare
                --output-dir "${CMAKE_CURRENT_BINARY_DIR}/cuda-filmscan3")
            set_tests_properties(cuda_filmscan3_complete_packet PROPERTIES
                LABELS "cuda;gpu-required" SKIP_RETURN_CODE 77 TIMEOUT 300)
            add_test(NAME cuda_filmscan3_negative_skip_kernel COMMAND hypercine_cuda_frontend_compare
                --negative-control skip-kernel)
            set_tests_properties(cuda_filmscan3_negative_skip_kernel PROPERTIES
                LABELS "cuda;negative-control" WILL_FAIL TRUE SKIP_RETURN_CODE 77 TIMEOUT 300)
            add_test(NAME cuda_filmscan3_negative_altered_output COMMAND hypercine_cuda_frontend_compare
                --negative-control alter-output)
            set_tests_properties(cuda_filmscan3_negative_altered_output PROPERTIES
                LABELS "cuda;negative-control" WILL_FAIL TRUE SKIP_RETURN_CODE 77 TIMEOUT 300)
            # A single proved difference in a band claimed bit-exact before
            # quantization must fail on its own. Quantization can absorb the
            # difference, so coefficient hashes and the packet stay byte-equal
            # here; only the stage check can catch it.
            add_test(NAME cuda_filmscan3_negative_pre_quantized_stage COMMAND hypercine_cuda_frontend_compare
                --negative-control alter-pre-quantized-stage)
            set_tests_properties(cuda_filmscan3_negative_pre_quantized_stage PROPERTIES
                LABELS "cuda;negative-control" WILL_FAIL TRUE SKIP_RETURN_CODE 77 TIMEOUT 300)
            # Issue #33 L1: geometry matrix, 16-frame session, reset, parallel
            # sessions and a real mid-frame CUDA failure. Registered here because
            # the standalone build returns before add_subdirectory(tests).
            #
            # Fail closed. Without --gpu-required the binary exits 77 when no CUDA
            # device is usable, and SKIP_RETURN_CODE 77 turns that into a CTest
            # skip, which is not a failure. A host with the toolkit but no usable
            # GPU would then report this gate green having tested nothing.
            # --gpu-required makes that path return 1. SKIP_RETURN_CODE is omitted:
            # this registration does not return 77, and leaving the property would
            # hide a later exit 77 as a skip.
            add_executable(test_cuda_multigeometry tests/test_cuda_multigeometry.cpp)
            target_include_directories(test_cuda_multigeometry PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/src/core"
                "${CMAKE_CURRENT_SOURCE_DIR}/src/cuda")
            target_link_libraries(test_cuda_multigeometry PRIVATE hypercine_standalone CUDA::cudart Threads::Threads)
            add_test(NAME cuda_filmscan3_multigeometry_sequence COMMAND test_cuda_multigeometry
                --gpu-required)
            set_tests_properties(cuda_filmscan3_multigeometry_sequence PROPERTIES
                LABELS "cuda;gpu-required" TIMEOUT 1800)
            # Host-portable subprocess and ffprobe text contract; runs without a GPU
            # so Windows CMD quoting and CRLF regressions are not masked by SKIP77.
            add_test(NAME cuda_filmscan3_tool_contract COMMAND test_cuda_multigeometry
                --tool-contract)
            set_tests_properties(cuda_filmscan3_tool_contract PROPERTIES
                LABELS "cuda;tool-contract" TIMEOUT 30)
        endif()
        add_executable(test_quantize_simd tests/test_quantize_simd.cpp)
        target_link_libraries(test_quantize_simd PRIVATE hypercine_standalone hypercine_cpu_isa)
        add_test(NAME filmscan3_quantize_simd COMMAND test_quantize_simd)
        set_tests_properties(filmscan3_quantize_simd PROPERTIES LABELS "cpu;simd;filmscan3" TIMEOUT 180)
        # The standalone CI build disables benchmarks. Exercise the same
        # sample checks there with fixed inputs and no timing threshold.
        add_executable(test_hash_cost_samples tests/test_hash_cost_samples.cpp)
        target_link_libraries(test_hash_cost_samples PRIVATE hypercine_standalone)
        add_test(NAME filmscan3_hash_cost_samples COMMAND test_hash_cost_samples)
        set_tests_properties(filmscan3_hash_cost_samples PROPERTIES
            LABELS "cpu;filmscan3;validation" TIMEOUT 30)
        add_executable(test_filmscan3 tests/test_filmscan3.cpp)
        target_link_libraries(test_filmscan3 PRIVATE hypercine_standalone)
        add_test(NAME filmscan3_api COMMAND test_filmscan3)
        # Issue #34 slice S3: CPU-only bit-exactness oracle probe. Emits the
        # 30-band FNV-64 words and normalized CFHD SHA-256 of the deterministic
        # Phase 3A sequences; tests/test_bitexact_oracle_gate.py compares them
        # with the committed corpus manifests.
        add_executable(test_bitexact_oracle_probe tests/test_bitexact_oracle_probe.cpp)
        target_link_libraries(test_bitexact_oracle_probe PRIVATE hypercine_standalone)
        add_test(NAME bitexact_oracle_gate
            COMMAND "${Python3_EXECUTABLE}" -B
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_bitexact_oracle_gate.py"
                --probe $<TARGET_FILE:test_bitexact_oracle_probe>)
        add_test(NAME bitexact_oracle_gate_optimized
            COMMAND "${Python3_EXECUTABLE}" -B -O
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_bitexact_oracle_gate.py"
                --probe $<TARGET_FILE:test_bitexact_oracle_probe>)
        set_tests_properties(bitexact_oracle_gate bitexact_oracle_gate_optimized
            PROPERTIES LABELS "bit-exact;reference-oracle;validation" TIMEOUT 300)
        # Issue #46: the shared six-profile quality mathematics (#29) is the only
        # table producer the encoder consumes. This pins the seam and the
        # fail-closed boundary for the five unqualified profiles.
        add_executable(test_profile_enter_contract tests/test_profile_enter_contract.cpp)
        target_include_directories(test_profile_enter_contract PRIVATE
            "${CMAKE_CURRENT_SOURCE_DIR}/src/core")
        target_link_libraries(test_profile_enter_contract PRIVATE
            hypercine_standalone hypercine_quality_state)
        add_test(NAME profile_enter_contract COMMAND test_profile_enter_contract)
        # Separate dated original-SDK missing-coverage corpus, never the old 16f inventory.
        set(HYPERCINE_SDK_GAP_CORPUS_ROOT "" CACHE PATH "Original SDK 120f/hold corpus")
        set(HYPERCINE_SDK_GAP_INDEX_SHA256 "" CACHE STRING "Pinned gap corpus transfer SHA256")
        find_package(Python3 COMPONENTS Interpreter REQUIRED)
        add_test(NAME p6_writer_trace_contract COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_p6_writer_trace.py")
        add_test(NAME p6_writer_trace_optimized COMMAND "${Python3_EXECUTABLE}" -O
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_p6_writer_trace.py")
        add_test(NAME p6_output_ownership_contract COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_p6_writer_parity.py")
        add_test(NAME p6_output_ownership_optimized COMMAND "${Python3_EXECUTABLE}" -O
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_p6_writer_parity.py")
        add_test(NAME filmscan3_output_safety COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_filmscan3_output_safety.py"
            --encoder $<TARGET_FILE:hypercine_encode_filmscan3>)
        add_executable(test_filmscan3_output_transaction tests/test_filmscan3_output_transaction.cpp)
        target_include_directories(test_filmscan3_output_transaction PRIVATE
            "${CMAKE_CURRENT_SOURCE_DIR}/tools")
        target_compile_features(test_filmscan3_output_transaction PRIVATE cxx_std_17)
        add_test(NAME filmscan3_output_transaction COMMAND test_filmscan3_output_transaction)
        add_test(NAME p6_output_cli_integration COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_p6_output_integration.py"
            --encoder $<TARGET_FILE:hypercine_encode_filmscan3>)
        # Issue #364: the six-profile measurement must read its index, manifests
        # and packets from the snapshots the corpus inventory pinned. Without
        # these, re-opening a path after verification stays green.
        add_test(NAME p6_profile_measure_contract COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_p6_profile_measure.py")
        add_test(NAME p6_profile_measure_optimized COMMAND "${Python3_EXECUTABLE}" -O
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_p6_profile_measure.py")
        set_tests_properties(p6_profile_measure_contract p6_profile_measure_optimized
            PROPERTIES LABELS "quality;oracle-contract" TIMEOUT 180)
        set_tests_properties(p6_output_ownership_contract p6_output_ownership_optimized
            filmscan3_output_safety filmscan3_output_transaction p6_output_cli_integration
            PROPERTIES LABELS "output-safety;negative-control" TIMEOUT 180)
        add_test(NAME p6_sdk_gap_negative_controls COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_p6_sdk_gap_gate.py")
        add_test(NAME p6_sdk_gap_historical_pre325 COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_p6_sdk_gap_gate.py"
            GapGateControls.test_historical_expected_to_fail_before_325)
        set_tests_properties(p6_sdk_gap_historical_pre325 PROPERTIES LABELS "historical;negative-control")
        set(HYPERCINE_WINDOWS_SDK_ROOT "" CACHE PATH "Read-only Windows issue321 groups A/B/C")
        add_test(NAME p6_windows_sdk_gate_contract COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_p6_windows_sdk_gate.py")
        if(HYPERCINE_WINDOWS_SDK_ROOT)
            if(NOT HYPERCINE_SDK_GAP_CORPUS_ROOT)
                message(FATAL_ERROR "Windows input provenance requires the independently pinned gap corpus")
            endif()
            foreach(group group-a-sequences group-b-hysteresis group-c-sdk-state)
                add_test(NAME p6_windows_sdk_${group} COMMAND "${Python3_EXECUTABLE}"
                    "${CMAKE_CURRENT_SOURCE_DIR}/tools/p6_windows_sdk_gate.py"
                    --corpus "${HYPERCINE_WINDOWS_SDK_ROOT}"
                    --gap-corpus "${HYPERCINE_SDK_GAP_CORPUS_ROOT}" --group ${group}
                    --encoder $<TARGET_FILE:hypercine_encode_filmscan3>
                    --work "${CMAKE_CURRENT_BINARY_DIR}/windows-sdk-work"
                    --report "${CMAKE_CURRENT_BINARY_DIR}/windows-sdk-${group}.json")
                set_tests_properties(p6_windows_sdk_${group} PROPERTIES
                    LABELS "reference-oracle;quality-profile" TIMEOUT 7200)
            endforeach()
            add_test(NAME p6_windows_sdk_comparison_negatives COMMAND "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_p6_windows_sdk_integration.py"
                --corpus "${HYPERCINE_WINDOWS_SDK_ROOT}")
            set_tests_properties(p6_windows_sdk_comparison_negatives PROPERTIES
                LABELS "reference-oracle;negative-control" TIMEOUT 600)
        endif()
        if(HYPERCINE_SDK_GAP_CORPUS_ROOT)
            string(LENGTH "${HYPERCINE_SDK_GAP_INDEX_SHA256}" sdk_gap_pin_length)
            if(NOT sdk_gap_pin_length EQUAL 64 OR NOT HYPERCINE_SDK_GAP_INDEX_SHA256 MATCHES "^[0-9a-f]+$")
                message(FATAL_ERROR "A pinned SDK gap corpus transfer SHA256 is required")
            endif()
            add_test(NAME p6_sdk_gap_negative_ramp COMMAND "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_SOURCE_DIR}/tools/p6_sdk_gap_gate.py"
                --corpus "${HYPERCINE_SDK_GAP_CORPUS_ROOT}"
                --index-sha256 "${HYPERCINE_SDK_GAP_INDEX_SHA256}"
                --encoder $<TARGET_FILE:hypercine_encode_filmscan3>
                --work "${CMAKE_CURRENT_BINARY_DIR}/sdk-gap-work"
                --report "${CMAKE_CURRENT_BINARY_DIR}/sdk-gap-report.json" --expect-negative-ramp)
            add_test(NAME p6_sdk_gap_comparison_negatives COMMAND "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_p6_sdk_gap_integration.py"
                --corpus "${HYPERCINE_SDK_GAP_CORPUS_ROOT}"
                --index-sha256 "${HYPERCINE_SDK_GAP_INDEX_SHA256}")
            set_tests_properties(p6_sdk_gap_comparison_negatives PROPERTIES
                LABELS "reference-oracle;negative-control" TIMEOUT 3600)
            add_test(NAME p6_sdk_gap_sequences COMMAND "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_SOURCE_DIR}/tools/p6_sdk_gap_gate.py"
                --corpus "${HYPERCINE_SDK_GAP_CORPUS_ROOT}"
                --index-sha256 "${HYPERCINE_SDK_GAP_INDEX_SHA256}"
                --encoder $<TARGET_FILE:hypercine_encode_filmscan3>
                --work "${CMAKE_CURRENT_BINARY_DIR}/sdk-gap-sequence-work"
                --report "${CMAKE_CURRENT_BINARY_DIR}/sdk-gap-sequence-report.json" --sequences-only)
            set_tests_properties(p6_sdk_gap_sequences PROPERTIES
                LABELS "reference-oracle;quality-profile" TIMEOUT 7200)
            set_tests_properties(p6_sdk_gap_negative_ramp PROPERTIES
                LABELS "reference-oracle;negative-control;non-qualifying" TIMEOUT 7200)
        endif()
        # Issue #46: the only admissible proof that the writer emits another
        # profile is the original Windows packet itself. Registered only when a
        # verified corpus is configured; a missing corpus is not a pass.
        if(HYPERCINE_QUALITY_ORACLE_ROOT)
            find_package(Python3 COMPONENTS Interpreter REQUIRED)
            add_test(NAME p6_six_profile_packets COMMAND "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_p6_writer_parity.py"
                --corpus "${HYPERCINE_QUALITY_ORACLE_ROOT}"
                --encoder $<TARGET_FILE:hypercine_encode_filmscan3>
                --geometry 1080p-16f --max-frames 16
                --work-root "${CMAKE_CURRENT_BINARY_DIR}")
            set_tests_properties(p6_six_profile_packets PROPERTIES
                LABELS "reference-oracle;quality-profile" TIMEOUT 7200)
            # The gate above is only worth its green result if it fails on the
            # things it claims to reject: a same-length tampered SDK packet, a
            # truncated trace, a reordered trace, and an occupied work run. These
            # controls are not optional, because a gate that always exits 0 looks
            # exactly like a passing one.
            add_test(NAME p6_gate_negative_controls COMMAND "${CMAKE_COMMAND}" -E env
                "HYPERCINE_QUALITY_ORACLE_ROOT=${HYPERCINE_QUALITY_ORACLE_ROOT}"
                "HYPERCINE_P6_ENCODER=$<TARGET_FILE:hypercine_encode_filmscan3>"
                "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_p6_gate_negative.py")
            set_tests_properties(p6_gate_negative_controls PROPERTIES
                LABELS "reference-oracle;quality-profile;negative-control" TIMEOUT 3600)
        endif()
        add_executable(test_filmscan3_geometry tests/test_filmscan3_geometry.cpp)
        target_link_libraries(test_filmscan3_geometry PRIVATE hypercine_standalone)
        add_test(NAME filmscan3_geometry COMMAND test_filmscan3_geometry)
        # Issue #383: a native planes entry exists so a generation loop can run
        # without the declared 8-bit/4:2:2 re-entry. It must be byte-equal to the
        # converted path, not a second input dialect.
        add_executable(test_cg709_simd tests/test_cg709_simd.cpp)
        target_link_libraries(test_cg709_simd PRIVATE hypercine_standalone hypercine_cpu_isa)
        add_test(NAME filmscan3_cg709_simd COMMAND test_cg709_simd)
        set_tests_properties(filmscan3_cg709_simd PROPERTIES LABELS "cpu;simd;filmscan3" TIMEOUT 180)
        add_executable(test_filmscan3_planes tests/test_filmscan3_planes.cpp)
        target_link_libraries(test_filmscan3_planes PRIVATE hypercine_standalone)
        add_test(NAME filmscan3_planes_domain COMMAND test_filmscan3_planes)
        # #383: CPU-only measurement on synthetic native planes. Keep the
        # measurement probe out of the public encoder and decoder libraries.
        add_executable(cpu_generation_probe tests/cpu_generation_probe.cpp)
        target_link_libraries(cpu_generation_probe PRIVATE HyperCine::Decoder hypercine_standalone)
        add_test(NAME cpu_generation_contract COMMAND "${Python3_EXECUTABLE}" -B
            "${PROJECT_SOURCE_DIR}/tests/test_cpu_generation_control.py" $<TARGET_FILE:cpu_generation_probe>)
        add_test(NAME cpu_generation_contract_optimized COMMAND "${Python3_EXECUTABLE}" -B -O
            "${PROJECT_SOURCE_DIR}/tests/test_cpu_generation_control.py" $<TARGET_FILE:cpu_generation_probe>)
        set_tests_properties(cpu_generation_contract cpu_generation_contract_optimized
            PROPERTIES LABELS "cpu;quality-control" TIMEOUT 120)
        # Separate current wavelet shape from the bounded FilmScan3 pixel budget.
        add_executable(test_filmscan3_geometry_budget tests/test_filmscan3_geometry_budget.cpp)
        target_link_libraries(test_filmscan3_geometry_budget PRIVATE hypercine_standalone)
        add_test(NAME filmscan3_geometry_budget COMMAND test_filmscan3_geometry_budget)
        # Issue #48 S3: the enclosing sample chunk of the real writer, read from
        # the bytes it emits, not from a model of its size tag.
        add_executable(test_filmscan3_writer_chunk_cap tests/test_filmscan3_writer_chunk_cap.cpp)
        target_link_libraries(test_filmscan3_writer_chunk_cap PRIVATE hypercine_standalone)
        add_test(NAME filmscan3_writer_chunk_cap COMMAND test_filmscan3_writer_chunk_cap)
        set_tests_properties(filmscan3_writer_chunk_cap PROPERTIES
            LABELS "geometry;chunk-cap" TIMEOUT 300)
        add_executable(test_filmscan3_memory tests/test_filmscan3_memory.cpp)
        target_link_libraries(test_filmscan3_memory PRIVATE hypercine_standalone)
        add_test(NAME filmscan3_memory COMMAND test_filmscan3_memory)
        set_tests_properties(filmscan3_memory PROPERTIES LABELS "cpu;validation;memory" TIMEOUT 60)
        # #45 S2: S1 workspace admission before any factory/allocation.
        add_executable(test_filmscan3_memory_admission tests/test_filmscan3_memory_admission.cpp)
        target_link_libraries(test_filmscan3_memory_admission PRIVATE hypercine_standalone)
        add_test(NAME filmscan3_memory_admission COMMAND test_filmscan3_memory_admission)
        set_tests_properties(filmscan3_memory_admission PROPERTIES
            LABELS "cpu;validation;memory" TIMEOUT 60)
        # #48 S4: bind the real FilmScan3 Writer to the 64-MiB chunk boundary.
        add_executable(test_filmscan3_writer_overflow
            tests/test_filmscan3_writer_overflow.cpp)
        target_link_libraries(test_filmscan3_writer_overflow PRIVATE
            hypercine_standalone)
        add_test(NAME filmscan3_writer_overflow
            COMMAND test_filmscan3_writer_overflow)
        set_tests_properties(filmscan3_writer_overflow PROPERTIES
            LABELS "geometry;chunk-cap" TIMEOUT 300)

        # #48 S2: the 12K/17K session answer and a refusal that allocates nothing.
        # Kept apart from the FFmpeg-gated capability matrix so this admission gate
        # runs everywhere and never needs an encode.
        add_executable(test_extreme_geometry_refusal tests/test_extreme_geometry_refusal.cpp)
        target_link_libraries(test_extreme_geometry_refusal PRIVATE hypercine_standalone)
        if(WIN32)
            target_link_libraries(test_extreme_geometry_refusal PRIVATE psapi)
        endif()
        add_test(NAME extreme_geometry_refusal COMMAND test_extreme_geometry_refusal)
        set_tests_properties(extreme_geometry_refusal PROPERTIES
            LABELS "cpu;capability" TIMEOUT 120
            PASS_REGULAR_EXPRESSION "EXTREME-REFUSAL PASS")

        add_test(NAME filmscan3_fixture_integrity COMMAND "${CMAKE_COMMAND}"
            "-DROOT=${CMAKE_SOURCE_DIR}" -P "${CMAKE_SOURCE_DIR}/tests/verify_filmscan3_fixtures.cmake")
        add_executable(test_entropy_bitexact tests/test_entropy_bitexact.cpp)
        target_link_libraries(test_entropy_bitexact PRIVATE hypercine_standalone)
        add_test(NAME entropy_bitexact COMMAND test_entropy_bitexact)
        # CPU-only GPU diagnostic report schema (#115/#168). No hypercine_core,
        # CFHDCodecStatic or CUDA; tests/CMakeLists.txt registers the same
        # target for non-standalone builds, which never share this configure.
        add_executable(test_gpu_diagnostic_report
            tests/test_gpu_diagnostic_report.cpp
            ${CMAKE_SOURCE_DIR}/benchmarks/gpu_diagnostic_report.cpp)
        target_include_directories(test_gpu_diagnostic_report PRIVATE
            ${CMAKE_SOURCE_DIR}/benchmarks)
        add_test(NAME test_gpu_diagnostic_report COMMAND test_gpu_diagnostic_report)
        set_tests_properties(test_gpu_diagnostic_report PROPERTIES
            LABELS "cpu;diagnostics" TIMEOUT 60)
        add_executable(test_entropy_pack_oracle tests/test_entropy_pack_oracle.cpp)
        target_link_libraries(test_entropy_pack_oracle PRIVATE hypercine_standalone)
        add_test(NAME entropy_pack_oracle COMMAND test_entropy_pack_oracle)
        set_tests_properties(entropy_pack_oracle PROPERTIES LABELS "cpu;entropy" TIMEOUT 30)
        add_executable(test_experimental_band_reader tests/test_experimental_band_reader.cpp)
        target_link_libraries(test_experimental_band_reader PRIVATE hypercine_standalone)
        if(HYPERCINE_ENABLE_METAL)
            target_include_directories(test_experimental_band_reader PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/src/metal")
            target_compile_definitions(test_experimental_band_reader PRIVATE
                HYPERCINE_EXPERIMENTAL_METAL_CHAIN=1)
        endif()
        add_test(NAME experimental_band_reader COMMAND test_experimental_band_reader)
        set_tests_properties(experimental_band_reader PROPERTIES LABELS "experimental;cpu" TIMEOUT 300)
        add_executable(test_standalone tests/test_standalone.cpp)
        target_link_libraries(test_standalone PRIVATE hypercine_standalone)
        foreach(stage color wavelet quantization entropy sample geometry)
            add_test(NAME standalone_${stage} COMMAND test_standalone ${stage})
        endforeach()
        add_test(NAME standalone_oracle_fixtures COMMAND "${CMAKE_COMMAND}"
            "-DFIXTURES=${CMAKE_CURRENT_SOURCE_DIR}/tests/fixtures/standalone"
            "-DENCODER=$<TARGET_FILE:hypercine_encode_smoke>"
            "-DOUTPUT=${CMAKE_CURRENT_BINARY_DIR}/oracle-fixture-check"
            -P "${CMAKE_CURRENT_SOURCE_DIR}/tests/verify_oracle_fixtures.cmake")
        find_package(Python3 COMPONENTS Interpreter REQUIRED)
        # #45: independently test the actual CMake Metal registration and
        # portable 4K packet/trace/geometry negative gates without a GPU.
        add_test(NAME filmscan3_4k_gate_contract COMMAND "${Python3_EXECUTABLE}"
            -O "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_filmscan3_4k_gate.py")
        add_test(NAME filmscan3_geometry_reference_p10 COMMAND "${Python3_EXECUTABLE}"
            -O "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_geometry_reference_p10.py")
        add_test(NAME filmscan3_geometry_validation COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_filmscan3_geometry_validation.py")
        # #364: the geometry gate reads each input at an admitted extent instead
        # of trusting a prior stat, so a regression in the reader fails here and
        # not only in a full native encode job. Normal and optimized.
        add_test(NAME filmscan3_geometry_bounds COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_filmscan3_geometry_bounds.py")
        add_test(NAME filmscan3_geometry_bounds_optimized COMMAND "${Python3_EXECUTABLE}" -B -O
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_filmscan3_geometry_bounds.py")
        set_tests_properties(filmscan3_geometry_bounds filmscan3_geometry_bounds_optimized
            PROPERTIES LABELS "cpu;validation;bounded-read" TIMEOUT 60)
        add_test(NAME filmscan3_report_provenance COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_filmscan3_report_provenance.py")
        add_test(NAME filmscan3_report_provenance_optimized COMMAND "${Python3_EXECUTABLE}" -B -O
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_filmscan3_report_provenance.py")
        set_tests_properties(filmscan3_report_provenance filmscan3_report_provenance_optimized
            PROPERTIES LABELS "validation;report-provenance" TIMEOUT 120)
        # #364: the pinned FilmScan3 corpus read must stay within its manifest
        # extent in both modes, so -O cannot drop a control.
        add_test(NAME filmscan3_bounded_corpus_read COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_validate_filmscan3_bounded.py")
        add_test(NAME filmscan3_bounded_corpus_read_optimized COMMAND "${Python3_EXECUTABLE}" -B -O
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_validate_filmscan3_bounded.py")
        set_tests_properties(filmscan3_bounded_corpus_read filmscan3_bounded_corpus_read_optimized
            PROPERTIES LABELS "validation;bounded-read" TIMEOUT 30)
        # #364: the generated-build-tree archive scan must stay within its
        # extent in both modes, so -O cannot drop a read control.
        add_test(NAME upstream_off_archive_scan COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_upstream_off_archive_scan.py")
        add_test(NAME upstream_off_archive_scan_optimized COMMAND "${Python3_EXECUTABLE}" -B -O
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_upstream_off_archive_scan.py")
        set_tests_properties(upstream_off_archive_scan upstream_off_archive_scan_optimized
            PROPERTIES LABELS "validation;bounded-read" TIMEOUT 30)
        # Optional private F1 original-artifact replay. Not a default pixel-oracle claim.
        add_test(NAME rgb444_rg48_replay_contract COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_rgb444_rg48_replay.py"
            --probe $<TARGET_FILE:test_rgb444_rg48>)
        set(HYPERCINE_RGB444_F1_ROOT "" CACHE PATH "Optional existing F1 root with 128 and 1080p-RGB_444 directories")
        if(HYPERCINE_RGB444_F1_ROOT)
            add_test(NAME rgb444_rg48_f1_sources COMMAND "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_rgb444_rg48.py"
                --f1-root "${HYPERCINE_RGB444_F1_ROOT}" --probe $<TARGET_FILE:test_rgb444_rg48>
                --report "${CMAKE_CURRENT_BINARY_DIR}/rgb444-rg48-f1-report.json")
            set_tests_properties(rgb444_rg48_f1_sources PROPERTIES TIMEOUT 300)
        endif()
        add_subdirectory(tests/scalar_inverse_research)
        # Issue #782 first slice: test-only reduced-resolution geometry and CPU
        # synthetic-band reference; registered in the strict standalone inventory.
        add_subdirectory(tests/reduced_decode_reference)
        add_test(NAME original_descale_review_contract
            COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_original_descale_review.py")
        add_test(NAME gop2_original_stage_contract
            COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_gop2_stage_contract.py")
        # Seal/verify refusals on a synthetic tree; no private corpus is read.
        add_test(NAME gop2_stage_seal_contract
            COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_gop2_stage_seal.py")
        add_test(NAME gop2_reference_inventory_integrity
            COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_gop2_reference_inventory.py")
        add_test(NAME windows_reference_inputs COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_windows_reference.py"
            --probe $<TARGET_FILE:hypercine_reference_probe> --inputs-only
            --output "${CMAKE_CURRENT_BINARY_DIR}/windows-reference-inputs-report.json")
        add_test(NAME windows_reference_report_artifact COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/check_windows_report_artifact.py"
            --report "${CMAKE_CURRENT_BINARY_DIR}/windows-reference-inputs-report.json"
            --probe $<TARGET_FILE:hypercine_reference_probe>)
        set_tests_properties(windows_reference_report_artifact PROPERTIES
            DEPENDS windows_reference_inputs TIMEOUT 30)
        add_test(NAME windows_reference_report_provenance COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_report_provenance.py")
        add_test(NAME windows_reference_guardrails COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_windows_reference.py")
        add_test(NAME windows_reference_parser COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_reference_sample.py")
        # Issue #364: corpus artifacts are admitted by their pinned byte_length
        # and read in bounded chunks; a grown, truncated or non-regular artifact
        # is refused before it is hashed.
        add_test(NAME windows_reference_bounds COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_windows_reference_bounds.py")
        add_test(NAME windows_reference_bounds_optimized COMMAND "${Python3_EXECUTABLE}" -B -O
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_windows_reference_bounds.py")
        set_tests_properties(windows_reference_bounds windows_reference_bounds_optimized
            PROPERTIES LABELS "validation;reference-oracle;bounded-read" TIMEOUT 60)
        add_test(NAME optimized_standalone_acceptance COMMAND "${Python3_EXECUTABLE}" -O
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_optimized_standalone_acceptance.py")
        # Issue #303 S9: the mandatory gate binds its own source files. A
        # missing runner or gate file must fail configuration, not stay
        # invisible until CTest finally tries to run the registration.
        foreach(guard_file IN ITEMS
                "${PROJECT_SOURCE_DIR}/ci/run_standalone.py"
                "${PROJECT_SOURCE_DIR}/ci/test_standalone_gate.py")
            if(NOT EXISTS "${guard_file}" OR IS_DIRECTORY "${guard_file}")
                message(FATAL_ERROR "Required standalone gate source missing: ${guard_file}")
            endif()
        endforeach()
        add_test(NAME standalone_gate_guardrails COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/ci/test_standalone_gate.py")
        # #303: the mirrored gate measured 45-60 s on the Windows host, so the
        # 60 s ceiling was reached or exceeded; bound it at 180 s.
        set_tests_properties(standalone_gate_guardrails PROPERTIES
            LABELS "validation;gate-integrity" TIMEOUT 180)
        # Issue #303 S11: the upstream verifier sources the runner imports
        # and the gate requires must also fail configuration when missing;
        # a deleted verifier is not left to fail only when the gate runs.
        foreach(guard_file IN ITEMS
                "${PROJECT_SOURCE_DIR}/ci/check_upstream_immutable.py"
                "${PROJECT_SOURCE_DIR}/ci/test_upstream_immutable.py")
            if(NOT EXISTS "${guard_file}" OR IS_DIRECTORY "${guard_file}")
                message(FATAL_ERROR "Required standalone upstream verifier source missing: ${guard_file}")
            endif()
        endforeach()
        # Issue #303 S12: every .py/.json source argument of the mandatory
        # standalone commands must exist when configuring, not only when CTest
        # runs it; the helper imports the runner, so it follows the S11 guard.
        execute_process(
            COMMAND "${Python3_EXECUTABLE}" -B
                "${PROJECT_SOURCE_DIR}/ci/check_required_command_sources.py"
                "${PROJECT_SOURCE_DIR}"
            RESULT_VARIABLE required_command_sources_result
            ERROR_VARIABLE required_command_sources_error)
        if(NOT required_command_sources_result STREQUAL "0")
            message(FATAL_ERROR "${required_command_sources_error}")
        endif()
        # Issue #303 S14: the six remaining {source} fixture arguments of
        # the mandatory standalone commands (four files, two directories)
        # must exist with the expected type when configuring; the helper
        # imports the S12 helper, so it follows the S12 guard.
        execute_process(
            COMMAND "${Python3_EXECUTABLE}" -B
                "${PROJECT_SOURCE_DIR}/ci/check_required_command_fixture_sources.py"
                "${PROJECT_SOURCE_DIR}"
            RESULT_VARIABLE required_command_fixture_sources_result
            ERROR_VARIABLE required_command_fixture_sources_error)
        if(NOT required_command_fixture_sources_result STREQUAL "0")
            message(FATAL_ERROR "${required_command_fixture_sources_error}")
        endif()
        add_test(NAME rgb444_packet_probe COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/reference_formats/test_rgb444_probe.py")
        # Issue #37: the measured band contract of original RGB444 packets. This
        # is a read-only measurement of declared geometry and quant/scale values;
        # it is not an encoder, transform or decode claim.
        add_test(NAME rgb444_band_contract COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/reference_formats/test_rgb444_band_contract.py")
        # Issue #18: the corpus-free RGBA4444 family identity. The decoder
        # downgrades an RGBA tag that declares three channels, so the identity
        # must be a tested rule rather than an assumption in the probe.
        add_test(NAME rgba4444_family_identity COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/reference_formats/test_rgba4444_identity.py")
        # Issue #36: the manifest schema must admit both exporter tiers and the
        # qualified-use ledger must stay relative and corpus-free.
        add_test(NAME format_manifest_schema COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/reference_formats/test_manifest_schema.py")
        set_tests_properties(format_manifest_schema PROPERTIES
            LABELS "reference-oracle;validation" TIMEOUT 60)
        # Issue #18 S4: the synthetic RGBA4444 p12 reference-model report. The
        # gate regenerates the committed report from the deterministic fixture;
        # it is not an original-packet, alpha-pixel or production claim.
        add_test(NAME rgba4444_reference_report COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/reference_formats/test_rgba4444_reference.py")
        # Issue #18/#36: three original FilmScan1 packets bound by hash.
        # Corpus bytes stay outside git. The corpus re-measure runs only when
        # HYPERCINE_RGBA4444_F1_ROOT or HYPERCINE_GOLDEN_DIR exposes format-f1.
        add_test(NAME rgba4444_f1_alpha_binding COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/reference_formats/test_rgba4444_f1_alpha_binding.py")
        # Issue #37: the format-specific p12 band table pinned from the corpus.
        # Synthetic cases always run; the corpus comparison runs when the private
        # F1 root is configured through HYPERCINE_RGB444_F1_ROOT.
        add_test(NAME rgb444_p12_quality_pin COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/reference_formats/test_rgb444_p12_quality.py")
        # Issue #17 S4: the mutation runner compiles single-rule mutants of the
        # p12 reference model in throwaway copies outside the source tree and
        # requires a witnessed red predicate for each; a survivor fails.
        add_test(NAME rgb444_p12_mutants COMMAND "${Python3_EXECUTABLE}" -B
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/reference_formats/run_rgb444_p12_mutants.py"
            --build-dir "${CMAKE_CURRENT_BINARY_DIR}")
        add_test(NAME windows_reference_sdk_coefficients COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_reference_sample.py"
            --probe $<TARGET_FILE:hypercine_reference_probe>)
        set(HYPERCINE_REFERENCE_CORPUS_ROOT "" CACHE PATH "Optional extracted Windows Tier A corpus")
        if(HYPERCINE_REFERENCE_CORPUS_ROOT)
            add_test(NAME windows_reference_binaries COMMAND "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_reference_sample.py"
                --corpus-root "${HYPERCINE_REFERENCE_CORPUS_ROOT}" --probe $<TARGET_FILE:hypercine_reference_probe>)
        endif()
        add_test(NAME filmscan3_autonomous_manifest COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_filmscan3.py"
            --probe $<TARGET_FILE:hypercine_reference_probe> --encoder $<TARGET_FILE:hypercine_encode_filmscan3>)
        add_test(NAME filmscan3_sequence_manifest COMMAND "${Python3_EXECUTABLE}"
            "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_filmscan3.py"
            --probe $<TARGET_FILE:hypercine_reference_probe> --encoder $<TARGET_FILE:hypercine_encode_filmscan3> --sequence)
        if(HYPERCINE_REFERENCE_CORPUS_ROOT)
            add_test(NAME filmscan3_actual_tier_a COMMAND "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_filmscan3.py"
                --probe $<TARGET_FILE:hypercine_reference_probe> --encoder $<TARGET_FILE:hypercine_encode_filmscan3>
                --corpus-root "${HYPERCINE_REFERENCE_CORPUS_ROOT}" --inject-metadata)
        endif()
        set(HYPERCINE_FS3_SEQUENCE_ROOT "" CACHE PATH "Optional verified 120-frame Windows FS3 corpus")
        if(HYPERCINE_FS3_SEQUENCE_ROOT)
            add_test(NAME filmscan3_actual_sequence COMMAND "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_filmscan3.py"
                --probe $<TARGET_FILE:hypercine_reference_probe> --encoder $<TARGET_FILE:hypercine_encode_filmscan3>
                --corpus-root "${HYPERCINE_FS3_SEQUENCE_ROOT}" --sequence --inject-metadata)
        endif()
        find_program(HYPERCINE_FFMPEG_EXECUTABLE NAMES ffmpeg)
        find_program(HYPERCINE_FFPROBE_EXECUTABLE NAMES ffprobe)
        if(HYPERCINE_REQUIRE_EXTERNAL_DECODE AND
           (NOT HYPERCINE_FFMPEG_EXECUTABLE OR NOT HYPERCINE_FFPROBE_EXECUTABLE))
            message(FATAL_ERROR "External decode gate requires both FFmpeg and ffprobe")
        endif()
        if(HYPERCINE_FFMPEG_EXECUTABLE AND HYPERCINE_FFPROBE_EXECUTABLE)
            find_package(Python3 COMPONENTS Interpreter REQUIRED)
            # #259: pass the configured tools to the CUDA multigeometry CTest
            # through its own CTest environment, not through shell overrides.
            # Guard the target: CPU-only builds do not register this test.
            if(TARGET test_cuda_multigeometry AND TEST cuda_filmscan3_multigeometry_sequence)
                # CTest splits ENVIRONMENT at semicolons, even inside tool paths.
                if(HYPERCINE_FFMPEG_EXECUTABLE MATCHES ";" OR
                   HYPERCINE_FFPROBE_EXECUTABLE MATCHES ";")
                    message(FATAL_ERROR "CUDA multigeometry tool paths cannot contain semicolons")
                endif()
                set_tests_properties(cuda_filmscan3_multigeometry_sequence PROPERTIES
                    ENVIRONMENT "HYPERCINE_FFMPEG_EXECUTABLE=${HYPERCINE_FFMPEG_EXECUTABLE};HYPERCINE_FFPROBE_EXECUTABLE=${HYPERCINE_FFPROBE_EXECUTABLE}")
            endif()
            # P7 public independent 24-packet FFmpeg audit; not a matched SDK oracle.
            add_subdirectory(tests/macos_decode_portability)
            if(HYPERCINE_ENABLE_CUDA)
                add_test(NAME cuda_filmscan3_ffmpeg_decode COMMAND "${Python3_EXECUTABLE}"
                    "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_cuda_filmscan3.py"
                    --compare $<TARGET_FILE:hypercine_cuda_frontend_compare>
                    --ffmpeg "${HYPERCINE_FFMPEG_EXECUTABLE}"
                    --output-dir "${CMAKE_CURRENT_BINARY_DIR}/cuda-filmscan3-ffmpeg")
                set_tests_properties(cuda_filmscan3_ffmpeg_decode PROPERTIES
                    LABELS "cuda;gpu-required;external-decode" SKIP_RETURN_CODE 77 TIMEOUT 300)
                # The single-frame gate above cannot speak for a sequence: it decodes
                # one packet per side, and the comparator writes per-frame files only
                # when --frames > 1. A recorded "3 ordered frames" run therefore had
                # no independent decode behind it at all. This registers the same
                # validator with three ordered frames, so every frame of the session
                # is decoded separately and its 30 stage hashes are read back.
                add_test(NAME cuda_filmscan3_sequence_ffmpeg_decode COMMAND "${Python3_EXECUTABLE}"
                    "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_cuda_filmscan3.py"
                    --compare $<TARGET_FILE:hypercine_cuda_frontend_compare>
                    --ffmpeg "${HYPERCINE_FFMPEG_EXECUTABLE}"
                    --output-dir "${CMAKE_CURRENT_BINARY_DIR}/cuda-filmscan3-sequence-ffmpeg"
                    --frames 3)
                set_tests_properties(cuda_filmscan3_sequence_ffmpeg_decode PROPERTIES
                    LABELS "cuda;gpu-required;external-decode" SKIP_RETURN_CODE 77 TIMEOUT 600)
            endif()
            # #249 review: prove the validator never disturbs a caller's output
            # directory. Needs no GPU and no CUDA build, so it is registered
            # outside the CUDA gate and runs on every FFmpeg-enabled builder.
            # #789 HOLD: the portable file/subdirectory sentinel contract never
            # needs the Windows symlink privilege, so it is its own always-running
            # test; the live symlink arm keeps the platform-required skip (77).
            add_test(NAME cuda_filmscan3_output_dir_negative COMMAND "${Python3_EXECUTABLE}" -B
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_cuda_filmscan3_output_dir.py"
                --arm portable)
            set_tests_properties(cuda_filmscan3_output_dir_negative PROPERTIES
                LABELS "cuda;output-dir;no-gpu" TIMEOUT 120
                PASS_REGULAR_EXPRESSION "CUDA-OUTPUT-DIR-NEGATIVE: PASS")
            add_test(NAME cuda_filmscan3_output_dir_symlink_negative COMMAND "${Python3_EXECUTABLE}" -B
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_cuda_filmscan3_output_dir.py"
                --arm symlink)
            set_tests_properties(cuda_filmscan3_output_dir_symlink_negative PROPERTIES
                SKIP_RETURN_CODE 77
                LABELS "cuda;output-dir;no-gpu;platform-required" TIMEOUT 120
                PASS_REGULAR_EXPRESSION "CUDA-OUTPUT-DIR-SYMLINK-NEGATIVE: PASS")
            # #45: a real 4K FFmpeg gate with its own negative controls. Kept apart
            # from the 1080p evidence so a 4K claim always has a 4K decode behind it.
            if(HYPERCINE_ENABLE_METAL)
                add_test(NAME filmscan3_metal_4k_ffmpeg_gate COMMAND "${Python3_EXECUTABLE}"
                    "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_filmscan3_4k_ffmpeg.py"
                    --encoder $<TARGET_FILE:hypercine_encode_filmscan3_metal>
                    --cpu-encoder $<TARGET_FILE:hypercine_encode_filmscan3>
                    --require-metal --frames 16
                    --ffmpeg "${HYPERCINE_FFMPEG_EXECUTABLE}"
                    --ffprobe "${HYPERCINE_FFPROBE_EXECUTABLE}")
                set_tests_properties(filmscan3_metal_4k_ffmpeg_gate PROPERTIES
                    LABELS "metal;gpu-required;external-decode" TIMEOUT 1800 RUN_SERIAL TRUE)
            endif()
            # #259 capability contract: refuses before allocating, then encodes a
            # geometry matrix and decodes each packet with FFmpeg. Registered here
            # because it needs both ffmpeg and ffprobe -- without them the matrix
            # half would be untested and the test would pass on the contract alone.
            add_executable(test_encoder_capability
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_encoder_capability.cpp")
            target_include_directories(test_encoder_capability PRIVATE
                "${CMAKE_CURRENT_SOURCE_DIR}/src"
                "${CMAKE_CURRENT_SOURCE_DIR}/tests")
            target_link_libraries(test_encoder_capability PRIVATE hypercine_standalone)
            add_test(NAME encoder_capability_contract COMMAND test_encoder_capability)
            set_tests_properties(encoder_capability_contract PROPERTIES
                LABELS "cpu;capability;external-decode" TIMEOUT 1800
                ENVIRONMENT "HYPERCINE_FFMPEG_EXECUTABLE=${HYPERCINE_FFMPEG_EXECUTABLE};HYPERCINE_FFPROBE_EXECUTABLE=${HYPERCINE_FFPROBE_EXECUTABLE}"
                PASS_REGULAR_EXPRESSION "PASS capability contract and encoded matrix")
            add_test(NAME filmscan3_geometry_external_decode COMMAND "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_filmscan3_geometry.py"
                --encoder $<TARGET_FILE:test_filmscan3_geometry>
                --ffmpeg "${HYPERCINE_FFMPEG_EXECUTABLE}" --ffprobe "${HYPERCINE_FFPROBE_EXECUTABLE}"
                --output-dir "${CMAKE_CURRENT_BINARY_DIR}/geometry-p4")
            set_tests_properties(filmscan3_geometry_external_decode PROPERTIES TIMEOUT 600)
            add_test(NAME filmscan3_external_decode COMMAND "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_filmscan3.py"
                --probe $<TARGET_FILE:hypercine_reference_probe> --encoder $<TARGET_FILE:hypercine_encode_filmscan3>
                --ffmpeg "${HYPERCINE_FFMPEG_EXECUTABLE}")
            # Exercise the real CLI trace contract on CPU too. The required
            # Metal variant stays separate; a mocked trace must not hide a
            # profile spelling that rejects the actual encoder's output.
            add_test(NAME filmscan3_cli_4k_ffmpeg_gate COMMAND "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_filmscan3_4k_ffmpeg.py"
                --encoder $<TARGET_FILE:hypercine_encode_filmscan3> --frames 1
                --ffmpeg "${HYPERCINE_FFMPEG_EXECUTABLE}"
                --ffprobe "${HYPERCINE_FFPROBE_EXECUTABLE}")
            set_tests_properties(filmscan3_cli_4k_ffmpeg_gate PROPERTIES
                LABELS "cpu;cli;external-decode;output-safety" TIMEOUT 180)
            # #45: the geometry contract of the real validator, not a wrapper
            # around it. Wrong geometries must be rejected with the reason that
            # was actually intended, and the manifest geometry must still pass.
            add_test(NAME filmscan3_geometry_negative_gate COMMAND "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_filmscan3_geometry_negative.py"
                --validator "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_filmscan3.py"
                --probe $<TARGET_FILE:hypercine_reference_probe>
                --encoder $<TARGET_FILE:hypercine_encode_filmscan3>)
            set_tests_properties(filmscan3_geometry_negative_gate PROPERTIES
                LABELS "validation;negative-control" TIMEOUT 900)
            add_test(NAME standalone_external_decode COMMAND "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_standalone.py"
                --encoder $<TARGET_FILE:hypercine_encode_smoke>
                --ffmpeg "${HYPERCINE_FFMPEG_EXECUTABLE}"
                --ffprobe "${HYPERCINE_FFPROBE_EXECUTABLE}"
                --output-dir "${CMAKE_CURRENT_BINARY_DIR}/samples")
            foreach(geometry 256x256 1920x1080 128x24 384x40 4096x24 128x4096 2048x1024)
                string(REPLACE "x" ";" dimensions "${geometry}")
                list(GET dimensions 0 width)
                list(GET dimensions 1 height)
                set(patterns flat canonical)
                if(geometry STREQUAL "256x256" OR geometry STREQUAL "1920x1080")
                    set(patterns flat gradient canonical noise checker edges impulse)
                endif()
                add_test(NAME standalone_external_${geometry} COMMAND "${Python3_EXECUTABLE}"
                    "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_standalone.py"
                    --encoder $<TARGET_FILE:hypercine_encode_smoke>
                    --ffmpeg "${HYPERCINE_FFMPEG_EXECUTABLE}" --ffprobe "${HYPERCINE_FFPROBE_EXECUTABLE}"
                    --width ${width} --height ${height} --patterns ${patterns}
                    --output-dir "${CMAKE_CURRENT_BINARY_DIR}/samples-${geometry}")
            endforeach()
            add_test(NAME standalone_windows_oracle_replay COMMAND "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/run_isolated_oracle_replay.py"
                --windows-fixtures "${CMAKE_CURRENT_SOURCE_DIR}/tests/fixtures/windows-oracle"
                --ffmpeg "${HYPERCINE_FFMPEG_EXECUTABLE}"
                --ffprobe "${HYPERCINE_FFPROBE_EXECUTABLE}"
                --scratch-parent "${CMAKE_CURRENT_BINARY_DIR}/windows-oracle-replay")
            add_test(NAME standalone_oracle_replay_isolation COMMAND "${Python3_EXECUTABLE}"
                "-B" "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_isolated_oracle_replay.py")
            set_tests_properties(standalone_oracle_replay_isolation PROPERTIES
                LABELS "validation;reference-oracle;negative-control" TIMEOUT 60)
            # Issue #303 S10: labels/timeouts for the mandatory names that
            # depend on the configured FFmpeg/ffprobe pair.
            set_tests_properties(filmscan3_external_decode
                PROPERTIES LABELS "external-decode;filmscan3;validation" TIMEOUT 300)
            set_tests_properties(filmscan3_geometry_external_decode
                PROPERTIES LABELS "external-decode;filmscan3;geometry;validation")
            set_tests_properties(standalone_external_128x24 standalone_external_128x4096
                standalone_external_1920x1080 standalone_external_2048x1024
                standalone_external_256x256 standalone_external_384x40
                standalone_external_4096x24 standalone_external_decode
                PROPERTIES LABELS "external-decode;validation" TIMEOUT 300)
            set_tests_properties(standalone_windows_oracle_replay
                PROPERTIES LABELS "external-decode;reference-oracle;validation" TIMEOUT 300)
        else()
            message(STATUS "Optional standalone external decode test not registered: FFmpeg/ffprobe unavailable")
        endif()
        if(HYPERCINE_ENABLE_METAL)
            foreach(gate autonomous_manifest sequence_manifest actual_tier_a actual_sequence external_decode)
                if(TEST filmscan3_${gate})
                    set(extra)
                    if(gate STREQUAL "sequence_manifest" OR gate STREQUAL "actual_sequence")
                        list(APPEND extra --sequence)
                    endif()
                    if(gate STREQUAL "actual_tier_a")
                        list(APPEND extra --corpus-root "${HYPERCINE_REFERENCE_CORPUS_ROOT}" --inject-metadata)
                    elseif(gate STREQUAL "actual_sequence")
                        list(APPEND extra --corpus-root "${HYPERCINE_FS3_SEQUENCE_ROOT}" --inject-metadata)
                    elseif(gate STREQUAL "external_decode")
                        list(APPEND extra --ffmpeg "${HYPERCINE_FFMPEG_EXECUTABLE}")
                    endif()
                    add_test(NAME filmscan3_metal_${gate} COMMAND "${Python3_EXECUTABLE}"
                        "${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_filmscan3.py"
                        --probe $<TARGET_FILE:hypercine_reference_probe>
                        --encoder $<TARGET_FILE:hypercine_encode_filmscan3_metal>
                        --cpu-encoder $<TARGET_FILE:hypercine_encode_filmscan3>
                        --report "${CMAKE_CURRENT_BINARY_DIR}/metal-${gate}.json" ${extra})
                    set_tests_properties(filmscan3_metal_${gate} PROPERTIES
                        LABELS "metal;gpu-required"
                        ENVIRONMENT "HYPERCINE_TEST_COMPILER=${CMAKE_CXX_COMPILER_ID} ${CMAKE_CXX_COMPILER_VERSION} (${CMAKE_CXX_COMPILER})")
                endif()
            endforeach()
        endif()
        # Record the compiler that built these binaries, including on MSVC hosts
        # where a Unix-style c++ command need not exist.
        set_tests_properties(windows_reference_inputs filmscan3_autonomous_manifest filmscan3_sequence_manifest PROPERTIES
            ENVIRONMENT "HYPERCINE_TEST_COMPILER=${CMAKE_CXX_COMPILER_ID} ${CMAKE_CXX_COMPILER_VERSION} (${CMAKE_CXX_COMPILER})")
        if(TEST filmscan3_external_decode)
            set_tests_properties(filmscan3_external_decode PROPERTIES
                ENVIRONMENT "HYPERCINE_TEST_COMPILER=${CMAKE_CXX_COMPILER_ID} ${CMAKE_CXX_COMPILER_VERSION} (${CMAKE_CXX_COMPILER})")
        endif()
        foreach(binary_test filmscan3_actual_tier_a filmscan3_actual_sequence)
            if(TEST ${binary_test})
                set_tests_properties(${binary_test} PROPERTIES
                    ENVIRONMENT "HYPERCINE_TEST_COMPILER=${CMAKE_CXX_COMPILER_ID} ${CMAKE_CXX_COMPILER_VERSION} (${CMAKE_CXX_COMPILER})")
            endif()
        endforeach()
        # Issue #303 S10: bind the remaining mandatory standalone names to
        # their CTest labels and timeouts. Timeouts are provisional ceilings:
        # 60 s for single-stage targets and static contracts, 120 s for
        # subprocess/integration contracts, 300 s for encoder/FFmpeg and
        # multi-pattern codec harnesses, and 900 s for the four Git-fixture
        # contract tests whose subprocesses measured 103-295 s on Windows.
        # Labels follow the existing families.
        set_tests_properties(dialect_capability_proof PROPERTIES LABELS "api;cpu" TIMEOUT 60)
        set_tests_properties(filmscan3_backend_selection PROPERTIES LABELS "cpu;encoder;filmscan3" TIMEOUT 120)
        set_tests_properties(profile_enter_contract PROPERTIES LABELS "cpu;encoder;profile" TIMEOUT 120)
        set_tests_properties(entropy_bitexact PROPERTIES LABELS "cpu;entropy" TIMEOUT 300)
        set_tests_properties(filmscan3_api PROPERTIES LABELS "cpu;filmscan3" TIMEOUT 300)
        set_tests_properties(filmscan3_geometry_budget PROPERTIES LABELS "cpu;filmscan3;geometry" TIMEOUT 120)
        set_tests_properties(filmscan3_geometry PROPERTIES LABELS "cpu;filmscan3;geometry" TIMEOUT 300)
        set_tests_properties(filmscan3_planes_domain PROPERTIES LABELS "cpu;filmscan3;planes" TIMEOUT 300)
        set_tests_properties(cpu_isa_selection PROPERTIES LABELS "cpu;isa" TIMEOUT 60)
        set_tests_properties(rgb444_rg48_rejection PROPERTIES LABELS "cpu;negative-control;rg48;rgb444" TIMEOUT 60)
        set_tests_properties(rgb444_frame_rejection PROPERTIES LABELS "cpu;negative-control;rgb444" TIMEOUT 60)
        set_tests_properties(quality_state_unit PROPERTIES LABELS "cpu;quality" TIMEOUT 60)
        set_tests_properties(overbitrate_hysteresis_sdk_sequence PROPERTIES LABELS "cpu;quality" TIMEOUT 120)
        set_tests_properties(rgb444_rg48_import PROPERTIES LABELS "cpu;rg48;rgb444" TIMEOUT 60)
        set_tests_properties(rgb444_frame_storage PROPERTIES LABELS "cpu;rgb444" TIMEOUT 60)
        set_tests_properties(rgba4444_frame_rejection PROPERTIES LABELS "cpu;negative-control;rgba4444" TIMEOUT 60)
        set_tests_properties(rgba4444_frame_storage PROPERTIES LABELS "cpu;rgba4444" TIMEOUT 60)
        set_tests_properties(wavelet_simd_exact wavelet_simd_packets
            PROPERTIES LABELS "cpu;simd;wavelet" TIMEOUT 300)
        set_tests_properties(standalone_color standalone_entropy standalone_geometry standalone_quantization standalone_sample standalone_wavelet
            PROPERTIES LABELS "cpu;standalone" TIMEOUT 60)
        set_tests_properties(cuda_output_dir_platform_contract PROPERTIES LABELS "cuda;no-gpu;output-dir;platform-required" TIMEOUT 120)
        set_tests_properties(filmscan3_geometry_reference_p10 PROPERTIES LABELS "filmscan3;geometry;reference-oracle;validation" TIMEOUT 120)
        set_tests_properties(filmscan3_geometry_validation PROPERTIES LABELS "filmscan3;geometry;validation" TIMEOUT 120)
        set_tests_properties(filmscan3_autonomous_manifest filmscan3_sequence_manifest
            PROPERTIES LABELS "filmscan3;reference-oracle;validation" TIMEOUT 300)
        set_tests_properties(filmscan3_fixture_integrity PROPERTIES LABELS "filmscan3;validation" TIMEOUT 60)
        set_tests_properties(filmscan3_4k_gate_contract PROPERTIES LABELS "filmscan3;validation" TIMEOUT 120)
        set_tests_properties(standalone_oracle_fixtures PROPERTIES LABELS "fixtures;validation" TIMEOUT 120)
        set_tests_properties(gop2_original_stage_contract
            PROPERTIES LABELS "gop2;validation" TIMEOUT 60)
        # Git-fixture contracts spawn many git subprocesses (measured 103-295 s
        # on Windows); 60 s timed out, so bound them at 900 s.
        set_tests_properties(gop2_reference_inventory_integrity gop2_stage_seal_contract
            PROPERTIES LABELS "gop2;validation" TIMEOUT 900)
        set_tests_properties(p6_writer_trace_contract p6_writer_trace_optimized
            PROPERTIES LABELS "output-safety;validation" TIMEOUT 120)
        set_tests_properties(rgb444_p12_quality_pin PROPERTIES LABELS "p12;rgb444;validation" TIMEOUT 120)
        set_tests_properties(windows_reference_parser PROPERTIES LABELS "reference-oracle;validation" TIMEOUT 60)
        set_tests_properties(windows_reference_guardrails windows_reference_inputs windows_reference_sdk_coefficients
            PROPERTIES LABELS "reference-oracle;validation" TIMEOUT 120)
        set_tests_properties(windows_reference_report_provenance PROPERTIES LABELS "report-provenance;validation" TIMEOUT 60)
        set_tests_properties(rgb444_rg48_replay_contract PROPERTIES LABELS "rg48;rgb444;validation" TIMEOUT 120)
        set_tests_properties(rgb444_packet_probe PROPERTIES LABELS "rgb444;validation" TIMEOUT 60)
        # The mutation runner was measured at 316 s on Windows (nine MSVC
        # rebuilds); 900 s leaves less than 3x headroom on a slower runner.
        set_tests_properties(rgb444_p12_mutants PROPERTIES
            LABELS "cpu;mutation-control;rgb444;reference" TIMEOUT 1800 RUN_SERIAL TRUE)
        set_tests_properties(rgba4444_family_identity PROPERTIES LABELS "rgba4444;validation" TIMEOUT 60)
        set_tests_properties(rgba4444_reference_report PROPERTIES LABELS "rgba4444;validation" TIMEOUT 60)
        set_tests_properties(rgba4444_f1_alpha_binding PROPERTIES LABELS "rgba4444;validation" TIMEOUT 60)
        set_tests_properties(original_descale_review_contract
            PROPERTIES LABELS "scheduler;validation" TIMEOUT 900)
        set_tests_properties(optimized_standalone_acceptance PROPERTIES LABELS "standalone;validation" TIMEOUT 120)
        set_tests_properties(rgb444_rg48_allocation_failure PROPERTIES LABELS "cpu;negative-control;rgb444")
        set_tests_properties(rgb444_p12_quality_table PROPERTIES LABELS "cpu;p12;quality;rgb444")
        set_tests_properties(windows_reference_report_artifact PROPERTIES LABELS "report-provenance;validation")
        set_tests_properties(test_rca159_witness_contract test_rca160_ledger_audit test_reference_release_inventory
            PROPERTIES TIMEOUT 60)
        set_tests_properties(test_rca160_all_channel_contract
            PROPERTIES TIMEOUT 900)
        set_tests_properties(qualification_report_contract test_compare_sdk_oracle test_compare_sdk_oracle_optimized windows_reference_process_contract
            PROPERTIES TIMEOUT 120)
        set_tests_properties(wavelet_cpu_bounds PROPERTIES TIMEOUT 300)
    endif()
    return()
endif()

# #256/#249 merge: the fail-closed guard from #256 is kept, the CUDA enable block
# below it is deliberately NOT taken. This branch enables CUDA near the top of the
# file (before the standalone return() boundary), because the SDK-free standalone
# build needs CUDA language support -- #249 is exactly that configuration. Taking
# main's block verbatim would call enable_language(CUDA) twice.
#
# Placing the guard after the standalone return() preserves main's semantics:
# standalone + CUDA is allowed, non-standalone CUDA without the original SDK is not.
if(HYPERCINE_ENABLE_CUDA AND NOT HYPERCINE_BUILD_UPSTREAM)
    message(FATAL_ERROR
        "CUDA requires HYPERCINE_BUILD_UPSTREAM=ON outside SDK-free standalone mode; hypercine_wavelet still depends on frozen SDK encoder symbols")
endif()

# Configure build settings for MSVC
if(MSVC)
    add_compile_definitions(
        _CRT_SECURE_NO_WARNINGS
        _CRT_NONSTDC_NO_DEPRECATE
    )
endif()

# Build pristine upstream reference SDK
if(HYPERCINE_BUILD_UPSTREAM)
    # Upstream options
    set(BUILD_LIBS ON CACHE BOOL "Build codec libraries" FORCE)
    set(BUILD_TOOLS ON CACHE BOOL "Build test tools" FORCE)
    set(BUILD_STATIC ON CACHE BOOL "Build static component" FORCE)
    set(BUILD_SEPARATED OFF CACHE BOOL "Build separate de/encoder libraries" FORCE)

    # Upstream quirk workaround (documented in docs/UPSTREAM.md):
    # Upstream line 35 does string(STRIP ${ADDITIONAL_LIBS} ADDITIONAL_LIBS) without quotes,
    # and find_package(OpenMP) in upstream fails when CUDA is an enabled language unless OpenMP_CUDA is satisfied.
    set(ADDITIONAL_LIBS " ")
    set(OpenMP_CUDA_FOUND TRUE CACHE BOOL "CUDA OpenMP placeholder" FORCE)
    set(OpenMP_CUDA_FLAGS "" CACHE STRING "CUDA OpenMP flags placeholder" FORCE)

    add_subdirectory(upstream)

    # Second compile of the pristine sources. upstream/ is not modified.
    # _THREADED_ENCODER is a compile-time switch in upstream/Codec/config.h.
    file(GLOB HYPERCINE_THREADED_CODEC CONFIGURE_DEPENDS
        "${CMAKE_CURRENT_SOURCE_DIR}/upstream/Codec/*.c"
        "${CMAKE_CURRENT_SOURCE_DIR}/upstream/Codec/*.cpp"
        "${CMAKE_CURRENT_SOURCE_DIR}/upstream/WarpLib/*.c"
        "${CMAKE_CURRENT_SOURCE_DIR}/upstream/EncoderSDK/*.cpp"
        "${CMAKE_CURRENT_SOURCE_DIR}/upstream/DecoderSDK/*.cpp"
        "${CMAKE_CURRENT_SOURCE_DIR}/upstream/ConvertLib/*.cpp")
    # The threaded sources do not compile (see docs/UPSTREAM.md). The target is
    # kept so the failure can be reproduced, and it is excluded from the default build.
    add_library(CFHDCodecThreaded STATIC EXCLUDE_FROM_ALL ${HYPERCINE_THREADED_CODEC})
    target_compile_definitions(CFHDCodecThreaded PRIVATE
        _THREADED_ENCODER=1
        _ALLOCATOR=1
        WARPSTUFF=1)
    target_include_directories(CFHDCodecThreaded PRIVATE
        "${CMAKE_CURRENT_SOURCE_DIR}/upstream/Common"
        "${CMAKE_CURRENT_SOURCE_DIR}/upstream/Tables"
        "${CMAKE_CURRENT_SOURCE_DIR}/upstream/Codec"
        "${CMAKE_CURRENT_SOURCE_DIR}/upstream/ConvertLib"
        "${CMAKE_CURRENT_SOURCE_DIR}/upstream/WarpLib"
        "${CMAKE_CURRENT_SOURCE_DIR}/upstream/Example"
        "${CMAKE_CURRENT_SOURCE_DIR}/upstream/EncoderSDK"
        "${CMAKE_CURRENT_SOURCE_DIR}/upstream/DecoderSDK")
    if(MSVC)
        target_compile_options(CFHDCodecThreaded PRIVATE
            /wd4244 /wd4267 /wd4101 /wd4018
            "/FI${CMAKE_CURRENT_SOURCE_DIR}/cmake/threaded_encoder_prefix.h")
    endif()
endif()

# Include directories
include_directories(
    ${CMAKE_CURRENT_SOURCE_DIR}/include
    ${CMAKE_CURRENT_SOURCE_DIR}/upstream/Common
    ${CMAKE_CURRENT_SOURCE_DIR}/upstream/Codec
    ${CMAKE_CURRENT_SOURCE_DIR}/upstream/EncoderSDK
    ${CMAKE_CURRENT_SOURCE_DIR}/upstream/DecoderSDK
    ${CMAKE_CURRENT_SOURCE_DIR}/upstream/ConvertLib
    ${CMAKE_CURRENT_SOURCE_DIR}/upstream/WarpLib
)

# The root SDK include_directories() also mutates targets declared earlier in
# this CMakeLists.txt. hypercine_cpu_isa is SDK-free and needs only src/, but
# upstream/Codec/cpuid.h otherwise shadows GCC/Clang's <cpuid.h> and breaks
# __get_cpuid_max/__cpuid_count in the Linux regular SDK-enabled build.
# Restore the isolated header search path for these two pre-existing targets;
# keep the upstream includes intact for actual CineForm SDK consumers.
set_property(TARGET hypercine_cpu_isa PROPERTY INCLUDE_DIRECTORIES
    "${CMAKE_CURRENT_SOURCE_DIR}/src")
if(TARGET test_cpu_isa)
    set_property(TARGET test_cpu_isa PROPERTY INCLUDE_DIRECTORIES
        "${CMAKE_CURRENT_SOURCE_DIR}/src")
endif()

# Placeholder target for HyperCine library integration
add_library(hypercine_core INTERFACE)
target_include_directories(hypercine_core INTERFACE
    ${CMAKE_CURRENT_SOURCE_DIR}/include
    ${CMAKE_CURRENT_SOURCE_DIR}/upstream/Common
)
if(TARGET CFHDCodecStatic)
    target_link_libraries(hypercine_core INTERFACE CFHDCodecStatic)

    # upstream/EncoderSDK calls uuid_generate() (MetadataWriter.cpp,
    # SampleEncoder.cpp), but the frozen upstream build only appends -luuid to
    # its own tools. Every target that links the CFHDCodecStatic archive
    # directly therefore leaves the symbol unresolved on Linux. Resolve it on
    # the archive's INTERFACE so all downstream consumers link it without manual
    # -luuid flags. A missing library is a clear configure error. upstream/ is
    # not modified; MSVC and Apple (libSystem) need no extra library here.
    if(UNIX AND NOT APPLE)
        find_library(HYPERCINE_UUID_LIBRARY uuid)
        if(NOT HYPERCINE_UUID_LIBRARY)
            message(FATAL_ERROR
                "libuuid not found; upstream/EncoderSDK needs uuid_generate on Linux. "
                "Install the libuuid development package (Debian/Ubuntu: uuid-dev).")
        endif()
        target_link_libraries(CFHDCodecStatic INTERFACE ${HYPERCINE_UUID_LIBRARY})
    endif()
endif()

# RCA #159: test-only probe that reports the decoder's real thread count next to
# the CPUs the process may run on, and fingerprints each decoded frame.
# Diagnostic tool only; it does not change decoding behaviour.
#
# Linux-only by construction: the measurement reads sched_getaffinity() and
# /proc/self/status, so there is no honest Windows or macOS equivalent to report.
# Building it elsewhere would only produce a tool that prints -1, so the target is
# restricted instead of silently emitting meaningless numbers.
if(TARGET CFHDCodecStatic AND UNIX AND NOT APPLE)
    add_executable(hypercine_decoder_thread_probe tools/hypercine_decoder_thread_probe.cpp)
    target_link_libraries(hypercine_decoder_thread_probe PRIVATE CFHDCodecStatic)
endif()

# Core HyperCine library source
add_subdirectory(src)

# Bounded diagnostic probe for constrained CUDA devices (issue #116).
if(HYPERCINE_ENABLE_CUDA)
    add_executable(hypercine_m4_resolution_probe tools/m4_sm52_resolution_probe.cpp)
    target_include_directories(hypercine_m4_resolution_probe PRIVATE
        ${CMAKE_CUDA_TOOLKIT_INCLUDE_DIRECTORIES})
    target_link_libraries(hypercine_m4_resolution_probe PRIVATE hypercine_wavelet)
    if(TARGET CFHDCodecStatic)
        target_link_libraries(hypercine_m4_resolution_probe PRIVATE CFHDCodecStatic)
    endif()
endif()

# Tests
if(HYPERCINE_BUILD_TESTS)
    enable_testing()
    add_subdirectory(tests)
    # Issue #159 S4: bounded worker-cap / affinity arms (1, 2, 4, 8 LP) with a
    # per-child timeout and clean-exit flags. The contract test carries the
    # synthetic and negative controls; the positive arm runs the real probe on a
    # synthetic gradient packet and is labelled as a synthetic control, never an
    # oracle. Registered here because the probe target is defined above.
    if(TARGET hypercine_decoder_thread_probe)
        find_package(Python3 QUIET COMPONENTS Interpreter)
        if(Python3_Interpreter_FOUND)
            add_test(NAME rca159_worker_cap_affinity_contract
                COMMAND "${Python3_EXECUTABLE}" -B
                    "${CMAKE_CURRENT_SOURCE_DIR}/tests/rca159_worker_cap/test_worker_cap_affinity.py")
            set_tests_properties(rca159_worker_cap_affinity_contract PROPERTIES
                LABELS "validation;rca159;worker-cap" TIMEOUT 120)
            add_test(NAME rca159_worker_cap_affinity_positive
                COMMAND "${Python3_EXECUTABLE}" -B
                    "${CMAKE_CURRENT_SOURCE_DIR}/tests/rca159_worker_cap/worker_cap_affinity.py"
                    --probe $<TARGET_FILE:hypercine_decoder_thread_probe>
                    --out "${CMAKE_BINARY_DIR}/rca159-s4-arms"
                    --skip-if-unavailable)
            set_tests_properties(rca159_worker_cap_affinity_positive PROPERTIES
                LABELS "validation;rca159;worker-cap;synthetic-control"
                TIMEOUT 600 SKIP_RETURN_CODE 77)
        endif()
    endif()
endif()

# Benchmarks
if(HYPERCINE_BUILD_BENCHMARKS)
    add_subdirectory(benchmarks)
endif()
