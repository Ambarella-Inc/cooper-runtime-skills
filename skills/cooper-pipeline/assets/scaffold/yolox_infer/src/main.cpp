#include <eazyai.h>

#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cstdint>
#include <getopt.h>
#include <signal.h>
#include <sys/prctl.h>
#include <unistd.h>
#include <condition_variable>
#include <mutex>
#include <string>
#include <thread>

#include "httplib.h"
#include "infer_stats.h"
#include "jpeg_to_tensor.h"

extern "C" {
#include "yolox_stage.h"
}

EA_LOG_DECLARE_LOCAL(EA_LOG_LEVEL_NOTICE);

struct AppConfig {
	int listen_port = 9001;
	int log_level = EA_LOG_LEVEL_NOTICE;
	std::string upstream_images_url;
	std::string model_path;
	std::string lua_path;
	std::string label_path;
	std::string node_id = "yolox";
};

struct LatestResult {
	std::mutex mu;
	std::condition_variable cv;
	std::string json;
	bool ready = false;
	uint64_t publish_seq = 0;
};

static constexpr int LONG_POLL_TIMEOUT_SEC = 10;
static constexpr int CLIENT_READ_TIMEOUT_SEC = 15;

static std::atomic<bool> g_stop{false};
static LatestResult g_result;
static InferStats g_stats;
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

static std::string build_inference_json(yolox_stage_t *stage, int64_t timestamp_ms,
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
		const char *label = yolox_stage_label(stage, dets[i].id);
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

static int run_inference_on_jpeg(yolox_stage_t *stage, const std::string &jpeg,
	int64_t timestamp_ms)
{
	int rval = EA_SUCCESS;
	ea_tensor_t *decoded = NULL;
	ea_postproc_detection_bbox_t dets[YOLOX_MAX_DETECTIONS];
	uint32_t valid_num = 0;
	int frame_w = 0;
	int frame_h = 0;
	std::string json;

	do {
		const auto decode_start = std::chrono::steady_clock::now();
		decoded = cooper_jpeg_bytes_to_bgr_tensor(
			reinterpret_cast<const uint8_t *>(jpeg.data()), jpeg.size());
		const float jpeg_to_tensor_us = std::chrono::duration<float, std::micro>(
			std::chrono::steady_clock::now() - decode_start).count();
		EA_R_ASSERT(decoded != NULL);

		frame_w = (int)ea_tensor_shape(decoded)[EA_W];
		frame_h = (int)ea_tensor_shape(decoded)[EA_H];

		EA_R_OK(ea_cvt_color_resize(decoded, yolox_stage_input(stage),
			EA_COLOR_RGB2BGR, EA_VP));
		EA_R_OK(yolox_stage_forward(stage));
		EA_R_OK(yolox_stage_get_detections(stage, dets, &valid_num, YOLOX_MAX_DETECTIONS));

		json = build_inference_json(stage, timestamp_ms, frame_w, frame_h, dets, valid_num,
			yolox_stage_last_vp_time_us(stage));
		const float vp_time_us = yolox_stage_last_vp_time_us(stage);
		g_stats.on_infer(vp_time_us, jpeg_to_tensor_us);
		{
			std::lock_guard<std::mutex> lock(g_result.mu);
			g_result.json = std::move(json);
			g_result.publish_seq++;
			g_result.ready = true;
			g_result.cv.notify_all();
		}
	} while (0);

	if (decoded != NULL) {
		ea_tensor_free(decoded);
	}
	return rval;
}

static bool parse_publish_seq_header(const httplib::Response &res, uint64_t *seq_out)
{
	if (seq_out == NULL || !res.has_header("X-Publish-Seq")) {
		return false;
	}
	char *end = NULL;
	unsigned long long seq = std::strtoull(
		res.get_header_value("X-Publish-Seq").c_str(), &end, 10);
	if (end == NULL || *end != '\0' || seq == 0) {
		return false;
	}
	*seq_out = (uint64_t)seq;
	return true;
}

static bool parse_timestamp_ms_header(const httplib::Response &res, int64_t *ts_out)
{
	if (ts_out == NULL || !res.has_header("X-Timestamp-Ms")) {
		return false;
	}
	*ts_out = std::atoll(res.get_header_value("X-Timestamp-Ms").c_str());
	return *ts_out > 0;
}

static uint64_t parse_since_seq_param(const httplib::Request &req)
{
	if (!req.has_param("since_seq")) {
		return 0;
	}
	const std::string &v = req.get_param_value("since_seq");
	if (v.empty()) {
		return 0;
	}
	char *end = NULL;
	unsigned long long n = std::strtoull(v.c_str(), &end, 10);
	if (end == NULL || *end != '\0') {
		return 0;
	}
	return (uint64_t)n;
}

static void inference_loop(const AppConfig &cfg, yolox_stage_t *stage)
{
	httplib::Client client(cfg.upstream_images_url.c_str());
	client.set_connection_timeout(2, 0);
	client.set_read_timeout(CLIENT_READ_TIMEOUT_SEC, 0);

	uint64_t last_seq = 0;
	while (!g_stop) {
		std::string path = "/images/latest?since_seq=" + std::to_string(last_seq);
		auto res = client.Get(path.c_str());
		if (!res) {
			std::this_thread::sleep_for(std::chrono::milliseconds(100));
			continue;
		}
		if (res->status == 503) {
			std::this_thread::sleep_for(std::chrono::milliseconds(100));
			continue;
		}
		if (res->status == 204) {
			continue;
		}
		if (res->status != 200) {
			std::this_thread::sleep_for(std::chrono::milliseconds(10));
			continue;
		}

		uint64_t seq = 0;
		int64_t ts_ms = 0;
		if (!parse_publish_seq_header(*res, &seq) ||
		    !parse_timestamp_ms_header(*res, &ts_ms)) {
			continue;
		}

		if (run_inference_on_jpeg(stage, res->body, ts_ms) == EA_SUCCESS) {
			last_seq = seq;
		} else {
			EA_LOG_ERROR("inference failed for timestamp_ms=%lld\n", (long long)ts_ms);
		}
	}
}

static std::string build_index_html(const AppConfig &cfg, const char *title,
				    uint64_t publish_seq)
{
	const std::string seq_s = std::to_string(publish_seq);
	return std::string(R"HTML(<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>)HTML") +
	       title + R"HTML(</title>
  <style>
    body { margin: 0; background: #111; color: #ccc; font-family: sans-serif; padding: 12px; }
    h1 { font-size: 20px; margin: 0 0 8px; }
    .meta { color: #999; margin-bottom: 12px; }
    #stats { font-size: 14px; line-height: 1.6; margin-bottom: 16px; }
    #stats dt { color: #888; display: inline; }
    #stats dd { display: inline; margin: 0 16px 0 4px; color: #ddd; }
    ul { padding-left: 18px; }
    a { color: #8cf; }
    code { color: #ddd; }
  </style>
</head>
<body>
  <h1>)HTML" +
	       title + R"HTML(</h1>
  <p class="meta">node_id: )HTML" + cfg.node_id +
	       R"HTML(</p>
  <dl id="stats">
    <dt>Infer FPS</dt><dd id="infer-fps">—</dd>
    <dt>CVflow</dt><dd id="cvflow">—</dd>
  </dl>
  <div>REST API</div>
  <ul>
    <li><a href="/health">/health</a> — JSON status</li>
    <li><a href="/stats">/stats</a> — live metrics JSON</li>
    <li><a href="/inference/latest">/inference/latest</a> — latest JSON snapshot</li>
    <li><a href="/inference/latest?since_seq=)HTML" +
	       seq_s + R"HTML(">/inference/latest?since_seq=)HTML" + seq_s +
	       R"HTML(</a> — long-poll JSON</li>
  </ul>
  <script>
    function formatFps(v) { return v > 0 ? v.toFixed(1) : "—"; }
    function formatCvflow(us) {
      if (!(us > 0)) return "—";
      return (us / 1000.0).toFixed(3) + " ms";
    }
    async function refreshStats() {
      try {
        const r = await fetch("/stats", { cache: "no-store" });
        if (!r.ok) return;
        const s = await r.json();
        document.getElementById("infer-fps").textContent = formatFps(s.infer_fps);
        document.getElementById("cvflow").textContent = formatCvflow(s.vp_time_us);
      } catch (e) { /* ignore */ }
      finally { setTimeout(refreshStats, 500); }
    }
    refreshStats();
  </script>
</body>
</html>)HTML";
}

static void run_http_server(const AppConfig &cfg)
{
	httplib::Server svr;

	svr.Get("/", [&](const httplib::Request &, httplib::Response &res) {
		uint64_t seq = 0;
		{
			std::lock_guard<std::mutex> lock(g_result.mu);
			if (g_result.ready) {
				seq = g_result.publish_seq;
			}
		}
		res.set_content(build_index_html(cfg, "YOLOX Inference", seq),
				"text/html; charset=utf-8");
	});

	svr.Get("/health", [&](const httplib::Request &, httplib::Response &res) {
		res.set_content(
			std::string("{\"status\":\"ok\",\"node_id\":\"") + cfg.node_id + "\"}",
			"application/json");
	});

	svr.Get("/stats", [&](const httplib::Request &, httplib::Response &res) {
		std::lock_guard<std::mutex> lock(g_result.mu);
		res.set_content(g_stats.to_json(g_result.publish_seq, g_result.ready),
				"application/json");
	});

	svr.Get("/inference/latest", [&](const httplib::Request &req, httplib::Response &res) {
		std::unique_lock<std::mutex> lock(g_result.mu);
		if (!g_result.ready) {
			res.status = 503;
			res.set_content("No result yet", "text/plain");
			return;
		}
		if (!req.has_param("since_seq")) {
			res.set_header("X-Publish-Seq", std::to_string(g_result.publish_seq));
			res.set_content(g_result.json, "application/json");
			return;
		}

		const uint64_t since_seq = parse_since_seq_param(req);
		if (g_result.publish_seq <= since_seq) {
			g_result.cv.wait_for(lock, std::chrono::seconds(LONG_POLL_TIMEOUT_SEC),
				[&] { return g_result.publish_seq > since_seq; });
		}
		if (g_result.publish_seq <= since_seq) {
			res.status = 204;
			return;
		}
		res.set_header("X-Publish-Seq", std::to_string(g_result.publish_seq));
		res.set_content(g_result.json, "application/json");
	});

	fprintf(stderr, "[yolox_infer] listening on 0.0.0.0:%d node_id=%s\n",
		cfg.listen_port, cfg.node_id.c_str());
	svr.listen("0.0.0.0", cfg.listen_port);
}

int main(int argc, char **argv)
{
	AppConfig cfg;
	yolox_stage_t stage;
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

	if (yolox_stage_init(&stage, cfg.model_path.c_str(), cfg.lua_path.c_str(),
			cfg.label_path.c_str(), cfg.log_level) != EA_SUCCESS) {
		fprintf(stderr, "yolox_stage_init failed\n");
		ea_env_close();
		return 1;
	}

	std::thread infer_thread(inference_loop, cfg, &stage);
	run_http_server(cfg);

	g_stop = true;
	infer_thread.join();
	yolox_stage_deinit(&stage);
	ea_env_close();
	return 0;
}
