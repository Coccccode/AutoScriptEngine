#pragma once

#include <filesystem>
#include <mutex>
#include <optional>
#include <string>
#include <unordered_map>
#include <vector>

#include <nlohmann/json.hpp>
#include <opencv2/core.hpp>
#include <opencv2/imgproc.hpp>

#include "ase/Types.hpp"

namespace ase
{

struct TemplateMatchOptions
{
	double threshold = 0.89;
	int matchMethod = cv::TM_CCOEFF_NORMED;
	int baseWidth = 1280; // Reference width for scaling; <= 0 disables scaling
	int minDistance = 24; // NMS minimum pixel distance for multi-match
	nlohmann::json roi;   // Optional ROI object (x/y/width/height or xRatio/yRatio/widthRatio/heightRatio)
};

class TemplateCache
{
public:
	cv::Mat load(const std::string& path);
	void clear();

private:
	struct CacheEntry
	{
		cv::Mat image;
		std::filesystem::file_time_type mtime{};
	};

	std::mutex m_mutex;
	std::unordered_map<std::string, CacheEntry> m_entries;
};

class VisionEngine
{
public:
	static cv::Mat applyRoi(const cv::Mat& frame, const nlohmann::json& roiJson, cv::Point& outOffset);
	static double frameDiff(const cv::Mat& a, const cv::Mat& b);

	std::optional<MatchResult> matchTemplate(
		const cv::Mat& fullFrame,
		const std::string& templatePath,
		const TemplateMatchOptions& options = {});

	std::optional<MatchResult> matchTemplate(
		const cv::Mat& fullFrame,
		const cv::Mat& templateImg,
		const TemplateMatchOptions& options = {});

	std::vector<MatchResult> matchTemplateMulti(
		const cv::Mat& fullFrame,
		const std::string& templatePath,
		const TemplateMatchOptions& options = {});

	std::vector<MatchResult> matchTemplateMulti(
		const cv::Mat& fullFrame,
		const cv::Mat& templateImg,
		const TemplateMatchOptions& options = {});

	void clearCache();

private:
	static cv::Mat scaleTemplate(const cv::Mat& templateImg, int fullFrameWidth, int baseWidth);
	static bool isLowerBetter(int matchMethod);

	TemplateCache m_cache;
};

} // namespace ase
