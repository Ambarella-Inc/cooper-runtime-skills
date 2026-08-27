#include "jpeg_to_tensor.h"

#include <opencv2/core.hpp>
#include <opencv2/imgcodecs.hpp>

#include <vector>

static int copy_bgr_mat_to_tensor(const cv::Mat &bgr, ea_tensor_t *tensor)
{
	const size_t *shape = ea_tensor_shape(tensor);
	if (bgr.empty() || bgr.type() != CV_8UC3 ||
		(size_t)bgr.cols != shape[EA_W] || (size_t)bgr.rows != shape[EA_H]) {
		return EA_FAIL;
	}

	const size_t pitch = ea_tensor_pitch(tensor);
	uint8_t *tensor_data = (uint8_t *)ea_tensor_data_for_write(tensor, EA_CPU);
	if (tensor_data == NULL) {
		return EA_FAIL;
	}

	std::vector<cv::Mat> channels(3);
	for (int i = 0; i < 3; ++i) {
		channels[i] = cv::Mat(
			bgr.rows, bgr.cols, CV_8UC1,
			tensor_data + (size_t)i * shape[EA_H] * pitch, pitch);
	}
	cv::split(bgr, channels);
	return EA_SUCCESS;
}

ea_tensor_t *cooper_jpeg_bytes_to_bgr_tensor(const uint8_t *jpeg_data, size_t jpeg_size)
{
	if (jpeg_data == NULL || jpeg_size == 0) {
		return NULL;
	}

	const cv::Mat encoded(1, (int)jpeg_size, CV_8UC1, (void *)jpeg_data);
	const cv::Mat bgr = cv::imdecode(encoded, cv::IMREAD_COLOR);
	if (bgr.empty()) {
		return NULL;
	}

	size_t shape[EA_DIM];
	shape[EA_N] = 1;
	shape[EA_C] = 3;
	shape[EA_H] = (size_t)bgr.rows;
	shape[EA_W] = (size_t)bgr.cols;

	ea_tensor_t *tensor = ea_tensor_new(EA_U8, shape, 0);
	if (tensor == NULL) {
		return NULL;
	}
	if (copy_bgr_mat_to_tensor(bgr, tensor) != EA_SUCCESS) {
		ea_tensor_free(tensor);
		return NULL;
	}
	return tensor;
}
