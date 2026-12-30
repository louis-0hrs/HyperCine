# Fail if the default (HYPERCINE_CUDA_TEST_FAULT_INJECTION=OFF) production
# archive contains the test-only fault-injection seam or its thread-local state.
if(NOT NM OR NOT ARCHIVE)
    message(FATAL_ERROR "check_cuda_prod_symbols.cmake requires -DNM=... and -DARCHIVE=...")
endif()
execute_process(
    COMMAND "${NM}" -C "${ARCHIVE}"
    OUTPUT_VARIABLE symbols
    ERROR_VARIABLE nm_error
    RESULT_VARIABLE nm_result)
if(NOT nm_result EQUAL 0)
    message(FATAL_ERROR "nm failed on ${ARCHIVE}: ${nm_error}")
endif()
string(REGEX MATCH "HyperCine_CudaTest[^\n]*" seam_hits "${symbols}")
string(REGEX MATCH "cuda_test::[^\n]*" state_hits "${symbols}")
if(seam_hits OR state_hits)
    message(FATAL_ERROR
        "production CUDA archive contains test-only symbols:\n"
        "${seam_hits}\n${state_hits}")
endif()
message(STATUS "production CUDA archive has no fault-injection test symbols")
