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
	bool grayscale = false;
	bool useMask = false;
	nlohmann::json roi;   // Optional ROI object (x/y/width/height or xRatio/yRatio/widthRatio/heightRatio)
};

struct ColorMatchOptions
{
	cv::Scalar lowerHsv{ 0, 0, 0 };
	cv::Scalar upperHsv{ 180, 255, 255 };
	double minRatio = 0.05;
	nlohmann::json roi; // Optional ROI object
};

class TemplateCache
{
public:
	cv::Mat load(const std::string& path, bool preserveAlpha = false);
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

	static cv::Mat renderDiagnosticOverlay(
		const cv::Mat& frame,
		const nlohmann::json& roiJson,
		const std::optional<MatchResult>& matchOpt,
		const std::string& label = "");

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

	std::optional<MatchResult> matchColor(
		const cv::Mat& fullFrame,
		const ColorMatchOptions& options);

	void clearCache();

private:
	static cv::Mat scaleTemplate(const cv::Mat& templateImg, int fullFrameWidth, int baseWidth);
	static bool isLowerBetter(int matchMethod);
	static bool methodSupportsMask(int matchMethod);

	TemplateCache m_cache;
};

} // namespace ase
