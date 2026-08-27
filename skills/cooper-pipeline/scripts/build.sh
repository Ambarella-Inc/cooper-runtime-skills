#!/usr/bin/env bash
# Configure and build a C++ inference node project on device.
set -euo pipefail

NODE_DIR=""
BUILD_TYPE="Release"

usage() {
  cat <<EOF
Usage: build.sh --node-dir PATH [--build-type Release|Debug]

PATH must be an inference node root (directory containing CMakeLists.txt),
e.g. ~/cooper_pipelines/yolox/yolox_infer. Runs cmake and make install in PATH/build.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --node-dir) NODE_DIR="$2"; shift 2 ;;
    --build-type) BUILD_TYPE="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 1 ;;
  esac
done

if [[ -z "${NODE_DIR}" ]]; then
  echo "--node-dir is required" >&2
  usage >&2
  exit 1
fi

ROOT="$(cd "${NODE_DIR}" && pwd)"
BUILD="${ROOT}/build"
INSTALL="${ROOT}/install"

if [[ -f "${BUILD}/CMakeCache.txt" ]]; then
  cached_home="$(sed -n 's/^CMAKE_HOME_DIRECTORY:INTERNAL=//p' "${BUILD}/CMakeCache.txt" | head -1)"
  if [[ -n "${cached_home}" && "${cached_home}" != "${ROOT}" ]]; then
    echo "Removing stale CMake cache in ${BUILD} (was ${cached_home})"
    rm -rf "${BUILD}"
  fi
fi

if [[ ! -f "${ROOT}/CMakeLists.txt" ]]; then
  echo "Missing CMakeLists.txt at ${ROOT}; run init_pipeline.sh first" >&2
  exit 1
fi

mkdir -p "${BUILD}" "${INSTALL}"
cmake -S "${ROOT}" -B "${BUILD}" \
  -DCMAKE_BUILD_TYPE="${BUILD_TYPE}" \
  -DCMAKE_INSTALL_PREFIX="${INSTALL}"
cmake --build "${BUILD}" -j"$(nproc 2>/dev/null || echo 2)"
cmake --install "${BUILD}"

echo "Installed to ${INSTALL}/bin"
