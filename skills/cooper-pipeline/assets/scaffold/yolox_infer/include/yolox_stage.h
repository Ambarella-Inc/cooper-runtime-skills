#ifndef YOLOX_STAGE_H_
#define YOLOX_STAGE_H_

#include <eazyai.h>
#include <eazyai_postprocess.h>

#ifdef __cplusplus
extern "C" {
#endif

#define YOLOX_MAX_DETECTIONS 100
#define YOLOX_LABEL_LEN 64

typedef struct yolox_stage_s {
	ea_net_t *net;
	ea_tensor_t *input_tensor;
	ea_tensor_t *output_tensor;
	void *postp_ctx;
	ea_postproc_input_t postp_input;
	uint32_t valid_num;
	float last_vp_time_us;
	char labels[80][YOLOX_LABEL_LEN];
	int label_count;
} yolox_stage_t;

int yolox_stage_init(yolox_stage_t *ctx, const char *model_path, const char *lua_path,
	const char *label_path, int log_level);
void yolox_stage_deinit(yolox_stage_t *ctx);
int yolox_stage_forward(yolox_stage_t *ctx);
int yolox_stage_get_detections(yolox_stage_t *ctx, ea_postproc_detection_bbox_t *out,
	uint32_t *valid_num, uint32_t max_num);
ea_tensor_t *yolox_stage_input(yolox_stage_t *ctx);
const char *yolox_stage_label(const yolox_stage_t *ctx, int class_id);
float yolox_stage_last_vp_time_us(const yolox_stage_t *ctx);

#ifdef __cplusplus
}
#endif

#endif
