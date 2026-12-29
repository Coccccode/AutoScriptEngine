#pragma once

#include <opencv2/core.hpp>
#include <vector>

namespace ase
{
struct MotionPlan;
MotionPlan predictMousecrack(cv::Point start, cv::Point end, int steps, int curvePercent);

// Throws on unavailable weights, incompatible runtime or unusable predictions.
std::vector<cv::Point> predictTrajectory(cv::Point start, cv::Point end, int steps, int curvePercent);
}
