#ifndef RTMDET_STAGE_H_
#define RTMDET_STAGE_H_

#include <eazyai.h>
#include <eazyai_postprocess.h>

#ifdef __cplusplus
extern "C" {
#endif

#define RTMDET_MAX_DETECTIONS 100
#define RTMDET_LABEL_LEN 64
#define RTMDET_NUM_OUTPUTS 3

typedef struct rtmdet_stage_s {
	ea_net_t *net;
	ea_tensor_t *input_tensor;
	ea_tensor_t *output_tensors[RTMDET_NUM_OUTPUTS];
	void *postp_ctx;
	ea_postproc_input_t postp_input;
	float last_vp_time_us;
	char labels[80][RTMDET_LABEL_LEN];
	int label_count;
} rtmdet_stage_t;

int rtmdet_stage_init(rtmdet_stage_t *ctx, const char *model_path, const char *lua_path,
	const char *label_path, int log_level);
void rtmdet_stage_deinit(rtmdet_stage_t *ctx);
int rtmdet_stage_forward(rtmdet_stage_t *ctx);
int rtmdet_stage_get_detections(rtmdet_stage_t *ctx, ea_postproc_detection_bbox_t *out,
	uint32_t *valid_num, uint32_t max_num);
ea_tensor_t *rtmdet_stage_input(rtmdet_stage_t *ctx);
const char *rtmdet_stage_label(const rtmdet_stage_t *ctx, int class_id);
float rtmdet_stage_last_vp_time_us(const rtmdet_stage_t *ctx);

#ifdef __cplusplus
}
#endif

#endif
