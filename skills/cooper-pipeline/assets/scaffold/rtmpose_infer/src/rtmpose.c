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

#include <stdio.h>
#include <math.h>
#include <string.h>
#include <float.h>

#include <eazyai.h>

#include "rtmpose.h"

EA_LOG_DECLARE_LOCAL(EA_LOG_LEVEL_NOTICE);

#define RTMPOSE_MODEL_INPUT_NAME "input"
#define RTMPOSE_MODEL_OUTPUT_SIMCC_X_NAME "simcc_x"
#define RTMPOSE_MODEL_OUTPUT_SIMCC_Y_NAME "simcc_y"

int rtmpose_init(rtmpose_t *rtmpose_ctx, const char *model_path, float rtmpose_threshold, int log_level)
{
	int rval = EA_SUCCESS;

	do {
		EA_R_ASSERT(rtmpose_ctx != NULL);
		EA_R_ASSERT(model_path != NULL);
		EA_LOG_SET_LOCAL(log_level);
		memset(rtmpose_ctx, 0, sizeof(rtmpose_t));

		rtmpose_ctx->rtmpose_threshold = rtmpose_threshold;
		rtmpose_ctx->net = ea_net_new(NULL);
		EA_R_ASSERT(rtmpose_ctx->net != NULL);
		if (log_level == EA_LOG_LEVEL_VERBOSE) {
			ea_net_params(rtmpose_ctx->net)->verbose_print = 1;
		}

		EA_R_OK(ea_net_config_input(rtmpose_ctx->net, RTMPOSE_MODEL_INPUT_NAME));
		EA_R_OK(ea_net_config_output(rtmpose_ctx->net, RTMPOSE_MODEL_OUTPUT_SIMCC_X_NAME));
		EA_R_OK(ea_net_config_output(rtmpose_ctx->net, RTMPOSE_MODEL_OUTPUT_SIMCC_Y_NAME));
		EA_R_OK(ea_net_load(rtmpose_ctx->net, EA_NET_LOAD_FILE, (void *)model_path, 1/*max_batch*/));
		rtmpose_ctx->input_tensor = ea_net_input(rtmpose_ctx->net, RTMPOSE_MODEL_INPUT_NAME);
		rtmpose_ctx->output_tensor_simcc_x = ea_net_output(rtmpose_ctx->net, RTMPOSE_MODEL_OUTPUT_SIMCC_X_NAME);
		rtmpose_ctx->output_tensor_simcc_y = ea_net_output(rtmpose_ctx->net, RTMPOSE_MODEL_OUTPUT_SIMCC_Y_NAME);
		EA_R_ASSERT(rtmpose_ctx->input_tensor != NULL);
		EA_R_ASSERT(rtmpose_ctx->output_tensor_simcc_x != NULL);
		EA_R_ASSERT(rtmpose_ctx->output_tensor_simcc_y != NULL);
		EA_R_ASSERT(ea_tensor_shape(rtmpose_ctx->output_tensor_simcc_x)[2] == RTMPOSE_KEYPOINT_NUM);
		EA_R_ASSERT(ea_tensor_shape(rtmpose_ctx->output_tensor_simcc_y)[2] == RTMPOSE_KEYPOINT_NUM);

		rtmpose_ctx->input_height = ea_tensor_shape(rtmpose_ctx->input_tensor)[2];
		rtmpose_ctx->input_width = ea_tensor_shape(rtmpose_ctx->input_tensor)[3];
	} while (0);

	if (rval < 0) {
		if (rtmpose_ctx->net) {
			ea_net_free(rtmpose_ctx->net);
			rtmpose_ctx->net = NULL;
		}
	}

	return rval;
}

void rtmpose_deinit(rtmpose_t *rtmpose_ctx)
{
	if (rtmpose_ctx->net != NULL) {
		ea_net_free(rtmpose_ctx->net);
		rtmpose_ctx->net = NULL;
	}

	EA_LOG_NOTICE("rtmpose deinit\n");
}

int rtmpose_vp_forward(rtmpose_t *rtmpose_ctx)
{
	int rval = EA_SUCCESS;

	do {
		EA_R_OK(ea_net_forward(rtmpose_ctx->net, 1/*batch*/));
		rtmpose_ctx->last_forward_vp_time_us = ea_net_params(rtmpose_ctx->net)->vp_time_us;
	} while (0);

	return rval;
}

float rtmpose_last_forward_vp_time_us(rtmpose_t *rtmpose_ctx)
{
	if (rtmpose_ctx == NULL) {
		return 0.f;
	}
	return rtmpose_ctx->last_forward_vp_time_us;
}

ea_tensor_t *rtmpose_input(rtmpose_t *rtmpose_ctx)
{
	return rtmpose_ctx->input_tensor;
}

int rtmpose_get_keypoint_data(rtmpose_t *rtmpose_ctx, rtmpose_bbox_keypoint_t *data)
{
	int rval = EA_SUCCESS;
	float *tensor_data_simcc_x = NULL;
	float *tensor_data_simcc_y = NULL;
	int pitch_simcc_x = 0;
	int pitch_simcc_y = 0;
	float max_x_value = -FLT_MAX;
	float max_y_value = -FLT_MAX;
	int max_x_index = -1;
	int max_y_index = -1;
	int simcc_x_offset = 0;
	int simcc_y_offset = 0;
	int dim_x = 0;
	int dim_y = 0;
	int i = 0;
	int j = 0;

	do {
		EA_R_ASSERT(data);
		EA_R_ASSERT(rtmpose_ctx);
		memset(data->keypoint_score, 0, sizeof(data->keypoint_score));
		memset(data->keypoint_x, 0, sizeof(data->keypoint_x));
		memset(data->keypoint_y, 0, sizeof(data->keypoint_y));
		dim_x = ea_tensor_shape(rtmpose_ctx->output_tensor_simcc_x)[3];
		dim_y = ea_tensor_shape(rtmpose_ctx->output_tensor_simcc_y)[3];
		ea_tensor_sync_cache(rtmpose_ctx->output_tensor_simcc_x, EA_VP, EA_CPU);
		ea_tensor_sync_cache(rtmpose_ctx->output_tensor_simcc_y, EA_VP, EA_CPU);
		tensor_data_simcc_x = (float *)ea_tensor_data(rtmpose_ctx->output_tensor_simcc_x);
		tensor_data_simcc_y = (float *)ea_tensor_data(rtmpose_ctx->output_tensor_simcc_y);
		pitch_simcc_x = ea_tensor_pitch(rtmpose_ctx->output_tensor_simcc_x)/sizeof(float);
		pitch_simcc_y = ea_tensor_pitch(rtmpose_ctx->output_tensor_simcc_y)/sizeof(float);

		for (i = 0; i < RTMPOSE_KEYPOINT_NUM; i++) {
			simcc_x_offset = i * pitch_simcc_x;
			simcc_y_offset = i * pitch_simcc_y;
			max_x_value = -FLT_MAX;
			max_y_value = -FLT_MAX;
			max_x_index = -1;
			max_y_index = -1;
			for (j = 0; j < dim_x; j++) {
				if (tensor_data_simcc_x[simcc_x_offset + j] > max_x_value) {
					max_x_value = tensor_data_simcc_x[simcc_x_offset + j];
					max_x_index = j;
				}
			}
			for (j = 0; j < dim_y; j++) {
				if (tensor_data_simcc_y[simcc_y_offset + j] > max_y_value) {
					max_y_value = tensor_data_simcc_y[simcc_y_offset + j];
					max_y_index = j;
				}
			}
			max_x_value = (max_x_value + max_y_value) / 2.0;
			data->keypoint_score[i] = max_x_value;
			data->keypoint_x[i] = ((float)max_x_index/(float)dim_x) * (data->x2 - data->x1) + data->x1;
			data->keypoint_y[i] = ((float)max_y_index/(float)dim_y) * (data->y2 - data->y1) + data->y1;
			EA_LOG_DEBUG("keypoint %d: score: %f, x: %f, y: %f\n",
				i, data->keypoint_score[i], data->keypoint_x[i], data->keypoint_y[i]);
		}
	} while (0);

	return rval;
}