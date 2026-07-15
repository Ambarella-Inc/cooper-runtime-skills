#include <eazyai.h>

#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <getopt.h>
#include <signal.h>
#include <sys/prctl.h>
#include <unistd.h>
#include <mutex>
#include <string>
#include <thread>

#include "httplib.h"

extern "C" {
#include "rtmdet_stage.h"
}

EA_LOG_DECLARE_LOCAL(EA_LOG_LEVEL_NOTICE);

struct AppConfig {
	int listen_port = 9001;
	int log_level = EA_LOG_LEVEL_NOTICE;
	std::string upstream_images_url;
	std::string model_path;
	std::string lua_path;
	std::string label_path;
	std::string node_id = "rtmdet";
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

static void print_config(const AppConfig &cfg)
{
	printf("[inference] config: listen_port=%d\n", cfg.listen_port);
	printf("[inference] config: upstream_images_url=%s\n", cfg.upstream_images_url.c_str());
	printf("[inference] config: model_path=%s\n", cfg.model_path.c_str());
	printf("[inference] config: lua_file=%s\n", cfg.lua_path.c_str());
	printf("[inference] config: label_file=%s\n", cfg.label_path.c_str());
	printf("[inference] config: node_id=%s\n", cfg.node_id.c_str());
	printf("[inference] config: log_level=%d\n", cfg.log_level);
	fflush(stdout);
}

static bool parse_args(int argc, char **argv, AppConfig *cfg)
{
	static struct option opts[] = {
		{"listen-port", required_argument, 0, 'p'},
		{"upstream-images-url", required_argument, 0, 'u'},
		{"model-path", required_argument, 0, 'm'},
		{"lua-file", required_argument, 0, 'l'},
		{"label-file", required_argument, 0, 'b'},
		{"node-id", required_argument, 0, 'n'},
		{"log-level", required_argument, 0, 'L'},
		{0, 0, 0, 0},
	};
	int c = 0;
	while ((c = getopt_long(argc, argv, "p:u:m:l:b:n:L:", opts, NULL)) != -1) {
		switch (c) {
		case 'p': cfg->listen_port = std::atoi(optarg); break;
		case 'u': cfg->upstream_images_url = optarg; break;
		case 'm': cfg->model_path = optarg; break;
		case 'l': cfg->lua_path = optarg; break;
		case 'b': cfg->label_path = optarg; break;
		case 'n': cfg->node_id = optarg; break;
		case 'L': cfg->log_level = std::atoi(optarg); break;
		default: return false;
		}
	}
	return !cfg->upstream_images_url.empty() && !cfg->model_path.empty() &&
		!cfg->lua_path.empty() && !cfg->label_path.empty();
}

static std::string json_escape(const char *s)
{
	std::string out;
	if (s == NULL) {
		return "unknown";
	}
	for (const char *p = s; *p != '\0'; ++p) {
		if (*p == '"' || *p == '\\') {
			out += '\\';
		}
		out += *p;
	}
	return out;
}

static std::string build_inference_json(rtmdet_stage_t *stage, int64_t timestamp_ms,
	int frame_w, int frame_h, ea_postproc_detection_bbox_t *dets, uint32_t valid_num,
	float vp_time_us)
{
	std::string out;
	char hdr[320];
	snprintf(hdr, sizeof(hdr),
		"{\"timestamp_ms\":%lld,\"frame_width\":%d,\"frame_height\":%d,"
		"\"vp_time_us\":%.3f,\"detections\":[",
		(long long)timestamp_ms, frame_w, frame_h, vp_time_us);
	out += hdr;
	for (uint32_t i = 0; i < valid_num; ++i) {
		const char *label = rtmdet_stage_label(stage, dets[i].id);
		std::string label_esc = json_escape(label);
		char item[768];
		snprintf(item, sizeof(item),
			"%s{\"class_id\":%d,\"label\":\"%s\",\"score\":%.6f,\"bounding_box_2d\":"
			"{\"x1\":%.6f,\"y1\":%.6f,\"x2\":%.6f,\"y2\":%.6f}}",
			i ? "," : "", dets[i].id, label_esc.c_str(), dets[i].score,
			dets[i].box.x_start, dets[i].box.y_start,
			dets[i].box.x_end, dets[i].box.y_end);
		out += item;
	}
	out += "]}";
	return out;
}

static int run_inference_on_jpeg(rtmdet_stage_t *stage, const std::string &jpeg,
	int64_t timestamp_ms)
{
	int rval = EA_SUCCESS;
	char tmpl[] = "/tmp/cooper_rtmdet_XXXXXX.jpg";
	int fd = mkstemps(tmpl, 4);
	ea_tensor_t *decoded = NULL;
	ea_postproc_detection_bbox_t dets[RTMDET_MAX_DETECTIONS];
	uint32_t valid_num = 0;
	int frame_w = 0;
	int frame_h = 0;
	std::string json;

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

		frame_w = (int)ea_tensor_shape(decoded)[EA_W];
		frame_h = (int)ea_tensor_shape(decoded)[EA_H];

		EA_R_OK(ea_cvt_color_resize(decoded, rtmdet_stage_input(stage),
			EA_COLOR_RGB2BGR, EA_VP));
		EA_R_OK(rtmdet_stage_forward(stage));
		EA_R_OK(rtmdet_stage_get_detections(stage, dets, &valid_num, RTMDET_MAX_DETECTIONS));

		json = build_inference_json(stage, timestamp_ms, frame_w, frame_h, dets, valid_num,
			rtmdet_stage_last_vp_time_us(stage));
		{
			std::lock_guard<std::mutex> lock(g_result.mu);
			g_result.json = std::move(json);
			g_result.ready = true;
		}
	} while (0);

	if (fd >= 0) {
		close(fd);
		unlink(tmpl);
	}
	if (decoded != NULL) {
		ea_tensor_free(decoded);
	}
	return rval;
}

static void inference_loop(const AppConfig &cfg, rtmdet_stage_t *stage)
{
	httplib::Client client(cfg.upstream_images_url.c_str());
	client.set_connection_timeout(2, 0);
	client.set_read_timeout(5, 0);

	int64_t last_ts = -1;
	while (!g_stop) {
		auto res = client.Get("/images/latest");
		if (!res || res->status != 200) {
			std::this_thread::sleep_for(std::chrono::milliseconds(100));
			continue;
		}

		int64_t ts_ms = 0;
		if (res->has_header("X-Timestamp-Ms")) {
			ts_ms = std::atoll(res->get_header_value("X-Timestamp-Ms").c_str());
		}
		if (ts_ms == last_ts) {
			std::this_thread::sleep_for(std::chrono::milliseconds(10));
			continue;
		}

		if (run_inference_on_jpeg(stage, res->body, ts_ms) == EA_SUCCESS) {
			last_ts = ts_ms;
		} else {
			EA_LOG_ERROR("inference failed for timestamp_ms=%lld\n", (long long)ts_ms);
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
		res.set_content(build_index_html(cfg, "RTMDet Inference"),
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

	fprintf(stderr, "[rtmdet_infer] listening on 0.0.0.0:%d node_id=%s\n",
		cfg.listen_port, cfg.node_id.c_str());
	svr.listen("0.0.0.0", cfg.listen_port);
}

int main(int argc, char **argv)
{
	AppConfig cfg;
	rtmdet_stage_t stage;
	memset(&stage, 0, sizeof(stage));

	signal(SIGINT, on_signal);
	signal(SIGTERM, on_signal);

	if (!parse_args(argc, argv, &cfg)) {
		fprintf(stderr,
			"Usage: %s --upstream-images-url URL --model-path PATH "
			"--lua-file PATH --label-file PATH [--listen-port N]\n",
			argv[0]);
		return 1;
	}

	EA_LOG_SET_LOCAL(cfg.log_level);
	print_config(cfg);
	install_node_identity(cfg);

	if (ea_env_open(EA_ENV_ENABLE_VPROC | EA_ENV_ENABLE_CAVALRY | EA_ENV_ENABLE_NNCTRL) !=
		EA_SUCCESS) {
		fprintf(stderr, "ea_env_open failed\n");
		return 1;
	}
	ea_utils_env_callbacks_register();

	if (rtmdet_stage_init(&stage, cfg.model_path.c_str(), cfg.lua_path.c_str(),
			cfg.label_path.c_str(), cfg.log_level) != EA_SUCCESS) {
		fprintf(stderr, "rtmdet_stage_init failed\n");
		ea_env_close();
		return 1;
	}

	std::thread infer_thread(inference_loop, cfg, &stage);
	run_http_server(cfg);

	g_stop = true;
	infer_thread.join();
	rtmdet_stage_deinit(&stage);
	ea_env_close();
	return 0;
}
