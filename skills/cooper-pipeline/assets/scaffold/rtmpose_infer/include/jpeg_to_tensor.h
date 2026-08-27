#ifndef COOPER_JPEG_TO_TENSOR_H
#define COOPER_JPEG_TO_TENSOR_H

#include <eazyai.h>

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/*
 * Decode JPEG bytes to a planar BGR ea_tensor (1x3xHxW), matching the layout
 * produced by ea_tensor_new_from_jpeg() on Cooper (OpenCV-based SDK decode).
 * Caller must ea_tensor_free() the returned tensor.
 */
ea_tensor_t *cooper_jpeg_bytes_to_bgr_tensor(const uint8_t *jpeg_data, size_t jpeg_size);

#ifdef __cplusplus
}
#endif

#endif
