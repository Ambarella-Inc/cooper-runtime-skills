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

#ifndef _RTMPOSE_UTILS_H_
#define _RTMPOSE_UTILS_H_

#ifdef __cplusplus
extern "C" {
#endif

enum {
	RTMPOSE_NOSE,
	RTMPOSE_LEFT_EYE,
	RTMPOSE_RIGHT_EYE,
	RTMPOSE_LEFT_EAR,
	RTMPOSE_RIGHT_EAR,
	RTMPOSE_LEFT_SHOULDER,
	RTMPOSE_RIGHT_SHOULDER,
	RTMPOSE_LEFT_ELBOW,
	RTMPOSE_RIGHT_ELBOW,
	RTMPOSE_LEFT_WRIST,
	RTMPOSE_RIGHT_WRIST,
	RTMPOSE_LEFT_HIP,
	RTMPOSE_RIGHT_HIP,
	RTMPOSE_LEFT_KNEE,
	RTMPOSE_RIGHT_KNEE,
	RTMPOSE_LEFT_ANKLE,
	RTMPOSE_RIGHT_ANKLE,
	RTMPOSE_KEYPOINT_NUM
};

#define RTMPOSE_LINE_NUM 19
static int RTMPOSE_LINE_MAP[RTMPOSE_LINE_NUM][2] = {
	{RTMPOSE_NOSE, RTMPOSE_LEFT_EYE},
	{RTMPOSE_NOSE, RTMPOSE_RIGHT_EYE},
	{RTMPOSE_RIGHT_EYE, RTMPOSE_LEFT_EYE},
	{RTMPOSE_RIGHT_EYE, RTMPOSE_RIGHT_EAR},
	{RTMPOSE_LEFT_EYE, RTMPOSE_LEFT_EAR},
	{RTMPOSE_LEFT_EAR, RTMPOSE_LEFT_SHOULDER},
	{RTMPOSE_RIGHT_EAR, RTMPOSE_RIGHT_SHOULDER},
	{RTMPOSE_LEFT_SHOULDER, RTMPOSE_RIGHT_SHOULDER},
	{RTMPOSE_RIGHT_SHOULDER, RTMPOSE_RIGHT_ELBOW},
	{RTMPOSE_LEFT_SHOULDER, RTMPOSE_LEFT_ELBOW},
	{RTMPOSE_RIGHT_ELBOW, RTMPOSE_RIGHT_WRIST},
	{RTMPOSE_LEFT_ELBOW, RTMPOSE_LEFT_WRIST},
	{RTMPOSE_LEFT_HIP, RTMPOSE_LEFT_SHOULDER},
	{RTMPOSE_RIGHT_HIP, RTMPOSE_RIGHT_SHOULDER},
	{RTMPOSE_LEFT_HIP, RTMPOSE_RIGHT_HIP},
	{RTMPOSE_RIGHT_HIP, RTMPOSE_RIGHT_KNEE},
	{RTMPOSE_LEFT_HIP, RTMPOSE_LEFT_KNEE},
	{RTMPOSE_LEFT_KNEE, RTMPOSE_LEFT_ANKLE},
	{RTMPOSE_RIGHT_KNEE, RTMPOSE_RIGHT_ANKLE}
};

typedef struct rtmpose_bbox_keypoint_s {
	//bbox
	float x1;
	float y1;
	float x2;
	float y2;
	float bbox_score;
	//keypoint
	float keypoint_score[RTMPOSE_KEYPOINT_NUM];
	float keypoint_x[RTMPOSE_KEYPOINT_NUM];
	float keypoint_y[RTMPOSE_KEYPOINT_NUM];
} rtmpose_bbox_keypoint_t;

#ifdef __cplusplus
}
#endif

#endif