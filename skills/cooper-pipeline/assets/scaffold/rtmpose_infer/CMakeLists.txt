cmake_minimum_required(VERSION 3.10)
project(rtmpose_infer CXX C)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_C_STANDARD 99)

if(NOT DEFINED ENV{AMBARELLA_ARCH})
  message(FATAL_ERROR "AMBARELLA_ARCH must be set")
endif()

find_package(PkgConfig REQUIRED)
find_package(Threads REQUIRED)
pkg_search_module(EAZYAI REQUIRED libamba-eazyai-$ENV{AMBARELLA_ARCH})
pkg_search_module(EAZYAI_UTILS REQUIRED libamba-eazyai-utils-$ENV{AMBARELLA_ARCH})
pkg_check_modules(OpenCV REQUIRED opencv4)

include_directories(
  ${CMAKE_CURRENT_SOURCE_DIR}/include
  ${CMAKE_CURRENT_SOURCE_DIR}/third_party/cpp-httplib
  ${EAZYAI_INCLUDE_DIRS}
  ${EAZYAI_UTILS_INCLUDE_DIRS}
  ${OpenCV_INCLUDE_DIRS}
)

add_executable(rtmpose_infer
  src/main.cpp
  src/rtmpose.c
  src/jpeg_to_tensor.cpp
)

target_link_libraries(rtmpose_infer
  ${EAZYAI_LIBRARIES}
  ${EAZYAI_UTILS_LIBRARIES}
  ${OpenCV_LIBRARIES}
  Threads::Threads
)

install(TARGETS rtmpose_infer RUNTIME DESTINATION bin)
