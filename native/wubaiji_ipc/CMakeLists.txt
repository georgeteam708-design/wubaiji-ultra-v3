cmake_minimum_required(VERSION 3.21)
project(wubaiji_ipc VERSION 3.0.0 LANGUAGES C CXX)

include(CTest)
include(FetchContent)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT WIN32)
    message(FATAL_ERROR "wubaiji_ipc requires Windows (Win32 named pipes via NNG)")
endif()

# Optional offline/local source overrides; otherwise FetchContent pins exact audited MIT/Apache-2.0 commits.
set(WUBAIJI_FLATBUFFERS_SOURCE "" CACHE PATH "Optional local Google FlatBuffers source directory")
set(WUBAIJI_NNG_SOURCE "" CACHE PATH "Optional local nanomsg NNG source directory")
set(WUBAIJI_SPSCQUEUE_SOURCE "" CACHE PATH "Optional local rigtorp SPSCQueue source directory")

set(FLATBUFFERS_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(FLATBUFFERS_BUILD_FLATLIB OFF CACHE BOOL "" FORCE)
set(FLATBUFFERS_INSTALL OFF CACHE BOOL "" FORCE)
set(FLATBUFFERS_BUILD_FLATC ON CACHE BOOL "" FORCE)

if(NOT TARGET flatc)
    if(WUBAIJI_FLATBUFFERS_SOURCE AND EXISTS "${WUBAIJI_FLATBUFFERS_SOURCE}/CMakeLists.txt")
        add_subdirectory("${WUBAIJI_FLATBUFFERS_SOURCE}" "${CMAKE_CURRENT_BINARY_DIR}/flatbuffers" EXCLUDE_FROM_ALL)
    else()
        FetchContent_Declare(
            flatbuffers
            GIT_REPOSITORY https://github.com/google/flatbuffers.git
            GIT_TAG 03fffb25e2d777462b719cb4964249c30b19d58f
            GIT_SHALLOW FALSE
        )
        FetchContent_MakeAvailable(flatbuffers)
    endif()
endif()

set(BUILD_SHARED_LIBS OFF)
set(NNG_TESTS OFF CACHE BOOL "" FORCE)
set(NNG_TOOLS OFF CACHE BOOL "" FORCE)
set(NNG_ENABLE_HTTP OFF CACHE BOOL "" FORCE)
set(NNG_ENABLE_TLS OFF CACHE BOOL "" FORCE)
set(NNG_TRANSPORT_INPROC OFF CACHE BOOL "" FORCE)
set(NNG_TRANSPORT_TCP OFF CACHE BOOL "" FORCE)
set(NNG_TRANSPORT_UDP OFF CACHE BOOL "" FORCE)
set(NNG_TRANSPORT_WS OFF CACHE BOOL "" FORCE)
set(NNG_TRANSPORT_FDC OFF CACHE BOOL "" FORCE)

if(NOT TARGET nng)
    if(WUBAIJI_NNG_SOURCE AND EXISTS "${WUBAIJI_NNG_SOURCE}/CMakeLists.txt")
        add_subdirectory("${WUBAIJI_NNG_SOURCE}" "${CMAKE_CURRENT_BINARY_DIR}/nng" EXCLUDE_FROM_ALL)
    else()
        FetchContent_Declare(
            nng
            GIT_REPOSITORY https://github.com/nanomsg/nng.git
            GIT_TAG 0912dcbd63f2f44324fa974e9fc9695c7621abb9
            GIT_SHALLOW FALSE
        )
        FetchContent_MakeAvailable(nng)
    endif()
endif()

if(WUBAIJI_SPSCQUEUE_SOURCE AND EXISTS "${WUBAIJI_SPSCQUEUE_SOURCE}/include/rigtorp/SPSCQueue.h")
    set(WUBAIJI_SPSCQUEUE_INCLUDE_DIR "${WUBAIJI_SPSCQUEUE_SOURCE}/include")
else()
    FetchContent_Declare(
        spscqueue
        GIT_REPOSITORY https://github.com/rigtorp/SPSCQueue.git
        GIT_TAG cd49c7cb430fbb298d981c1793c0d46348c4c9d5
        GIT_SHALLOW FALSE
    )
    set(BUILD_TESTING_SAVED ${BUILD_TESTING})
    set(BUILD_TESTING OFF CACHE BOOL "" FORCE)
    FetchContent_MakeAvailable(spscqueue)
    set(BUILD_TESTING ${BUILD_TESTING_SAVED} CACHE BOOL "" FORCE)
    set(WUBAIJI_SPSCQUEUE_INCLUDE_DIR "${spscqueue_SOURCE_DIR}/include")
endif()

get_filename_component(WUBAIJI_SCHEMA_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../schemas" ABSOLUTE)
set(WUBAIJI_ENGINE3D_SCHEMA "${WUBAIJI_SCHEMA_DIR}/engine3d.fbs")
if(NOT EXISTS "${WUBAIJI_ENGINE3D_SCHEMA}")
    message(FATAL_ERROR "Missing unified FlatBuffers schema: ${WUBAIJI_ENGINE3D_SCHEMA}")
endif()

set(WUBAIJI_IPC_GEN_DIR "${CMAKE_CURRENT_BINARY_DIR}/generated")
set(WUBAIJI_IPC_GEN_HEADER "${WUBAIJI_IPC_GEN_DIR}/engine3d_generated.h")
add_custom_command(
    OUTPUT "${WUBAIJI_IPC_GEN_HEADER}"
    COMMAND "${CMAKE_COMMAND}" -E make_directory "${WUBAIJI_IPC_GEN_DIR}"
    COMMAND $<TARGET_FILE:flatc> --cpp --scoped-enums
        -I "${WUBAIJI_SCHEMA_DIR}" -o "${WUBAIJI_IPC_GEN_DIR}" "${WUBAIJI_ENGINE3D_SCHEMA}"
    DEPENDS flatc "${WUBAIJI_ENGINE3D_SCHEMA}"
    COMMENT "Generating C++ FlatBuffers header from native/schemas/engine3d.fbs"
    VERBATIM
)

add_library(wubaiji_ipc STATIC
    final_frame.cpp
    final_inbox.cpp
    control_message.cpp
    control_authority.cpp
    windows_pipe.cpp
    "${WUBAIJI_IPC_GEN_HEADER}"
)
target_compile_features(wubaiji_ipc PUBLIC cxx_std_20)
target_compile_definitions(wubaiji_ipc PRIVATE NOMINMAX WIN32_LEAN_AND_MEAN)
target_include_directories(wubaiji_ipc PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}"
    "${WUBAIJI_IPC_GEN_DIR}"
    "${WUBAIJI_SPSCQUEUE_INCLUDE_DIR}"
)
target_link_libraries(wubaiji_ipc PUBLIC FlatBuffers::FlatBuffers nng PRIVATE advapi32)
if(MSVC)
    target_compile_options(wubaiji_ipc PRIVATE /W4 /utf-8 /EHsc)
endif()

option(WUBAIJI_IPC_BUILD_PYTHON "Build _wubaiji_ipc Python nanobind module" OFF)
if(WUBAIJI_IPC_BUILD_PYTHON)
    find_package(Python 3.11 REQUIRED COMPONENTS Interpreter Development.Module)
    execute_process(
        COMMAND "${Python_EXECUTABLE}" -m nanobind --cmake_dir
        COMMAND_ERROR_IS_FATAL ANY
        OUTPUT_VARIABLE nanobind_DIR
        OUTPUT_STRIP_TRAILING_WHITESPACE
    )
    find_package(nanobind CONFIG REQUIRED)
    nanobind_add_module(_wubaiji_ipc py_ipc_bridge.cpp)
    target_compile_features(_wubaiji_ipc PRIVATE cxx_std_20)
    target_compile_definitions(_wubaiji_ipc PRIVATE NOMINMAX WIN32_LEAN_AND_MEAN)
    target_link_libraries(_wubaiji_ipc PRIVATE wubaiji_ipc)
    install(TARGETS _wubaiji_ipc LIBRARY DESTINATION wubaiji RUNTIME DESTINATION wubaiji)
endif()

if(BUILD_TESTING AND PROJECT_IS_TOP_LEVEL)
    add_executable(wubaiji_ipc_final_frame_test tests/final_frame_test.cpp)
    target_link_libraries(wubaiji_ipc_final_frame_test PRIVATE wubaiji_ipc)
    if(MSVC)
        target_compile_options(wubaiji_ipc_final_frame_test PRIVATE /W4 /utf-8 /EHsc)
    endif()
    add_test(NAME wubaiji_ipc_final_frame COMMAND wubaiji_ipc_final_frame_test)

    add_executable(wubaiji_ipc_control_authority_test tests/control_authority_test.cpp)
    target_link_libraries(wubaiji_ipc_control_authority_test PRIVATE wubaiji_ipc)
    if(MSVC)
        target_compile_options(wubaiji_ipc_control_authority_test PRIVATE /W4 /utf-8 /EHsc)
    endif()
    add_test(NAME wubaiji_ipc_control_authority COMMAND wubaiji_ipc_control_authority_test)

    add_executable(wubaiji_ipc_pipe_roundtrip_test tests/pipe_roundtrip_test.cpp)
    target_link_libraries(wubaiji_ipc_pipe_roundtrip_test PRIVATE wubaiji_ipc)
    if(MSVC)
        target_compile_options(wubaiji_ipc_pipe_roundtrip_test PRIVATE /W4 /utf-8 /EHsc)
    endif()
    add_test(NAME wubaiji_ipc_pipe_roundtrip COMMAND wubaiji_ipc_pipe_roundtrip_test)

    add_executable(final_pipe_probe tests/final_pipe_probe.cpp)
    target_link_libraries(final_pipe_probe PRIVATE wubaiji_ipc)
    add_executable(control_pipe_probe tests/control_pipe_probe.cpp)
    target_link_libraries(control_pipe_probe PRIVATE wubaiji_ipc)
endif()
