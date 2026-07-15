#include <eazyai.h>

#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <getopt.h>
#include <regex>
#include <signal.h>
#include <sys/prctl.h>
#include <unistd.h>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#include "httplib.h"

extern "C" {
#include "rtmpose.h"
#include "rtmpose_utils.h"
}

EA_LOG_DECLARE_LOCAL(EA_LOG_LEVEL_NOTICE);

#define COCO_PERSON_CLASS_ID 0
#define MAX_PERSONS 100

struct AppConfig {
	int listen_port = 9002;
	int log_level = EA_LOG_LEVEL_NOTICE;
	float rtmpose_threshold = 0.5f;
	std::string upstream_images_url;
	std::string upstream_inference_url;
	std::string model_path;
	std::string node_id = "rtmpose";
};

struct UpstreamDet {
	int class_id = -1;
	std::string label;
	float score = 0.f;
	float x1 = 0.f;
	float y1 = 0.f;
	float x2 = 0.f;
	float y2 = 0.f;
};

struct LatestResult {
	std::mutex mu;
	std::string json;
	bool ready = false;
};

static std::atomic<bool> g_stop{false};
static LatestResult g_result;
static std::string g_pidfile_path;

static void remove_pidfile(void)
{
	if (g_pidfile_path.empty()) {
		return;
	}
	FILE *f = fopen(g_pidfile_path.c_str(), "r");
	if (f == NULL) {
		return;
	}
	int stored = 0;
	if (fscanf(f, "%d", &stored) == 1 && stored == getpid()) {
		fclose(f);
		unlink(g_pidfile_path.c_str());
	} else {
		fclose(f);
	}
}

static void install_node_identity(const AppConfig &cfg)
{
	char title[16];
	snprintf(title, sizeof(title), "coop:%.11s", cfg.node_id.c_str());
	prctl(PR_SET_NAME, title, 0, 0, 0);

	char path[256];
	snprintf(path, sizeof(path), "/tmp/cooper-pipeline-%s.pid", cfg.node_id.c_str());
	g_pidfile_path = path;
	FILE *f = fopen(path, "w");
	if (f != NULL) {
		fprintf(f, "%d\n", getpid());
		fclose(f);
	}
	atexit(remove_pidfile);
}

static void on_signal(int)
{
	g_stop = true;
}

static int clamp_size(int v, int min_v, int max_v)
{
	if (v < min_v) {
		return min_v;
	}
	if (v > max_v) {
		return max_v;
	}
	return v;
}

static void adjust_person_roi(ea_roi_t *roi, int img_w, int img_h)
{
	int cx = roi->x + roi->w / 2;
	int cy = roi->y + roi->h / 2;

	if (roi->h / roi->w >= 2) {
		roi->w = roi->h / 2;
	} else {
		roi->h = roi->w * 2;
	}
	roi->x = cx - roi->w / 2;
	roi->y = cy - roi->h / 2;
	roi->x -= roi->x % 2;
	roi->x = clamp_size(roi->x, 0, img_w - 1);
	roi->y -= roi->y % 2;
	roi->y = clamp_size(roi->y, 0, img_h - 1);
	roi->w += roi->w % 2;
	roi->w = clamp_size(roi->w, 0, img_w - roi->x);
	roi->h += roi->h % 2;
	roi->h = clamp_size(roi->h, 0, img_h - roi->y);
}

static ea_tensor_t *new_rgb_crop_tensor(int crop_h, int crop_w)
{
	size_t shape[4];
	shape[EA_N] = 1;
	shape[EA_C] = 3;
	shape[EA_H] = (size_t)crop_h;
	shape[EA_W] = (size_t)crop_w;
	return ea_tensor_new(EA_U8, shape, 0);
}

static bool parse_upstream_json(const std::string &json, int64_t *ts_ms, int *frame_w,
	int *frame_h, std::vector<UpstreamDet> *dets)
{
	if (ts_ms == NULL || frame_w == NULL || frame_h == NULL || dets == NULL) {
		return false;
	}
	dets->clear();

	std::smatch m;
	std::regex ts_re(R"("timestamp_ms"\s*:\s*(-?\d+))");
	if (std::regex_search(json, m, ts_re)) {
		*ts_ms = std::strtoll(m[1].str().c_str(), NULL, 10);
	} else {
		return false;
	}

	std::regex fw_re(R"("frame_width"\s*:\s*(\d+))");
	if (std::regex_search(json, m, fw_re)) {
		*frame_w = std::atoi(m[1].str().c_str());
	}
	std::regex fh_re(R"("frame_height"\s*:\s*(\d+))");
	if (std::regex_search(json, m, fh_re)) {
		*frame_h = std::atoi(m[1].str().c_str());
	}

	std::regex det_re(
		R"re(\{"class_id"\s*:\s*(-?\d+)\s*,\s*"label"\s*:\s*"([^"]*)"\s*,\s*"score"\s*:\s*([0-9.eE+-]+)\s*,\s*"bounding_box_2d"\s*:\s*\{"x1"\s*:\s*([0-9.eE+-]+)\s*,\s*"y1"\s*:\s*([0-9.eE+-]+)\s*,\s*"x2"\s*:\s*([0-9.eE+-]+)\s*,\s*"y2"\s*:\s*([0-9.eE+-]+)\s*\})re");
	auto begin = std::sregex_iterator(json.begin(), json.end(), det_re);
	auto end = std::sregex_iterator();
	for (auto it = begin; it != end; ++it) {
		UpstreamDet det;
		det.class_id = std::atoi((*it)[1].str().c_str());
		det.label = (*it)[2].str();
		det.score = std::atof((*it)[3].str().c_str());
		det.x1 = std::atof((*it)[4].str().c_str());
		det.y1 = std::atof((*it)[5].str().c_str());
		det.x2 = std::atof((*it)[6].str().c_str());
		det.y2 = std::atof((*it)[7].str().c_str());
		dets->push_back(det);
	}
	return true;
}

static bool is_person_det(const UpstreamDet &det)
{
	if (det.class_id == COCO_PERSON_CLASS_ID) {
		return true;
	}
	return det.label == "person";
}

static std::string json_escape(const std::string &s)
{
	std::string out;
	for (char c : s) {
		if (c == '"' || c == '\\') {
			out += '\\';
		}
		out += c;
	}
	return out;
}

static void append_keypoints_and_lines(std::string *out, const rtmpose_bbox_keypoint_t &pose,
	float threshold)
{
	*out += ",\"point_2d_array\":[";
	bool first_pt = true;
	for (int j = 0; j < RTMPOSE_KEYPOINT_NUM; ++j) {
		if (pose.keypoint_score[j] < threshold) {
			continue;
		}
		char pt[128];
		snprintf(pt, sizeof(pt), "%s{\"x\":%.6f,\"y\":%.6f}", first_pt ? "" : ",",
			pose.keypoint_x[j], pose.keypoint_y[j]);
		*out += pt;
		first_pt = false;
	}
	*out += "],\"line_2d_array\":[";
	bool first_ln = true;
	for (int j = 0; j < RTMPOSE_LINE_NUM; ++j) {
		int a = RTMPOSE_LINE_MAP[j][0];
		int b = RTMPOSE_LINE_MAP[j][1];
		if (pose.keypoint_score[a] < threshold || pose.keypoint_score[b] < threshold) {
			continue;
		}
		char ln[256];
		snprintf(ln, sizeof(ln),
			"%s{\"p1\":{\"x\":%.6f,\"y\":%.6f},\"p2\":{\"x\":%.6f,\"y\":%.6f}}",
			first_ln ? "" : ",", pose.keypoint_x[a], pose.keypoint_y[a],
			pose.keypoint_x[b], pose.keypoint_y[b]);
		*out += ln;
		first_ln = false;
	}
	*out += "]";
}

static std::string build_pose_json(int64_t timestamp_ms, int frame_w, int frame_h,
	float vp_time_us, const std::vector<UpstreamDet> &upstream,
	const std::vector<rtmpose_bbox_keypoint_t> &poses,
	const std::vector<size_t> &pose_det_index, float threshold)
{
	std::string out;
	char hdr[384];
	if (vp_time_us > 0.f) {
		snprintf(hdr, sizeof(hdr),
			"{\"timestamp_ms\":%lld,\"frame_width\":%d,\"frame_height\":%d,"
			"\"vp_time_us\":%.3f,\"detections\":[",
			(long long)timestamp_ms, frame_w, frame_h, vp_time_us);
	} else {
		snprintf(hdr, sizeof(hdr),
			"{\"timestamp_ms\":%lld,\"frame_width\":%d,\"frame_height\":%d,"
			"\"detections\":[",
			(long long)timestamp_ms, frame_w, frame_h);
	}
	out += hdr;

	bool first = true;
	for (size_t p = 0; p < poses.size(); ++p) {
		if (p >= pose_det_index.size()) {
			break;
		}
		size_t i = pose_det_index[p];
		if (i >= upstream.size()) {
			continue;
		}
		const UpstreamDet &det = upstream[i];
		const rtmpose_bbox_keypoint_t &pose = poses[p];
		float score = pose.bbox_score > 0.f ? pose.bbox_score : det.score;
		char item[768];
		snprintf(item, sizeof(item),
			"%s{\"class_id\":%d,\"label\":\"%s\",\"score\":%.6f,\"bounding_box_2d\":"
			"{\"x1\":%.6f,\"y1\":%.6f,\"x2\":%.6f,\"y2\":%.6f}",
			first ? "" : ",", det.class_id, json_escape(det.label).c_str(), score,
			pose.x1, pose.y1, pose.x2, pose.y2);
		out += item;
		append_keypoints_and_lines(&out, pose, threshold);
		out += "}";
		first = false;
	}
	out += "]}";
	return out;
}

static int run_pose_on_jpeg(rtmpose_t *rtmpose, const std::string &jpeg,
	const std::vector<UpstreamDet> &upstream, int frame_w, int frame_h, float threshold,
	std::vector<rtmpose_bbox_keypoint_t> *poses, std::vector<size_t> *pose_det_index,
	float *vp_time_us_out)
{
	int rval = EA_SUCCESS;
	char tmpl[] = "/tmp/cooper_rtmpose_XXXXXX.jpg";
	int fd = mkstemps(tmpl, 4);
	ea_tensor_t *decoded = NULL;
	ea_tensor_t *crop = NULL;
	float vp_time_us = 0.f;

	poses->clear();
	pose_det_index->clear();
	if (vp_time_us_out != NULL) {
		*vp_time_us_out = 0.f;
	}

	do {
		EA_R_ASSERT(fd >= 0);
		if (write(fd, jpeg.data(), jpeg.size()) != (ssize_t)jpeg.size()) {
			rval = EA_FAIL;
			break;
		}
		close(fd);
		fd = -1;

		decoded = ea_tensor_new_from_jpeg(tmpl);
		unlink(tmpl);
		EA_R_ASSERT(decoded != NULL);

		if (frame_w <= 0) {
			frame_w = (int)ea_tensor_shape(decoded)[EA_W];
		}
		if (frame_h <= 0) {
			frame_h = (int)ea_tensor_shape(decoded)[EA_H];
		}

		for (size_t i = 0; i < upstream.size() && (int)poses->size() < MAX_PERSONS; ++i) {
			const UpstreamDet &det = upstream[i];
			if (!is_person_det(det)) {
				continue;
			}

			rtmpose_bbox_keypoint_t person;
			memset(&person, 0, sizeof(person));
			person.x1 = det.x1;
			person.y1 = det.y1;
			person.x2 = det.x2;
			person.y2 = det.y2;
			person.bbox_score = det.score;

			ea_roi_t roi;
			roi.x = (int)(person.x1 * frame_w);
			roi.y = (int)(person.y1 * frame_h);
			roi.w = (int)((person.x2 - person.x1) * frame_w);
			roi.h = (int)((person.y2 - person.y1) * frame_h);
			if (roi.w < 2 || roi.h < 2) {
				continue;
			}
			adjust_person_roi(&roi, frame_w, frame_h);

			person.x1 = (float)roi.x / frame_w;
			person.x2 = (float)(roi.x + roi.w) / frame_w;
			person.y1 = (float)roi.y / frame_h;
			person.y2 = (float)(roi.y + roi.h) / frame_h;

			crop = new_rgb_crop_tensor(roi.h, roi.w);
			EA_R_ASSERT(crop != NULL);
			ea_tensor_t *src_arr[1] = {decoded};
			ea_tensor_t *dst_arr[1] = {crop};
			EA_R_OK(ea_crop_resize(src_arr, 1, dst_arr, 1, &roi, EA_TENSOR_COLOR_MODE_BGR, EA_VP));
			EA_R_OK(ea_cvt_color_resize(crop, rtmpose_input(rtmpose), EA_COLOR_BGR2RGB, EA_VP));
			EA_R_OK(rtmpose_vp_forward(rtmpose));
			vp_time_us += rtmpose_last_forward_vp_time_us(rtmpose);
			EA_R_OK(rtmpose_get_keypoint_data(rtmpose, &person));
			ea_tensor_free(crop);
			crop = NULL;

			poses->push_back(person);
			pose_det_index->push_back(i);
		}
	} while (0);

	if (vp_time_us_out != NULL) {
		*vp_time_us_out = vp_time_us;
	}

	if (fd >= 0) {
		close(fd);
		unlink(tmpl);
	}
	if (crop != NULL) {
		ea_tensor_free(crop);
	}
	if (decoded != NULL) {
		ea_tensor_free(decoded);
	}
	return rval;
}

static void inference_loop(const AppConfig &cfg, rtmpose_t *rtmpose)
{
	httplib::Client inf_client(cfg.upstream_inference_url.c_str());
	httplib::Client img_client(cfg.upstream_images_url.c_str());
	inf_client.set_connection_timeout(2, 0);
	inf_client.set_read_timeout(5, 0);
	img_client.set_connection_timeout(2, 0);
	img_client.set_read_timeout(5, 0);

	int64_t last_ts = -1;
	while (!g_stop) {
		auto inf_res = inf_client.Get("/inference/latest");
		if (!inf_res || inf_res->status != 200) {
			std::this_thread::sleep_for(std::chrono::milliseconds(100));
			continue;
		}

		int64_t ts_ms = -1;
		int frame_w = 0;
		int frame_h = 0;
		std::vector<UpstreamDet> upstream;
		if (!parse_upstream_json(inf_res->body, &ts_ms, &frame_w, &frame_h, &upstream)) {
			std::this_thread::sleep_for(std::chrono::milliseconds(50));
			continue;
		}
		if (ts_ms == last_ts) {
			std::this_thread::sleep_for(std::chrono::milliseconds(10));
			continue;
		}

		std::string img_path = "/images/by_timestamp?ts_ms=" + std::to_string(ts_ms);
		auto img_res = img_client.Get(img_path.c_str());
		if (!img_res || img_res->status != 200) {
			std::this_thread::sleep_for(std::chrono::milliseconds(50));
			continue;
		}

		std::vector<rtmpose_bbox_keypoint_t> poses;
		std::vector<size_t> pose_det_index;
		float vp_time_us = 0.f;
		if (run_pose_on_jpeg(rtmpose, img_res->body, upstream, frame_w, frame_h,
				cfg.rtmpose_threshold, &poses, &pose_det_index, &vp_time_us) == EA_SUCCESS) {
			std::string json = build_pose_json(ts_ms, frame_w, frame_h, vp_time_us, upstream,
				poses, pose_det_index, cfg.rtmpose_threshold);
			{
				std::lock_guard<std::mutex> lock(g_result.mu);
				g_result.json = std::move(json);
				g_result.ready = true;
			}
			last_ts = ts_ms;
		} else {
			EA_LOG_ERROR("rtmpose inference failed for timestamp_ms=%lld\n", (long long)ts_ms);
		}
	}
}

static std::string build_index_html(const AppConfig &cfg, const char *title)
{
	return std::string("<!DOCTYPE html>\n<html><head><meta charset=\"utf-8\"><title>") +
	       title + "</title></head>\n<body>\n<h1>" + title +
	       "</h1>\n<p>node_id: " + cfg.node_id + "</p>\n<ul>\n"
	       "  <li><a href=\"/health\">/health</a> — JSON status</li>\n"
	       "  <li><a href=\"/inference/latest\">/inference/latest</a> — latest JSON "
	       "(503 until first frame)</li>\n"
	       "</ul>\n</body></html>";
}

static void run_http_server(const AppConfig &cfg)
{
	httplib::Server svr;

	svr.Get("/", [&](const httplib::Request &, httplib::Response &res) {
		res.set_content(build_index_html(cfg, "RTMPose Inference"),
				"text/html; charset=utf-8");
	});

	svr.Get("/health", [&](const httplib::Request &, httplib::Response &res) {
		res.set_content(
			std::string("{\"status\":\"ok\",\"node_id\":\"") + cfg.node_id + "\"}",
			"application/json");
	});

	svr.Get("/inference/latest", [&](const httplib::Request &, httplib::Response &res) {
		std::lock_guard<std::mutex> lock(g_result.mu);
		if (!g_result.ready) {
			res.status = 503;
			res.set_content("No result yet", "text/plain");
			return;
		}
		res.set_content(g_result.json, "application/json");
	});

	fprintf(stderr, "[rtmpose_infer] listening on 0.0.0.0:%d node_id=%s\n",
		cfg.listen_port, cfg.node_id.c_str());
	svr.listen("0.0.0.0", cfg.listen_port);
}

static bool parse_args(int argc, char **argv, AppConfig *cfg)
{
	static struct option opts[] = {
		{"listen-port", required_argument, 0, 'p'},
		{"upstream-images-url", required_argument, 0, 'i'},
		{"upstream-inference-url", required_argument, 0, 'f'},
		{"model-path", required_argument, 0, 'm'},
		{"rtmpose-threshold", required_argument, 0, 't'},
		{"node-id", required_argument, 0, 'n'},
		{"log-level", required_argument, 0, 'L'},
		{0, 0, 0, 0},
	};
	int c = 0;
	while ((c = getopt_long(argc, argv, "p:i:f:m:t:n:L:", opts, NULL)) != -1) {
		switch (c) {
		case 'p': cfg->listen_port = std::atoi(optarg); break;
		case 'i': cfg->upstream_images_url = optarg; break;
		case 'f': cfg->upstream_inference_url = optarg; break;
		case 'm': cfg->model_path = optarg; break;
		case 't': cfg->rtmpose_threshold = (float)atof(optarg); break;
		case 'n': cfg->node_id = optarg; break;
		case 'L': cfg->log_level = std::atoi(optarg); break;
		default: return false;
		}
	}
	return !cfg->upstream_images_url.empty() && !cfg->upstream_inference_url.empty() &&
		!cfg->model_path.empty();
}

int main(int argc, char **argv)
{
	AppConfig cfg;
	rtmpose_t rtmpose;
	memset(&rtmpose, 0, sizeof(rtmpose));

	signal(SIGINT, on_signal);
	signal(SIGTERM, on_signal);

	if (!parse_args(argc, argv, &cfg)) {
		fprintf(stderr,
			"Usage: %s --upstream-images-url URL --upstream-inference-url URL "
			"--model-path PATH [--listen-port N] [--rtmpose-threshold F]\n",
			argv[0]);
		return 1;
	}

	EA_LOG_SET_LOCAL(cfg.log_level);
	install_node_identity(cfg);

	printf("[rtmpose] config: listen_port=%d\n", cfg.listen_port);
	printf("[rtmpose] config: upstream_images_url=%s\n", cfg.upstream_images_url.c_str());
	printf("[rtmpose] config: upstream_inference_url=%s\n", cfg.upstream_inference_url.c_str());
	printf("[rtmpose] config: model_path=%s\n", cfg.model_path.c_str());
	printf("[rtmpose] config: rtmpose_threshold=%.3f\n", cfg.rtmpose_threshold);
	printf("[rtmpose] config: node_id=%s\n", cfg.node_id.c_str());

	if (ea_env_open(EA_ENV_ENABLE_VPROC | EA_ENV_ENABLE_CAVALRY | EA_ENV_ENABLE_NNCTRL) !=
		EA_SUCCESS) {
		fprintf(stderr, "ea_env_open failed\n");
		return 1;
	}
	ea_utils_env_callbacks_register();

	if (rtmpose_init(&rtmpose, cfg.model_path.c_str(), cfg.rtmpose_threshold,
			cfg.log_level) != EA_SUCCESS) {
		fprintf(stderr, "rtmpose_init failed\n");
		ea_env_close();
		return 1;
	}

	std::thread infer_thread(inference_loop, cfg, &rtmpose);
	run_http_server(cfg);

	g_stop = true;
	infer_thread.join();
	rtmpose_deinit(&rtmpose);
	ea_env_close();
	return 0;
}
