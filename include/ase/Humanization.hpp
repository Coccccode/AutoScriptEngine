#pragma once

#include <nlohmann/json.hpp>
#include <opencv2/core.hpp>
#include <chrono>
#include <string>
#include <vector>

namespace ase
{

struct DelayRange
{
	int low;
	int high;
	int sample() const;
};

// Immutable per-device settings. Coordinate and delay samples are per gesture.
struct Humanization
{
	int maxOffsetPx = 4;
	DelayRange pauseMs{50, 140};
	DelayRange doubleGapMs{80, 180};
	DelayRange holdMs{30, 80};
	DelayRange typingMs{12, 35};
	int durationPercent = 10;
	int curvePercent = 8;
	std::string trajectory = "onnx";
	bool moveBeforeClick = false;

	static Humanization fromJson(const nlohmann::json& json);
	nlohmann::json toJson() const;
	cv::Point landing(cv::Point target, cv::Rect bounds, cv::Size screen) const;
	int duration(int ms, bool longPress) const;
};

struct MotionPlan
{
	std::vector<cv::Point> path;
	std::vector<double> timeFractions; // Cumulative, 0 to 1. Aligned with path.
	std::string trajectory;
	double predictedMs = 0;

	std::chrono::microseconds offset(std::size_t index, int durationMs) const;
};

MotionPlan planSwipe(cv::Point start, cv::Point end, cv::Size screen,
	int steps, const Humanization* profile);

// A null profile selects uniform linear motion. Both endpoints are included.
std::vector<cv::Point> swipePath(cv::Point start, cv::Point end, cv::Size screen,
	int steps, const Humanization* profile, std::string* used = nullptr);

} // namespace ase
