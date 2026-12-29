#pragma once

#include <vector>

#include <opencv2/core.hpp>

namespace ase
{

class Random
{
public:
	static int rangeInt(int minVal, int maxVal);
	static double rangeDouble(double minVal, double maxVal);

	static double standardNormal();

	// Gaussian offset centered at 0, clamped to [-maxAbs, +maxAbs]
	static int gaussianOffset(double stddev, int maxAbs);

	// Generates a humanized cubic Bezier trajectory with ease-in-out spacing
	static std::vector<cv::Point> humanizedSwipePath(int x1, int y1, int x2, int y2, int steps = 24, int curvePercent = 8);
};

} // namespace ase
