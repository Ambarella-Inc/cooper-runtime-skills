/******************************************************************************
 * BSD 3-Clause License
 *
 * Copyright (c) 2025 Ambarella International LP
 * All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions are met:
 *
 * * Redistributions of source code must retain the above copyright notice, this
 *   list of conditions and the following disclaimer.
 *
 * * Redistributions in binary form must reproduce the above copyright notice,
 *   this list of conditions and the following disclaimer in the documentation
 *   and/or other materials provided with the distribution.
 *
 * * Neither the name of the copyright holder nor the names of its
 *   contributors may be used to endorse or promote products derived from
 *   this software without specific prior written permission.
 *
 * THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
 * AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
 * IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
 * DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
 * FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
 * DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
 * SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
 * CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
 * OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
 * OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
 ****************************************************************************/

#ifndef _RTMDET_H_
#define _RTMDET_H_

#include <eazyai.h>
#include "rtmpose_utils.h"
#include "eazyai_postprocess.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct rtmdet_s {
	ea_net_t *net;
	ea_tensor_t *input_tensor;
	ea_tensor_t *output_tensor_s8;
	ea_tensor_t *output_tensor_s16;
	ea_tensor_t *output_tensor_s32;
	// Post-processing context
	ea_postproc_input_t postp_input;
	void *postp_ctx;
	ea_postproc_detection_bbox_t *postp_result;
	uint32_t postp_valid_num;
	int input_width;
	int input_height;
	float rtmdet_conf_threshold;	/*!< Confidence threshold for filtering boxes */
	float rtmdet_nms_threshold;		/*!< IoU threshold for NMS */
} rtmdet_t;

int rtmdet_init(rtmdet_t *rtmdet_ctx, const char *model_path, float rtmdet_conf_threshold, float rtmdet_nms_threshold, int log_level);
void rtmdet_deinit(rtmdet_t *rtmdet_ctx);
int rtmdet_vp_forward(rtmdet_t *rtmdet_ctx);
int rtmdet_get_bbox_data(rtmdet_t *rtmdet_ctx, rtmpose_bbox_keypoint_t *data, int *valid_bbox_num, int max_bbox_num);
ea_tensor_t *rtmdet_input(rtmdet_t *rtmdet_ctx);

#ifdef __cplusplus
}
#endif

#endif
