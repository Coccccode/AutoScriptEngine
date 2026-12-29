#include "TrajectoryModel.hpp"
#include "OnnxRuntime.hpp"
#include "ase/Random.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <stdexcept>
#define ORT_API_MANUAL_INIT
#include <onnxruntime/onnxruntime_cxx_api.h>

namespace ase
{
namespace
{
constexpr int samples = 40;
using Trace = std::array<cv::Point2d, samples>;

class CursorModel
{
	Ort::Env env{ORT_LOGGING_LEVEL_WARNING, "ase-trajectory"};
	Ort::Session session{nullptr};

public:
	CursorModel()
	{
		Ort::SessionOptions options;
		options.SetIntraOpNumThreads(1);
		options.SetInterOpNumThreads(1);
		const auto file = onnx::moduleDirectory() / "third_party" / "cursor" / "model.onnx";
		session = Ort::Session(env, file.c_str(), options);
	}

	Trace predict(cv::Point2d direction)
	{
		// Express the gesture on a translated unit canvas. Absolute screen coordinates
		// otherwise magnify prediction errors for short moves far from the origin.
		cv::Point2d a(Random::rangeDouble(0.1, 0.6) - std::min(0.0, direction.x),
			Random::rangeDouble(0.1, 0.6) - std::min(0.0, direction.y));
		const auto b = a + direction;
		const double scale = 1.5 * std::max({a.x, a.y, b.x, b.y});
		float input[] = {float(a.x / scale), float(a.y / scale), float(b.x / scale), float(b.y / scale)};
		const int64_t shape[] = {1, 2, 2};
		auto memory = Ort::MemoryInfo::CreateCpu(OrtArenaAllocator, OrtMemTypeDefault);
		auto tensor = Ort::Value::CreateTensor<float>(memory, input, 4, shape, 3);
		const char* in = "lstm_input";
		const char* out = "reshape";
		auto outputs = session.Run(Ort::RunOptions{nullptr}, &in, &tensor, 1, &out, 1);
		const auto info = outputs.front().GetTensorTypeAndShapeInfo();
		if (info.GetElementType() != ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT ||
			info.GetShape() != std::vector<int64_t>{1, samples, 2})
			throw std::runtime_error("Unexpected trajectory output");
		const float* values = outputs.front().GetTensorData<float>();
		Trace trace;
		for (int i = 0; i < samples; ++i)
		{
			trace[i] = cv::Point2d(values[2 * i], values[2 * i + 1]);
			if (!(cv::norm(trace[i]) < 2.0)) throw std::runtime_error("Invalid trajectory prediction");
		}
		return trace;
	}
};
} // namespace

std::vector<cv::Point> predictTrajectory(cv::Point start, cv::Point end, int steps, int curvePercent)
{
	onnx::initialize();
	static CursorModel model;
	const cv::Point2d delta(end - start);
	const auto trace = model.predict(delta / cv::norm(delta));
	const auto axis = trace.back() - trace.front();
	const double length2 = axis.dot(axis);
	if (length2 < 0.01 || axis.dot(delta) <= 0) throw std::runtime_error("Degenerate trajectory");
	const cv::Point2d normal(-delta.y, delta.x);
	const double limit = curvePercent / 100.0;
	double progress = 0;
	std::vector<cv::Point> points;
	points.reserve(steps + 1);
	points.push_back(start);
	// Rebase both predicted endpoints onto the requested line and keep time spacing.
	for (int i = 1; i < steps; ++i)
	{
		const double t = double(i) * (samples - 1) / steps;
		const int k = static_cast<int>(t);
		const auto p = trace[k] + (trace[k + 1] - trace[k]) * (t - k) - trace.front();
		progress = std::clamp(p.dot(axis) / length2, progress, 1.0);
		const double bend = std::clamp(axis.cross(p) / length2, -limit, limit);
		points.emplace_back(cv::Point2d(start) + delta * progress + normal * bend);
	}
	points.push_back(end);
	return points;
}
} // namespace ase
