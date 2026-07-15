cmake_minimum_required(VERSION 3.10)
project(rtmdet_infer CXX C)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_C_STANDARD 99)

if(NOT DEFINED ENV{AMBARELLA_ARCH})
  message(FATAL_ERROR "AMBARELLA_ARCH must be set")
endif()

find_package(PkgConfig REQUIRED)
find_package(Threads REQUIRED)
pkg_search_module(EAZYAI REQUIRED libamba-eazyai-$ENV{AMBARELLA_ARCH})
pkg_search_module(EAZYAI_UTILS REQUIRED libamba-eazyai-utils-$ENV{AMBARELLA_ARCH})
pkg_search_module(EAZYAI_POST REQUIRED libamba-eazyai-postprocess-$ENV{AMBARELLA_ARCH})
pkg_check_modules(LUA REQUIRED lua)

include_directories(
  ${CMAKE_CURRENT_SOURCE_DIR}/include
  ${CMAKE_CURRENT_SOURCE_DIR}/third_party/cpp-httplib
  ${EAZYAI_INCLUDE_DIRS}
  ${EAZYAI_UTILS_INCLUDE_DIRS}
  ${EAZYAI_POST_INCLUDE_DIRS}
  ${LUA_INCLUDE_DIRS}
)

add_executable(rtmdet_infer
  src/main.cpp
  src/rtmdet_stage.c
)

target_link_libraries(rtmdet_infer
  ${EAZYAI_LIBRARIES}
  ${EAZYAI_UTILS_LIBRARIES}
  ${EAZYAI_POST_LIBRARIES}
  ${LUA_LIBRARIES}
  Threads::Threads
)

install(TARGETS rtmdet_infer RUNTIME DESTINATION bin)
