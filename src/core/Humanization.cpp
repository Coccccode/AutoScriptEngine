#include "ase/Humanization.hpp"
#include "ase/Random.hpp"
#include "TrajectoryModel.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <iostream>
#include <mutex>
#include <stdexcept>
#include <nlohmann/json.hpp>

namespace ase
{
using Json = nlohmann::json;

int DelayRange::sample() const
{
	return Random::rangeInt(low, high);
}

Humanization Humanization::fromJson(const Json& json)
{
	if (!json.is_object()) throw std::invalid_argument("humanization must be an object");
	auto number = [](const Json& value, const std::string& key, int low, int high) {
		if (!value.is_number_integer() || value < low || value > high)
			throw std::invalid_argument("Invalid humanization." + key);
		return value.get<int>();
	};
	auto range = [&](const std::string& key, DelayRange& dest, int low, int high) {
		if (!json.contains(key)) return;
		const auto& pair = json.at(key);
		if (!pair.is_array() || pair.size() != 2)
			throw std::invalid_argument("Expected [min,max] for humanization." + key);
		dest.low = number(pair.at(0), key, low, high);
		dest.high = number(pair.at(1), key, dest.low, high);
	};
	Humanization p;
	if (json.contains("moveBeforeClick") && !json.at("moveBeforeClick").is_boolean())
		throw std::invalid_argument("Invalid humanization.moveBeforeClick");
	p.moveBeforeClick = json.value("moveBeforeClick", false);
	if (json.contains("trajectory"))
	{
		const auto& mode = json.at("trajectory");
		if (mode != "onnx" && mode != "mousecrack" && mode != "bezier")
			throw std::invalid_argument("Invalid humanization.trajectory");
		p.trajectory = mode.get<std::string>();
	}
	if (json.contains("maxOffsetPx")) p.maxOffsetPx = number(json.at("maxOffsetPx"), "maxOffsetPx", 0, 64);
	if (json.contains("durationPercent")) p.durationPercent = number(json.at("durationPercent"), "durationPercent", 0, 40);
	if (json.contains("curvePercent")) p.curvePercent = number(json.at("curvePercent"), "curvePercent", 0, 20);
	range("pauseMs", p.pauseMs, 0, 3000);
	range("doubleGapMs", p.doubleGapMs, 20, 300);
	range("holdMs", p.holdMs, 10, 150);
	range("typingMs", p.typingMs, 0, 300);
	return p;
}

Json Humanization::toJson() const
{
	return {{"moveBeforeClick", moveBeforeClick}, {"trajectory", trajectory}, {"maxOffsetPx", maxOffsetPx}, {"durationPercent", durationPercent}, {"curvePercent", curvePercent},
		{"pauseMs", {pauseMs.low, pauseMs.high}}, {"doubleGapMs", {doubleGapMs.low, doubleGapMs.high}},
		{"holdMs", {holdMs.low, holdMs.high}}, {"typingMs", {typingMs.low, typingMs.high}}};
}

cv::Point Humanization::landing(cv::Point target, cv::Rect bounds, cv::Size screen) const
{
	const cv::Rect visible({0, 0}, screen);
	if (!visible.contains(target)) throw std::out_of_range("Click outside screen");
	const auto area = bounds.empty() ? visible : (visible & bounds);
	if (!area.contains(target)) throw std::out_of_range("Click outside target");
	// Narrow the distribution on small widgets, independently on each axis.
	auto sample = [&](int center, int origin, int size) {
		const int radius = std::min(maxOffsetPx, (size - 1) / 2);
		const int delta = Random::gaussianOffset(radius / 2.5, radius);
		return std::clamp(center + delta, origin, origin + size - 1);
	};
	return {sample(target.x, area.x, area.width), sample(target.y, area.y, area.height)};
}

int Humanization::duration(int ms, bool longPress) const
{
	if (ms <= 0) return ms;
	const int limit = static_cast<int>(static_cast<long long>(ms) * durationPercent / 100);
	// Long presses must not fall below a requested activation threshold.
	const auto result = static_cast<long long>(ms) + Random::rangeInt(longPress ? 0 : -limit, limit);
	return static_cast<int>(std::min<long long>(result, std::numeric_limits<int>::max()));
}

std::chrono::microseconds MotionPlan::offset(std::size_t index, int durationMs) const
{
	return std::chrono::microseconds(std::llround(timeFractions.at(index) * durationMs * 1000.0));
}

MotionPlan planSwipe(cv::Point start, cv::Point end, cv::Size screen, int steps, const Humanization* profile)
{
	const cv::Rect visible({0, 0}, screen);
	if (!visible.contains(start) || !visible.contains(end)) throw std::out_of_range("Swipe outside screen");
	steps = std::clamp(steps, 4, 240);
	MotionPlan plan;
	if (!profile)
	{
		plan.trajectory = "linear";
		plan.path.reserve(steps + 1);
		for (int i = 0; i <= steps; ++i)
			plan.path.push_back(start + (end - start) * (static_cast<double>(i) / steps));
	}
	else
	{
		plan.trajectory = "bezier";
		if (profile->trajectory == "mousecrack" && cv::norm(end - start) >= 3.0)
		{
			try
			{
				plan = predictMousecrack(start, end, steps, profile->curvePercent);
			}
			catch (const std::exception& error)
			{
				static std::once_flag warning;
				std::call_once(warning, [&] {
					std::cerr << "Mousecrack failed. Trying default trajectory: " << error.what() << '\n';
				});
			}
		}
		if (plan.path.empty() && profile->trajectory != "bezier" && start != end)
		{
			try
			{
				plan.path = predictTrajectory(start, end, steps, profile->curvePercent);
				plan.trajectory = "onnx";
			}
			catch (const std::exception& error)
			{
				static std::once_flag warning;
				std::call_once(warning, [&] {
					std::cerr << "Trajectory model unavailable. Using Bezier: " << error.what() << '\n';
				});
				plan.trajectory = "fallback";
			}
		}
		if (plan.path.empty())
			plan.path = Random::humanizedSwipePath(start.x, start.y, end.x, end.y, steps, profile->curvePercent);
		for (auto& p : plan.path)
		{
			p.x = std::clamp(p.x, 0, screen.width - 1);
			p.y = std::clamp(p.y, 0, screen.height - 1);
		}
	}
	if (plan.timeFractions.empty())
	{
		plan.timeFractions.reserve(steps + 1);
		for (int i = 0; i <= steps; ++i) plan.timeFractions.push_back(double(i) / steps);
	}
	return plan;
}

std::vector<cv::Point> swipePath(cv::Point start, cv::Point end, cv::Size screen,
	int steps, const Humanization* profile, std::string* used)
{
	auto plan = planSwipe(start, end, screen, steps, profile);
	if (used) *used = plan.trajectory;
	return std::move(plan.path);
}

} // namespace ase
