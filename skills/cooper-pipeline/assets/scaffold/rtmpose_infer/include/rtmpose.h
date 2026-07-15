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

#ifndef _RTMPOSE_H_
#define _RTMPOSE_H_

#include <eazyai.h>
#include "rtmpose_utils.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct rtmpose_s {
	ea_net_t *net;
	ea_tensor_t *input_tensor;
	ea_tensor_t *output_tensor_simcc_x;
	ea_tensor_t *output_tensor_simcc_y;

	int input_width;
	int input_height;
	float rtmpose_threshold;
	float last_forward_vp_time_us;
} rtmpose_t;

int rtmpose_init(rtmpose_t *rtmpose_ctx, const char *model_path, float rtmpose_threshold, int log_level);
void rtmpose_deinit(rtmpose_t *rtmpose_ctx);
int rtmpose_vp_forward(rtmpose_t *rtmpose_ctx);
float rtmpose_last_forward_vp_time_us(rtmpose_t *rtmpose_ctx);
int rtmpose_get_keypoint_data(rtmpose_t *rtmpose_ctx, rtmpose_bbox_keypoint_t *data);
ea_tensor_t *rtmpose_input(rtmpose_t *rtmpose_ctx);

#ifdef __cplusplus
}
#endif

#endif