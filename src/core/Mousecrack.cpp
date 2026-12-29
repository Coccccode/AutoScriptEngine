#include "TrajectoryModel.hpp"
#include "OnnxRuntime.hpp"
#include "ase/Humanization.hpp"
#include "ase/Random.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <limits>
#include <stdexcept>
#define ORT_API_MANUAL_INIT
#include <onnxruntime/onnxruntime_cxx_api.h>

namespace ase
{
namespace
{
struct Sample
{
	cv::Point2d position;
	double elapsed;
};

// Mousecrack Standard predicts five mixture logits followed by five sets of
// (mean dx, dy, dt, inverse-softplus scale dx, dy, dt). See third_party/cursor/mousecrack.
std::array<double, 3> sampleStep(const std::array<float, 35>& params)
{
	for (float v : params)
		if (!std::isfinite(v)) throw std::runtime_error("Invalid Mousecrack output");
	int component = 0;
	double best = -std::numeric_limits<double>::infinity();
	for (int i = 0; i < 5; ++i)
	{
		const double u = std::max(1e-15, Random::rangeDouble(0, 1));
		const double score = params[i] - std::log(-std::log(u));
		if (score > best)
		{
			best = score;
			component = i;
		}
	}
	std::array<double, 3> sample;
	for (int i = 0; i < 3; ++i)
	{
		const int index = 5 + 6 * component + i;
		const double v = params[index + 3];
		const double sigma = std::max(0.0, v) + std::log1p(std::exp(-std::abs(v)));
		sample[i] = params[index] + sigma * Random::standardNormal();
	}
	if (sample[2] <= 0) sample[2] = 2.0;
	return sample;
}

class Mousecrack
{
	Ort::Env env{ORT_LOGGING_LEVEL_WARNING, "ase-mousecrack"};
	Ort::Session session{nullptr};

public:
	Mousecrack()
	{
		Ort::SessionOptions options;
		options.SetIntraOpNumThreads(1);
		options.SetInterOpNumThreads(1);
		const auto file = onnx::moduleDirectory() / "third_party" / "cursor" / "mousecrack" / "step.onnx";
		session = Ort::Session(env, file.c_str(), options);
	}

	std::vector<Sample> generate(cv::Point2d goal)
	{
		// Only the read-only session is shared. Each gesture starts with zero LSTM state.
		std::array<float, 5> features{};
		std::array<float, 512> state{}, next{};
		std::array<float, 35> params{};
		auto memory = Ort::MemoryInfo::CreateCpu(OrtArenaAllocator, OrtMemTypeDefault);
		auto tensor = [&](auto& buffer, int64_t rows) {
			const int64_t shape[] = {rows, static_cast<int64_t>(buffer.size()) / rows};
			return Ort::Value::CreateTensor<float>(memory, buffer.data(), buffer.size(), shape, 2);
		};
		Ort::Value inputs[] = {tensor(features, 1), tensor(state, 4)};
		Ort::Value outputs[] = {tensor(params, 1), tensor(next, 4)};
		const char* in[] = {"input", "state"};
		const char* out[] = {"dense", "next_state"};
		std::vector<Sample> raw{{{0, 0}, 0}};
		raw.reserve(128);
		double dt = 2;
		for (int step = 0; step < 500; ++step)
		{
			const auto remaining = goal - raw.back().position;
			if (cv::norm(remaining) < 3.0) break;
			features[3] = float(remaining.x);
			features[4] = float(remaining.y);
			session.Run(Ort::RunOptions{nullptr}, in, inputs, 2, out, outputs, 2);
			state = next;
			const auto sample = sampleStep(params);
			dt = sample[2];
			const auto position = raw.back().position + cv::Point2d(sample[0], sample[1]);
			if (!(cv::norm(position - goal) < 2500 && dt < 10000))
				throw std::runtime_error("Divergent Mousecrack prediction");
			raw.push_back({position, raw.back().elapsed + dt});
			std::copy(sample.begin(), sample.end(), features.begin());
		}
		if (cv::norm(goal - raw.back().position) >= 3.0) return {};
		raw.push_back({goal, raw.back().elapsed + dt});
		return raw;
	}
};
} // namespace

MotionPlan predictMousecrack(cv::Point start, cv::Point end, int steps, int curvePercent)
{
	onnx::initialize();
	static Mousecrack model;
	const cv::Point2d delta(end - start);
	const cv::Point2d normal(-delta.y, delta.x);
	// Keep very large, multi-monitor gestures in the model's pixel range.
	const auto goal = delta / std::max(1.0, cv::norm(delta) / 1000.0);
	auto raw = model.generate(goal);
	if (raw.empty()) raw = model.generate(goal);
	if (raw.empty()) throw std::runtime_error("Mousecrack did not reach target");

	const int last = static_cast<int>(raw.size()) - 1;
	auto smooth = [&](int index) {
		if (index == 0 || index == last || last < 6) return raw[index].position;
		const int a = std::max(0, index - 3), b = std::min(last, index + 3);
		cv::Point2d sum;
		for (int j = a; j <= b; ++j) sum += raw[j].position;
		return sum / (b - a + 1);
	};
	MotionPlan plan;
	plan.trajectory = "mousecrack";
	plan.predictedMs = raw.back().elapsed;
	plan.path.reserve(steps + 1);
	plan.timeFractions.reserve(steps + 1);
	plan.path.push_back(start);
	plan.timeFractions.push_back(0);
	const double limit = curvePercent / 100.0;
	const double length2 = goal.dot(goal);
	for (int i = 1; i < steps; ++i)
	{
		// Resample space and elapsed time together, preserving variable intervals.
		const double t = double(i) * last / steps;
		const int k = static_cast<int>(t);
		const auto pos = smooth(k) * (k + 1 - t) + smooth(k + 1) * (t - k);
		const double along = std::clamp(pos.dot(goal) / length2, 0.0, 1.0);
		const double bend = std::clamp(goal.cross(pos) / length2, -limit, limit);
		plan.path.emplace_back(cv::Point2d(start) + delta * along + normal * bend);
		const double ms = raw[k].elapsed + (raw[k + 1].elapsed - raw[k].elapsed) * (t - k);
		plan.timeFractions.push_back(ms / plan.predictedMs);
	}
	plan.path.push_back(end);
	plan.timeFractions.push_back(1);
	return plan;
}
} // namespace ase
