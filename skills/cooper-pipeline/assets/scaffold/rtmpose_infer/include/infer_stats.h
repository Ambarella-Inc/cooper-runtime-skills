#ifndef COOPER_INFER_STATS_H
#define COOPER_INFER_STATS_H

#include <chrono>
#include <cstdint>
#include <cstdio>
#include <deque>
#include <mutex>
#include <string>

class FpsRolling {
public:
	explicit FpsRolling(double window_s = 5.0) : window_s_(window_s) {}

	void tick()
	{
		std::lock_guard<std::mutex> lock(mu_);
		const auto now = std::chrono::steady_clock::now();
		ticks_.push_back(now);
		const auto cutoff = now - std::chrono::duration_cast<
			std::chrono::steady_clock::duration>(
			std::chrono::duration<double>(window_s_));
		while (!ticks_.empty() && ticks_.front() < cutoff) {
			ticks_.pop_front();
		}
	}

	double rate() const
	{
		std::lock_guard<std::mutex> lock(mu_);
		if (ticks_.size() < 2) {
			return 0.0;
		}
		const double span = std::chrono::duration<double>(
			ticks_.back() - ticks_.front()).count();
		if (span <= 0.0) {
			return static_cast<double>(ticks_.size());
		}
		return (static_cast<double>(ticks_.size()) - 1.0) / span;
	}

private:
	double window_s_;
	mutable std::mutex mu_;
	std::deque<std::chrono::steady_clock::time_point> ticks_;
};

struct InferStats {
	FpsRolling infer_fps;
	mutable std::mutex mu;
	float last_vp_time_us = 0.f;
	float last_jpeg_to_tensor_us = 0.f;

	void on_infer(float vp_time_us, float jpeg_to_tensor_us)
	{
		infer_fps.tick();
		std::lock_guard<std::mutex> lock(mu);
		last_vp_time_us = vp_time_us;
		last_jpeg_to_tensor_us = jpeg_to_tensor_us;
	}

	std::string to_json(uint64_t publish_seq, bool ready) const
	{
		float vp = 0.f;
		float jpeg_to_tensor = 0.f;
		{
			std::lock_guard<std::mutex> lock(mu);
			vp = last_vp_time_us;
			jpeg_to_tensor = last_jpeg_to_tensor_us;
		}
		char buf[320];
		snprintf(buf, sizeof(buf),
			"{\"infer_fps\":%.2f,\"jpeg_to_tensor_us\":%.3f,"
			"\"vp_time_us\":%.3f,\"publish_seq\":%llu,\"ready\":%s}",
			infer_fps.rate(), jpeg_to_tensor, vp,
			(unsigned long long)publish_seq, ready ? "true" : "false");
		return std::string(buf);
	}
};

#endif
