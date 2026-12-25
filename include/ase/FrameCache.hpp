#pragma once

#include <cstdint>
#include <string>

#include <opencv2/core.hpp>

namespace ase
{

class FrameCache
{
public:
	static void publish(const std::string& key, const cv::Mat& frame);
	static bool latest(const std::string& key, cv::Mat& outFrame, int maxAgeMs = 0);
	static bool waitLatest(const std::string& key, cv::Mat& outFrame, int maxAgeMs = 0, int timeoutMs = 0);
	static void clear(const std::string& key);

	static void setTaskRunning(const std::string& key, bool running);
	static bool isTaskRunning(const std::string& key);
};

} // namespace ase
