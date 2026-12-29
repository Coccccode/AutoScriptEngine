#include "ase/Random.hpp"

#include <algorithm>
#include <cmath>
#include <random>

namespace ase
{

namespace
{
std::mt19937& threadRng()
{
	thread_local std::mt19937 engine([] {
		std::random_device rd;
		std::seed_seq seq{ rd(), rd(), rd(), rd() };
		return std::mt19937(seq);
	}());
	return engine;
}
} // namespace

int Random::rangeInt(int minVal, int maxVal)
{
	if (minVal > maxVal)
	{
		std::swap(minVal, maxVal);
	}
	if (minVal == maxVal)
	{
		return minVal;
	}
	std::uniform_int_distribution<int> dist(minVal, maxVal);
	return dist(threadRng());
}

double Random::rangeDouble(double minVal, double maxVal)
{
	if (minVal > maxVal)
	{
		std::swap(minVal, maxVal);
	}
	if (minVal == maxVal)
	{
		return minVal;
	}
	std::uniform_real_distribution<double> dist(minVal, maxVal);
	return dist(threadRng());
}

double Random::standardNormal()
{
	thread_local std::normal_distribution<double> normal;
	return normal(threadRng());
}

int Random::gaussianOffset(double stddev, int maxAbs)
{
	if (maxAbs <= 0 || stddev <= 0.0)
	{
		return 0;
	}
	std::normal_distribution<double> dist(0.0, stddev);
	const int val = static_cast<int>(std::round(dist(threadRng())));
	return std::clamp(val, -maxAbs, maxAbs);
}

std::vector<cv::Point> Random::humanizedSwipePath(int x1, int y1, int x2, int y2, int steps, int curvePercent)
{
	steps = std::max(4, steps);
	const double dx = static_cast<double>(x2 - x1);
	const double dy = static_cast<double>(y2 - y1);
	const double dist = std::hypot(dx, dy);

	// Perpendicular unit vector for gentle human curve arc
	const double nx = dist > 1.0 ? (-dy / dist) : 0.0;
	const double ny = dist > 1.0 ? (dx / dist) : 0.0;
	const double bend = curvePercent / 100.0;
	const double arc1 = rangeDouble(-bend, bend) * dist;
	const double arc2 = rangeDouble(-bend, bend) * dist;

	const double cx1 = x1 + dx * 0.30 + nx * arc1;
	const double cy1 = y1 + dy * 0.30 + ny * arc1;
	const double cx2 = x1 + dx * 0.70 + nx * arc2;
	const double cy2 = y1 + dy * 0.70 + ny * arc2;

	std::vector<cv::Point> path;
	path.reserve(static_cast<std::size_t>(steps + 1));
	for (int i = 0; i <= steps; ++i)
	{
		// Smoothstep ease-in-out parameter u
		const double linear = static_cast<double>(i) / static_cast<double>(steps);
		const double u = linear * linear * (3.0 - 2.0 * linear);
		const double inv = 1.0 - u;

		const double px =
			inv * inv * inv * x1 +
			3.0 * inv * inv * u * cx1 +
			3.0 * inv * u * u * cx2 +
			u * u * u * x2;
		const double py =
			inv * inv * inv * y1 +
			3.0 * inv * inv * u * cy1 +
			3.0 * inv * u * u * cy2 +
			u * u * u * y2;

		path.emplace_back(static_cast<int>(std::round(px)), static_cast<int>(std::round(py)));
	}
	return path;
}

} // namespace ase
