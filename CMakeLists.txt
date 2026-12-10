cmake_minimum_required(VERSION 3.21)
project(wubaiji_ultra_native VERSION 3.0.0 LANGUAGES C CXX)

include(CTest)

set(WUBAIJI_ENGINE3D_DIR "native/wubaiji_engine3d" CACHE PATH
    "Relative path to the native DirectX 12 engine CMake project")
set(WUBAIJI_ENGINE3D_RUNTIME_OUTPUT_DIR "${CMAKE_BINARY_DIR}/bin" CACHE PATH
    "Folder for the built wubaiji_engine3d DLL")

add_subdirectory("${WUBAIJI_ENGINE3D_DIR}")
