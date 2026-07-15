#include "rtmdet_stage.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <utils/ea_lua.h>

EA_LOG_DECLARE_LOCAL(EA_LOG_LEVEL_NOTICE);

static const char *RTMDET_STRIDE_LABELS[RTMDET_NUM_OUTPUTS] = {
	"stride8", "stride16", "stride32",
};

typedef struct rtmdet_output_rank_s {
	ea_tensor_t *tensor;
	size_t spatial;
} rtmdet_output_rank_t;

static int load_labels(const char *label_path, char labels[][RTMDET_LABEL_LEN], int max_labels)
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
		strncpy(labels[count], start, RTMDET_LABEL_LEN - 1);
		labels[count][RTMDET_LABEL_LEN - 1] = '\0';
		count++;
	}
	fclose(fp);
	return count;
}

static size_t tensor_spatial_area(ea_tensor_t *tensor)
{
	const size_t *shape = ea_tensor_shape(tensor);
	return shape[EA_H] * shape[EA_W];
}

static void swap_output_rank(rtmdet_output_rank_t *a, rtmdet_output_rank_t *b)
{
	rtmdet_output_rank_t tmp = *a;
	*a = *b;
	*b = tmp;
}

static void setup_postp_tensor(ea_postproc_tensor_t *pt, ea_tensor_t *tensor)
{
	pt->p_buffer = NULL;
	pt->data_format = EA_P_F32;
	pt->pitch = ea_tensor_pitch(tensor);
	pt->shape[EA_P_N] = ea_tensor_shape(tensor)[EA_N];
	pt->shape[EA_P_C] = ea_tensor_shape(tensor)[EA_C];
	pt->shape[EA_P_H] = ea_tensor_shape(tensor)[EA_H];
	pt->shape[EA_P_W] = ea_tensor_shape(tensor)[EA_W];
}

static int assign_outputs_by_spatial_size(rtmdet_stage_t *ctx)
{
	int rval = EA_SUCCESS;
	int num = ea_net_output_num(ctx->net);
	rtmdet_output_rank_t ranked[RTMDET_NUM_OUTPUTS];
	int i = 0;
	int j = 0;

	do {
		if (num != RTMDET_NUM_OUTPUTS) {
			EA_LOG_ERROR("RTMDet expects %d outputs, model has %d\n", RTMDET_NUM_OUTPUTS, num);
			rval = EA_FAIL;
			break;
		}

		for (i = 0; i < num; ++i) {
			ranked[i].tensor = ea_net_output_by_index(ctx->net, i);
			EA_R_ASSERT(ranked[i].tensor != NULL);
			ranked[i].spatial = tensor_spatial_area(ranked[i].tensor);
		}

		/* Largest H×W → stride 8, then 16, smallest → 32 (see assets/template/rtmpose/src/rtmdet.c). */
		for (i = 0; i < num - 1; ++i) {
			for (j = i + 1; j < num; ++j) {
				if (ranked[j].spatial > ranked[i].spatial) {
					swap_output_rank(&ranked[i], &ranked[j]);
				}
			}
		}

		ctx->postp_input.num = RTMDET_NUM_OUTPUTS;
		ctx->postp_input.p_tensor = (ea_postproc_tensor_t *)malloc(
			RTMDET_NUM_OUTPUTS * sizeof(ea_postproc_tensor_t));
		EA_R_ASSERT(ctx->postp_input.p_tensor != NULL);
		memset(ctx->postp_input.p_tensor, 0,
			RTMDET_NUM_OUTPUTS * sizeof(ea_postproc_tensor_t));

		for (i = 0; i < num; ++i) {
			const size_t *shape = ea_tensor_shape(ranked[i].tensor);
			const char *port = "?";

			ctx->output_tensors[i] = ranked[i].tensor;
			setup_postp_tensor(&ctx->postp_input.p_tensor[i], ranked[i].tensor);
			for (j = 0; j < num; ++j) {
				if (ea_net_output_by_index(ctx->net, j) == ranked[i].tensor) {
					port = ea_net_output_name(ctx->net, j);
					break;
				}
			}
			EA_LOG_NOTICE(
				"RTMDet %s: port=%s H=%zu W=%zu area=%zu\n",
				RTMDET_STRIDE_LABELS[i], port ? port : "?",
				shape[EA_H], shape[EA_W], ranked[i].spatial);
		}
	} while (0);

	return rval;
}

int rtmdet_stage_init(rtmdet_stage_t *ctx, const char *model_path, const char *lua_path,
	const char *label_path, int log_level)
{
	int rval = EA_SUCCESS;
	lua_State *L = NULL;
	int enable_log = 0;
	float score_thr = 0.3f;
	float iou_thr = 0.65f;
	int nms_pre = 5000;
	int max_per_img = 100;
	int num_classes = 80;
	ea_postproc_detection_config_t postp_cfg = {0};
	ea_postproc_nn_input_info_t nn_input_info = {0};

	do {
		EA_R_ASSERT(ctx != NULL);
		EA_R_ASSERT(model_path != NULL);
		EA_R_ASSERT(lua_path != NULL);
		EA_LOG_SET_LOCAL(log_level);
		memset(ctx, 0, sizeof(*ctx));

		if (label_path != NULL) {
			ctx->label_count = load_labels(label_path, ctx->labels, 80);
			EA_R_ASSERT(ctx->label_count > 0);
		}

		EA_R_OK(ea_lua_init(&L, lua_path));
		if (ea_lua_get_integer(L, "log_level", &log_level, enable_log) == EA_LUA_SUCCESS) {
			EA_LOG_SET_LOCAL(log_level);
		}
		EA_R_OK(ea_lua_get_float(L, "score_thr", &score_thr, enable_log));
		EA_R_OK(ea_lua_get_float(L, "iou_thr", &iou_thr, enable_log));
		EA_R_OK(ea_lua_get_integer(L, "nms_pre", &nms_pre, enable_log));
		EA_R_OK(ea_lua_get_integer(L, "max_per_img", &max_per_img, enable_log));
		EA_R_OK(ea_lua_get_integer(L, "num_classes", &num_classes, enable_log));
		ea_lua_deinit(L);
		L = NULL;

		ctx->net = ea_net_new(NULL);
		EA_R_ASSERT(ctx->net != NULL);
		if (log_level == EA_LOG_LEVEL_VERBOSE) {
			ea_net_params(ctx->net)->verbose_print = 1;
		}

		EA_R_OK(ea_net_load(ctx->net, EA_NET_LOAD_FILE, (void *)model_path, 1));

		ctx->input_tensor = ea_net_input_by_index(ctx->net, 0);
		EA_R_ASSERT(ctx->input_tensor != NULL);
		{
			const char *in_port = ea_net_input_name(ctx->net, 0);
			EA_LOG_NOTICE("RTMDet input: port=%s H=%zu W=%zu\n",
				in_port ? in_port : "?",
				ea_tensor_shape(ctx->input_tensor)[EA_H],
				ea_tensor_shape(ctx->input_tensor)[EA_W]);
		}
		EA_R_OK(assign_outputs_by_spatial_size(ctx));

		{
			const size_t channels = ea_tensor_shape(ctx->output_tensors[0])[EA_C];
			int model_classes = (int)channels - 4;

			if (model_classes < 1) {
				EA_LOG_ERROR("RTMDet output channels=%zu; need at least 5 (class + 4 bbox)\n",
					channels);
				rval = EA_FAIL;
				break;
			}
			if (num_classes != model_classes) {
				EA_LOG_NOTICE(
					"RTMDet num_classes: lua=%d, model channels=%zu -> using %d\n",
					num_classes, channels, model_classes);
				num_classes = model_classes;
			}
		}

		postp_cfg.postp_input = ctx->postp_input;
		postp_cfg.p_nn_orig_input_info = &nn_input_info;
		postp_cfg.nn_orig_input_info_num = 1;
		postp_cfg.p_nn_orig_input_info->shape[EA_P_N] = ea_tensor_shape(ctx->input_tensor)[EA_N];
		postp_cfg.p_nn_orig_input_info->shape[EA_P_C] = ea_tensor_shape(ctx->input_tensor)[EA_C];
		postp_cfg.p_nn_orig_input_info->shape[EA_P_H] = ea_tensor_shape(ctx->input_tensor)[EA_H];
		postp_cfg.p_nn_orig_input_info->shape[EA_P_W] = ea_tensor_shape(ctx->input_tensor)[EA_W];
		postp_cfg.conf_threshold = score_thr;
		postp_cfg.nms_threshold = iou_thr;
		postp_cfg.nms_topk = (uint32_t)nms_pre;
		postp_cfg.topk = (uint32_t)max_per_img;
		postp_cfg.class_num = (uint32_t)num_classes;
		postp_cfg.log_level = log_level;

		ctx->postp_ctx = ea_postp_rtmdet_init(&postp_cfg);
		EA_R_ASSERT(ctx->postp_ctx != NULL);
	} while (0);

	if (rval < 0) {
		rtmdet_stage_deinit(ctx);
	}
	if (L != NULL) {
		ea_lua_deinit(L);
	}
	return rval;
}

void rtmdet_stage_deinit(rtmdet_stage_t *ctx)
{
	if (ctx == NULL) {
		return;
	}
	if (ctx->postp_ctx != NULL) {
		ea_postp_rtmdet_deinit(ctx->postp_ctx);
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
	EA_LOG_NOTICE("rtmdet_stage deinit\n");
}

int rtmdet_stage_forward(rtmdet_stage_t *ctx)
{
	int rval = EA_SUCCESS;

	do {
		EA_R_ASSERT(ctx != NULL);
		EA_R_OK(ea_net_forward(ctx->net, 1));
		ctx->last_vp_time_us = ea_net_params(ctx->net)->vp_time_us;
	} while (0);

	return rval;
}

ea_tensor_t *rtmdet_stage_input(rtmdet_stage_t *ctx)
{
	return ctx->input_tensor;
}

int rtmdet_stage_get_detections(rtmdet_stage_t *ctx, ea_postproc_detection_bbox_t *out,
	uint32_t *valid_num, uint32_t max_num)
{
	int rval = EA_SUCCESS;
	int i = 0;

	do {
		EA_R_ASSERT(ctx != NULL);
		EA_R_ASSERT(out != NULL);
		EA_R_ASSERT(valid_num != NULL);

		for (i = 0; i < RTMDET_NUM_OUTPUTS; ++i) {
			ea_tensor_sync_cache(ctx->output_tensors[i], EA_VP, EA_CPU);
			ctx->postp_input.p_tensor[i].p_buffer =
				(uint8_t *)ea_tensor_data(ctx->output_tensors[i]);
		}

		EA_R_OK(ea_postp_rtmdet(ctx->postp_ctx, &ctx->postp_input, max_num, out, valid_num));
	} while (0);

	return rval;
}

const char *rtmdet_stage_label(const rtmdet_stage_t *ctx, int class_id)
{
	if (ctx == NULL || class_id < 0 || class_id >= ctx->label_count) {
		return "unknown";
	}
	return ctx->labels[class_id];
}

float rtmdet_stage_last_vp_time_us(const rtmdet_stage_t *ctx)
{
	if (ctx == NULL) {
		return 0.f;
	}
	return ctx->last_vp_time_us;
}
