# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.

# Issue #34 slice S7: the real per-device measurement artifact must be written
# to a regular file and pass the schema/selection verifier. Both steps must
# exit 0; a missing or implausibly small artifact is a failure.
#
# Invoked as:
#   cmake -DBENCH=<exe> -DWORK=<dir> -DPYTHON=<python> -DVERIFIER=<script>
#         -P verify_measurement_artifact_contract.cmake
if(NOT BENCH OR NOT WORK OR NOT PYTHON OR NOT VERIFIER)
    message(FATAL_ERROR "BENCH, WORK, PYTHON and VERIFIER are required")
endif()

file(REMOVE_RECURSE "${WORK}")
file(MAKE_DIRECTORY "${WORK}")

set(artifact "${WORK}/nested/media_measurement.json")
execute_process(
    COMMAND "${BENCH}" "${artifact}"
    RESULT_VARIABLE run_rc
    OUTPUT_VARIABLE run_out
    ERROR_VARIABLE run_err
    TIMEOUT 300)
if(NOT run_rc EQUAL 0)
    message(FATAL_ERROR "measurement run exited ${run_rc}\n${run_out}\n${run_err}")
endif()
if(NOT EXISTS "${artifact}")
    message(FATAL_ERROR "measurement run exited 0 but wrote no artifact at ${artifact}")
endif()
file(SIZE "${artifact}" artifact_size)
if(artifact_size LESS 512)
    message(FATAL_ERROR "artifact is only ${artifact_size} bytes; not a real measurement record")
endif()

execute_process(
    COMMAND "${PYTHON}" -B "${VERIFIER}" --verify "${artifact}"
    RESULT_VARIABLE verify_rc
    OUTPUT_VARIABLE verify_out
    ERROR_VARIABLE verify_err
    TIMEOUT 120)
if(NOT verify_rc EQUAL 0)
    message(FATAL_ERROR
        "artifact schema/selection verifier exited ${verify_rc}\n${verify_out}\n${verify_err}")
endif()
if(NOT verify_out MATCHES "MEDIA-MEASUREMENT-ARTIFACT PASS")
    message(FATAL_ERROR "verifier did not report its PASS marker\n${verify_out}\n${verify_err}")
endif()
message(STATUS "media measurement real artifact contract PASS: ${artifact_size} bytes")
