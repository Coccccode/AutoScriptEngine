cmake_minimum_required(VERSION 3.16)
project(AutoScriptEngine VERSION 2.2.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

option(ASE_BUILD_CLI "Build the standalone CLI runner" ON)
option(ASE_BUILD_PYTHON "Build pybind11 Python extension when pybind11 is available" ON)
option(ASE_BUILD_TESTS "Build C++ unit tests" ON)
option(ASE_ENABLE_X11 "Enable X11 window capture/input backend on Linux" ON)

# OpenCV (set OpenCV_DIR on Windows if not on PATH)
find_package(OpenCV REQUIRED COMPONENTS core imgproc imgcodecs)
find_package(Threads REQUIRED)

# Optional X11 + XTest on Linux/Ubuntu
set(ASE_X11_ENABLED OFF)
if(UNIX AND NOT APPLE AND ASE_ENABLE_X11)
    find_package(X11)
    if(X11_FOUND AND X11_XTest_FOUND)
        set(ASE_X11_ENABLED ON)
        message(STATUS "AutoScriptEngine: X11 + XTest backend enabled")
    else()
        message(STATUS "AutoScriptEngine: X11/XTest dev libraries not found; Linux builds with ADB backend only")
    endif()
endif()

set(ASE_CORE_SOURCES
    src/core/Types.cpp
    src/core/Logger.cpp
    src/core/EventBus.cpp
    src/core/Random.cpp
    src/core/Humanization.cpp
    src/core/TrajectoryModel.cpp
    src/core/Mousecrack.cpp
    src/core/OnnxRuntime.cpp
    src/core/TaskControl.cpp
    src/core/FrameCache.cpp
    src/core/ExecutionContext.cpp
    src/controller/AdbController.cpp
    src/controller/CachedController.cpp
    src/controller/CaptureService.cpp
    src/controller/ControllerFactory.cpp
    src/vision/Vision.cpp
    src/ocr/NativeOcr.cpp
    src/ocr/PaddleOcrClient.cpp
    src/engine/ActionRegistry.cpp
    src/engine/BuiltinActions.cpp
    src/engine/Recovery.cpp
    src/engine/PageNavigator.cpp
    src/engine/ScreenDecision.cpp
    src/engine/TaskEngine.cpp
)

if(WIN32)
    list(APPEND ASE_CORE_SOURCES
        src/controller/win/WindowsGraphicsCapture.cpp
        src/controller/win/Win32WindowController.cpp
    )
elseif(UNIX AND NOT APPLE)
    list(APPEND ASE_CORE_SOURCES
        src/controller/linux/WaylandController.cpp
    )
    if(ASE_X11_ENABLED)
        list(APPEND ASE_CORE_SOURCES
            src/controller/linux/X11WindowController.cpp
        )
    endif()
endif()

add_library(ase_core STATIC ${ASE_CORE_SOURCES})

target_include_directories(ase_core
    PUBLIC
        $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
        $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/third_party>
        ${OpenCV_INCLUDE_DIRS}
)

target_link_libraries(ase_core
    PUBLIC
        ${OpenCV_LIBS}
        Threads::Threads
        ${CMAKE_DL_LIBS}
)

if(WIN32)
    target_compile_definitions(ase_core PUBLIC NOMINMAX WIN32_LEAN_AND_MEAN)
    target_link_libraries(ase_core PUBLIC user32 gdi32 d3d11 dxgi windowsapp ws2_32)
    if(MSVC)
        target_compile_options(ase_core PUBLIC /utf-8 /EHsc /W4)
    endif()
elseif(ASE_X11_ENABLED)
    target_compile_definitions(ase_core PUBLIC ASE_HAS_X11=1)
    target_include_directories(ase_core PRIVATE ${X11_INCLUDE_DIR})
    target_link_libraries(ase_core PUBLIC ${X11_LIBRARIES} ${X11_XTest_LIB})
    if(X11_Xcomposite_FOUND)
        target_compile_definitions(ase_core PUBLIC ASE_HAS_XCOMPOSITE=1)
        target_link_libraries(ase_core PUBLIC ${X11_Xcomposite_LIB})
        message(STATUS "AutoScriptEngine: XComposite unoccluded background capture enabled")
    endif()
endif()

if(NOT MSVC)
    target_compile_options(ase_core PRIVATE -Wall -Wextra -Wpedantic)
endif()

# Standalone CLI
if(ASE_BUILD_CLI)
    add_executable(ase_cli src/cli/main.cpp)
    target_link_libraries(ase_cli PRIVATE ase_core)
endif()

# Optional pybind11 extension module
if(ASE_BUILD_PYTHON)
    find_package(Python3 COMPONENTS Interpreter Development.Module QUIET)
    if(Python3_FOUND)
        execute_process(
            COMMAND "${Python3_EXECUTABLE}" -c "import pybind11; print(pybind11.get_cmake_dir())"
            OUTPUT_VARIABLE PYBIND11_CMAKE_DIR
            OUTPUT_STRIP_TRAILING_WHITESPACE
            ERROR_QUIET
        )
        if(PYBIND11_CMAKE_DIR)
            list(APPEND CMAKE_PREFIX_PATH "${PYBIND11_CMAKE_DIR}")
        endif()
        find_package(pybind11 CONFIG QUIET)
    endif()

    if(Python3_FOUND AND pybind11_FOUND)
        pybind11_add_module(autoscript_engine src/python/PyBridge.cpp src/python/Replay.cpp)
        target_link_libraries(autoscript_engine PRIVATE ase_core)
        set_target_properties(autoscript_engine PROPERTIES
            LIBRARY_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
            RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
        )
        message(STATUS "AutoScriptEngine: Building Python module 'autoscript_engine'")
    else()
        message(STATUS "AutoScriptEngine: Python3 development headers or pybind11 not found; skipping Python extension")
    endif()
endif()

# Unit tests
if(ASE_BUILD_TESTS)
    enable_testing()
    add_executable(ase_tests tests/test_engine.cpp)
    target_link_libraries(ase_tests PRIVATE ase_core)
    if(MSVC)
        target_compile_options(ase_tests PRIVATE /UNDEBUG)
    else()
        target_compile_options(ase_tests PRIVATE -UNDEBUG)
    endif()
    if(ASE_X11_ENABLED)
        find_program(XVFB_RUN xvfb-run)
        if(XVFB_RUN)
            add_executable(ase_x11_tests tests/test_x11.cpp)
            target_link_libraries(ase_x11_tests PRIVATE ase_core)
            target_include_directories(ase_x11_tests PRIVATE ${X11_INCLUDE_DIR})
            target_compile_options(ase_x11_tests PRIVATE -UNDEBUG)
            add_dependencies(ase_tests ase_x11_tests)
            add_test(NAME ase_x11_input COMMAND "${XVFB_RUN}" -a $<TARGET_FILE:ase_x11_tests>)
            set_tests_properties(ase_x11_input PROPERTIES TIMEOUT 20)
        endif()
    endif()
    add_test(NAME ase_unit_tests COMMAND ase_tests)
    set_tests_properties(ase_unit_tests PROPERTIES WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}")
endif()

# Single writer for shared native OCR assets, including multi-config builds.
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/vendor/ocr/ch_PP-OCRv4_rec_infer.onnx")
    set(ocr_target_dir "${CMAKE_CURRENT_BINARY_DIR}")
    if(CMAKE_CONFIGURATION_TYPES)
        string(APPEND ocr_target_dir "/$<CONFIG>")
    endif()
    file(GLOB ocr_files CONFIGURE_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/vendor/ocr/*")
    set(cursor_dir "${CMAKE_CURRENT_SOURCE_DIR}/third_party/cursor")
    file(SHA256 "${cursor_dir}/model.onnx" cursor_hash)
    if(NOT cursor_hash STREQUAL "72a01a9d72aef7ac202d5317bef5f45188332684200ff3af8e7ee5bd1e6ede1e")
        message(FATAL_ERROR "Unexpected cursor trajectory model")
    endif()
    file(SHA256 "${cursor_dir}/mousecrack/step.onnx" mousecrack_hash)
    if(NOT mousecrack_hash STREQUAL "8765ccb817babd8abeaea809632f42a49a5a948ada7ecb04568df3004ed48e32")
        message(FATAL_ERROR "Unexpected Mousecrack Standard model")
    endif()
    add_custom_target(ase_ocr_assets
        COMMAND ${CMAKE_COMMAND} -E copy_directory "${cursor_dir}" "${ocr_target_dir}/third_party/cursor"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${ocr_target_dir}/vendor/ocr"
        COMMAND ${CMAKE_COMMAND} -E copy_if_different ${ocr_files} "${ocr_target_dir}/vendor/ocr"
        VERBATIM)
    foreach(binary ase_cli ase_tests ase_x11_tests)
        if(TARGET ${binary})
            add_dependencies(${binary} ase_ocr_assets)
        endif()
    endforeach()
    if(TARGET autoscript_engine AND CMAKE_CONFIGURATION_TYPES)
        add_custom_command(TARGET autoscript_engine POST_BUILD
            COMMAND ${CMAKE_COMMAND} -E copy_directory "${cursor_dir}" "$<TARGET_FILE_DIR:autoscript_engine>/third_party/cursor"
            COMMAND ${CMAKE_COMMAND} -E make_directory "$<TARGET_FILE_DIR:autoscript_engine>/vendor/ocr"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different ${ocr_files}
                "$<TARGET_FILE_DIR:autoscript_engine>/vendor/ocr" VERBATIM)
    endif()
    if(TARGET ase_cli AND ASE_BUILD_TESTS)
        add_test(NAME ase_native_ocr COMMAND ase_cli --ocr-check)
        add_test(NAME ase_native_trajectory COMMAND ase_cli --trajectory-check)
    endif()
endif()
