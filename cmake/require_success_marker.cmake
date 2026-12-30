# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
#
# Run one gate binary and accept it only when it exits 0 AND prints its declared
# success marker. CMake's PASS_REGULAR_EXPRESSION on its own ignores the exit
# code once the marker matches, so the marker is printed here only after both
# conditions hold. On failure the marker is redacted from the captured output so
# the caller's PASS_REGULAR_EXPRESSION cannot turn a failed child green.
if(NOT DEFINED TEST_EXECUTABLE OR TEST_EXECUTABLE STREQUAL "")
    message(FATAL_ERROR "TEST_EXECUTABLE is required")
endif()
if(NOT DEFINED TEST_MARKER OR TEST_MARKER STREQUAL "")
    message(FATAL_ERROR "TEST_MARKER is required")
endif()
if(NOT DEFINED TEST_NAME OR TEST_NAME STREQUAL "")
    set(TEST_NAME "${TEST_EXECUTABLE}")
endif()

set(test_command "${TEST_EXECUTABLE}")
if(DEFINED TEST_ARGUMENTS AND NOT "${TEST_ARGUMENTS}" STREQUAL "")
    list(APPEND test_command ${TEST_ARGUMENTS})
endif()

execute_process(
    COMMAND ${test_command}
    RESULT_VARIABLE test_status
    OUTPUT_VARIABLE test_stdout
    ERROR_VARIABLE test_stderr)

string(REPLACE "${TEST_MARKER}" "<success-marker-redacted>" safe_stdout "${test_stdout}")
string(REPLACE "${TEST_MARKER}" "<success-marker-redacted>" safe_stderr "${test_stderr}")

if(NOT test_status EQUAL 0)
    message(STATUS "captured stdout of ${TEST_NAME}:\n${safe_stdout}")
    message(STATUS "captured stderr of ${TEST_NAME}:\n${safe_stderr}")
    message(FATAL_ERROR
        "${TEST_NAME} exited with '${test_status}'; both exit code 0 and the success marker are required")
endif()

string(FIND "${test_stdout}" "${TEST_MARKER}" marker_position)
if(marker_position EQUAL -1)
    message(STATUS "captured stdout of ${TEST_NAME}:\n${safe_stdout}")
    message(STATUS "captured stderr of ${TEST_NAME}:\n${safe_stderr}")
    message(FATAL_ERROR
        "${TEST_NAME} exited 0 without the required success marker")
endif()

message("${test_stdout}")
if(NOT "${test_stderr}" STREQUAL "")
    message("${test_stderr}")
endif()
