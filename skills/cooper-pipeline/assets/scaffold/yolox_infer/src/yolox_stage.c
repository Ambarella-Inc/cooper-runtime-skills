#include "yolox_stage.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <utils/ea_lua.h>

EA_LOG_DECLARE_LOCAL(EA_LOG_LEVEL_NOTICE);

static int load_labels(const char *label_path, char labels[][YOLOX_LABEL_LEN], int max_labels)
{
	FILE *fp = NULL;
	char line[256];
	int count = 0;
	char *start = NULL;
	char *end = NULL;

	fp = fopen(label_path, "r");
	if (fp == NULL) {
		EA_LOG_ERROR("Cannot open label file: %s\n", label_path);
		return -1;
	}

	while (fgets(line, sizeof(line), fp) != NULL && count < max_labels) {
		start = strchr(line, '"');
		if (start == NULL) {
			start = strchr(line, '\'');
		}
		if (start == NULL) {
			continue;
		}
		start++;
		end = strchr(start, *start == '"' ? '"' : '\'');
		if (end == NULL) {
			continue;
		}
		*end = '\0';
		strncpy(labels[count], start, YOLOX_LABEL_LEN - 1);
		labels[count][YOLOX_LABEL_LEN - 1] = '\0';
		count++;
	}
	fclose(fp);
	return count;
}

int yolox_stage_init(yolox_stage_t *ctx, const char *model_path, const char *lua_path,
	const char *label_path, int log_level)
{
	int rval = EA_SUCCESS;
	lua_State *L = NULL;
	int enable_log = 0;
	float conf_threshold = 0.45f;
	float nms_threshold = 0.3f;
	int class_agnostic = 0;
	ea_postproc_detection_config_t postp_cfg;
	ea_postproc_nn_input_info_t nn_input_info;

	memset(&postp_cfg, 0, sizeof(postp_cfg));
	memset(&nn_input_info, 0, sizeof(nn_input_info));

	do {
		EA_R_ASSERT(ctx != NULL);
		EA_R_ASSERT(model_path != NULL);
		EA_R_ASSERT(lua_path != NULL);
		memset(ctx, 0, sizeof(*ctx));
		EA_LOG_SET_LOCAL(log_level);

		if (label_path != NULL) {
			ctx->label_count = load_labels(label_path, ctx->labels, 80);
			EA_R_ASSERT(ctx->label_count > 0);
		}

		EA_R_OK(ea_lua_init(&L, lua_path));
		if (ea_lua_get_integer(L, "log_level", &log_level, enable_log) == EA_LUA_SUCCESS) {
			EA_LOG_SET_LOCAL(log_level);
		}
		EA_R_OK(ea_lua_get_float(L, "conf_threshold", &conf_threshold, enable_log));
		EA_R_OK(ea_lua_get_float(L, "nms_threshold", &nms_threshold, enable_log));
		EA_R_OK(ea_lua_get_integer(L, "class_agnostic", &class_agnostic, enable_log));
		ea_lua_deinit(L);
		L = NULL;

		ctx->net = ea_net_new(NULL);
		EA_R_ASSERT(ctx->net != NULL);

		EA_R_OK(ea_net_load(ctx->net, EA_NET_LOAD_FILE, (void *)model_path, 1));

		ctx->input_tensor = ea_net_input_by_index(ctx->net, 0);
		ctx->output_tensor = ea_net_output_by_index(ctx->net, 0);
		EA_R_ASSERT(ctx->input_tensor != NULL);
		EA_R_ASSERT(ctx->output_tensor != NULL);

		ctx->postp_input.num = 1;
		ctx->postp_input.p_tensor = (ea_postproc_tensor_t *)calloc(1, sizeof(ea_postproc_tensor_t));
		EA_R_ASSERT(ctx->postp_input.p_tensor != NULL);
		ctx->postp_input.p_tensor[0].p_name = ea_net_output_name(ctx->net, 0);
		ctx->postp_input.p_tensor[0].data_format = EA_P_F32;
		ctx->postp_input.p_tensor[0].pitch = ea_tensor_pitch(ctx->output_tensor);
		ctx->postp_input.p_tensor[0].shape[EA_P_N] = ea_tensor_shape(ctx->output_tensor)[EA_N];
		ctx->postp_input.p_tensor[0].shape[EA_P_C] = ea_tensor_shape(ctx->output_tensor)[EA_C];
		ctx->postp_input.p_tensor[0].shape[EA_P_H] = ea_tensor_shape(ctx->output_tensor)[EA_H];
		ctx->postp_input.p_tensor[0].shape[EA_P_W] = ea_tensor_shape(ctx->output_tensor)[EA_W];

		postp_cfg.postp_input = ctx->postp_input;
		postp_cfg.conf_threshold = conf_threshold;
		postp_cfg.nms_threshold = nms_threshold;
		postp_cfg.output_normalize = 1;
		postp_cfg.p_nn_orig_input_info = &nn_input_info;
		postp_cfg.nn_orig_input_info_num = 1;
		postp_cfg.p_nn_orig_input_info->shape[EA_P_N] = ea_tensor_shape(ctx->input_tensor)[EA_N];
		postp_cfg.p_nn_orig_input_info->shape[EA_P_C] = ea_tensor_shape(ctx->input_tensor)[EA_C];
		postp_cfg.p_nn_orig_input_info->shape[EA_P_H] = ea_tensor_shape(ctx->input_tensor)[EA_H];
		postp_cfg.p_nn_orig_input_info->shape[EA_P_W] = ea_tensor_shape(ctx->input_tensor)[EA_W];

		ctx->postp_ctx = ea_postp_yolox_init(&postp_cfg, class_agnostic);
		EA_R_ASSERT(ctx->postp_ctx != NULL);
	} while (0);

	if (rval < 0) {
		yolox_stage_deinit(ctx);
	}
	if (L != NULL) {
		ea_lua_deinit(L);
	}
	return rval;
}

void yolox_stage_deinit(yolox_stage_t *ctx)
{
	if (ctx == NULL) {
		return;
	}
	if (ctx->postp_ctx != NULL) {
		ea_postp_yolox_deinit(ctx->postp_ctx);
		ctx->postp_ctx = NULL;
	}
	if (ctx->postp_input.p_tensor != NULL) {
		free(ctx->postp_input.p_tensor);
		ctx->postp_input.p_tensor = NULL;
	}
	if (ctx->net != NULL) {
		ea_net_free(ctx->net);
		ctx->net = NULL;
	}
	memset(ctx, 0, sizeof(*ctx));
}

int yolox_stage_forward(yolox_stage_t *ctx)
{
	int rval = EA_SUCCESS;

	do {
		EA_R_ASSERT(ctx != NULL);
		EA_R_OK(ea_net_forward(ctx->net, 1));
		ctx->last_vp_time_us = ea_net_params(ctx->net)->vp_time_us;
	} while (0);

	return rval;
}

ea_tensor_t *yolox_stage_input(yolox_stage_t *ctx)
{
	return ctx->input_tensor;
}

int yolox_stage_get_detections(yolox_stage_t *ctx, ea_postproc_detection_bbox_t *out,
	uint32_t *valid_num, uint32_t max_num)
{
	int rval = EA_SUCCESS;

	do {
		EA_R_ASSERT(ctx != NULL);
		EA_R_ASSERT(out != NULL);
		EA_R_ASSERT(valid_num != NULL);

		ea_tensor_sync_cache(ctx->output_tensor, EA_VP, EA_CPU);
		ctx->postp_input.p_tensor[0].p_buffer = (uint8_t *)ea_tensor_data(ctx->output_tensor);

		EA_R_OK(ea_postp_yolox(ctx->postp_ctx, &ctx->postp_input, max_num, out, valid_num));
		ctx->valid_num = *valid_num;
	} while (0);

	return rval;
}

const char *yolox_stage_label(const yolox_stage_t *ctx, int class_id)
{
	if (ctx == NULL || class_id < 0 || class_id >= ctx->label_count) {
		return "unknown";
	}
	return ctx->labels[class_id];
}

float yolox_stage_last_vp_time_us(const yolox_stage_t *ctx)
{
	if (ctx == NULL) {
		return 0.f;
	}
	return ctx->last_vp_time_us;
}
