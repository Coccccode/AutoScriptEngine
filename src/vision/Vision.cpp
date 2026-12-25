#include "ase/Vision.hpp"

#include <algorithm>
#include <cmath>
#include <filesystem>

#include <opencv2/imgcodecs.hpp>

namespace ase
{

cv::Mat TemplateCache::load(const std::string& path)
{
	if (path.empty())
	{
		return {};
	}

	std::error_code ec;
	const std::filesystem::path fsPath(path);
	const auto mtime = std::filesystem::last_write_time(fsPath, ec);
	if (ec)
	{
		return {};
	}

	{
		std::lock_guard<std::mutex> lock(m_mutex);
		auto it = m_entries.find(path);
		if (it != m_entries.end() && it->second.mtime == mtime && !it->second.image.empty())
		{
			return it->second.image;
		}
	}

	cv::Mat loaded = cv::imread(path, cv::IMREAD_COLOR);
	if (loaded.empty())
	{
		return {};
	}

	{
		std::lock_guard<std::mutex> lock(m_mutex);
		m_entries[path] = CacheEntry{ loaded, mtime };
	}
	return loaded;
}

void TemplateCache::clear()
{
	std::lock_guard<std::mutex> lock(m_mutex);
	m_entries.clear();
}

cv::Mat VisionEngine::applyRoi(const cv::Mat& frame, const nlohmann::json& roiJson, cv::Point& outOffset)
{
	outOffset = cv::Point(0, 0);
	if (frame.empty() || !roiJson.is_object() || roiJson.empty())
	{
		return frame;
	}

	const auto getNum = [&](const char* k1, const char* k2, double fallback) -> double {
		if (roiJson.contains(k1) && roiJson[k1].is_number()) return roiJson[k1].get<double>();
		if (k2 && roiJson.contains(k2) && roiJson[k2].is_number()) return roiJson[k2].get<double>();
		return fallback;
	};

	int x = 0, y = 0, w = frame.cols, h = frame.rows;
	const std::string unit = roiJson.value("unit", std::string{});

	if (roiJson.contains("xRatio") || roiJson.contains("yRatio") ||
		roiJson.contains("widthRatio") || roiJson.contains("heightRatio"))
	{
		x = static_cast<int>(std::round(getNum("xRatio", nullptr, 0.0) * frame.cols));
		y = static_cast<int>(std::round(getNum("yRatio", nullptr, 0.0) * frame.rows));
		w = static_cast<int>(std::round(getNum("widthRatio", nullptr, 1.0) * frame.cols));
		h = static_cast<int>(std::round(getNum("heightRatio", nullptr, 1.0) * frame.rows));
	}
	else
	{
		const double rx = getNum("x", nullptr, 0.0);
		const double ry = getNum("y", nullptr, 0.0);
		const double rw = getNum("w", "width", -1.0);
		const double rh = getNum("h", "height", -1.0);

		const bool isRatio = (unit == "ratio") || (
			unit != "px" &&
			rx >= 0.0 && rx <= 1.0 &&
			ry >= 0.0 && ry <= 1.0 &&
			(rw < 0.0 || (rw > 0.0 && rw <= 1.0)) &&
			(rh < 0.0 || (rh > 0.0 && rh <= 1.0)) &&
			!(rx == 0.0 && ry == 0.0 && rw < 0.0 && rh < 0.0));

		if (isRatio)
		{
			x = static_cast<int>(std::round(rx * frame.cols));
			y = static_cast<int>(std::round(ry * frame.rows));
			w = rw > 0.0 ? static_cast<int>(std::round(rw * frame.cols)) : (frame.cols - x);
			h = rh > 0.0 ? static_cast<int>(std::round(rh * frame.rows)) : (frame.rows - y);
		}
		else
		{
			x = static_cast<int>(std::round(rx));
			y = static_cast<int>(std::round(ry));
			w = rw >= 0.0 ? static_cast<int>(std::round(rw)) : (frame.cols - x);
			h = rh >= 0.0 ? static_cast<int>(std::round(rh)) : (frame.rows - y);
		}
	}

	const cv::Rect bounds(0, 0, frame.cols, frame.rows);
	const cv::Rect clipped = cv::Rect(x, y, w, h) & bounds;
	if (clipped.width <= 0 || clipped.height <= 0)
	{
		return {};
	}

	outOffset = cv::Point(clipped.x, clipped.y);
	return frame(clipped);
}

double VisionEngine::frameDiff(const cv::Mat& a, const cv::Mat& b)
{
	if (a.empty() || b.empty() || a.size() != b.size() || a.type() != b.type())
	{
		return 255.0;
	}
	cv::Mat diff;
	cv::absdiff(a, b, diff);
	const cv::Scalar mean = cv::mean(diff);
	const int channels = std::max(1, std::min(3, diff.channels()));
	double sum = 0.0;
	for (int c = 0; c < channels; ++c)
	{
		sum += mean[c];
	}
	return sum / static_cast<double>(channels);
}

bool VisionEngine::isLowerBetter(int matchMethod)
{
	return matchMethod == cv::TM_SQDIFF || matchMethod == cv::TM_SQDIFF_NORMED;
}

cv::Mat VisionEngine::scaleTemplate(const cv::Mat& templateImg, int fullFrameWidth, int baseWidth)
{
	if (templateImg.empty() || baseWidth <= 0 || fullFrameWidth <= 0 || fullFrameWidth == baseWidth)
	{
		return templateImg;
	}

	const double scale = static_cast<double>(fullFrameWidth) / static_cast<double>(baseWidth);
	const int targetW = static_cast<int>(std::round(templateImg.cols * scale));
	const int targetH = static_cast<int>(std::round(templateImg.rows * scale));
	if (targetW <= 0 || targetH <= 0)
	{
		return {};
	}

	cv::Mat resized;
	const int interp = (scale > 1.0) ? cv::INTER_LINEAR : cv::INTER_AREA;
	cv::resize(templateImg, resized, cv::Size(targetW, targetH), 0.0, 0.0, interp);
	return resized;
}

std::optional<MatchResult> VisionEngine::matchTemplate(
	const cv::Mat& fullFrame,
	const std::string& templatePath,
	const TemplateMatchOptions& options)
{
	cv::Mat tpl = m_cache.load(templatePath);
	if (tpl.empty())
	{
		return std::nullopt;
	}
	auto res = matchTemplate(fullFrame, tpl, options);
	if (res)
	{
		res->label = templatePath;
	}
	return res;
}

std::optional<MatchResult> VisionEngine::matchTemplate(
	const cv::Mat& fullFrame,
	const cv::Mat& templateImg,
	const TemplateMatchOptions& options)
{
	if (fullFrame.empty() || templateImg.empty())
	{
		return std::nullopt;
	}

	cv::Point roiOffset(0, 0);
	cv::Mat searchImg = applyRoi(fullFrame, options.roi, roiOffset);
	if (searchImg.empty())
	{
		return std::nullopt;
	}

	// Scale template using FULL frame width, not cropped ROI width.
	cv::Mat scaledTpl = scaleTemplate(templateImg, fullFrame.cols, options.baseWidth);
	if (scaledTpl.empty())
	{
		return std::nullopt;
	}
	if (searchImg.cols < scaledTpl.cols || searchImg.rows < scaledTpl.rows)
	{
		return std::nullopt;
	}

	cv::Mat result;
	cv::matchTemplate(searchImg, scaledTpl, result, options.matchMethod);

	double minVal = 0.0;
	double maxVal = 0.0;
	cv::Point minLoc;
	cv::Point maxLoc;
	cv::minMaxLoc(result, &minVal, &maxVal, &minLoc, &maxLoc);

	const bool lowerBetter = isLowerBetter(options.matchMethod);
	const double bestScore = lowerBetter ? minVal : maxVal;
	const cv::Point bestLoc = lowerBetter ? minLoc : maxLoc;
	const bool matched = lowerBetter ? (bestScore <= options.threshold) : (bestScore >= options.threshold);

	if (!matched)
	{
		return std::nullopt;
	}

	MatchResult out;
	out.bounds = cv::Rect(
		bestLoc.x + roiOffset.x,
		bestLoc.y + roiOffset.y,
		scaledTpl.cols,
		scaledTpl.rows);
	out.center = cv::Point(
		out.bounds.x + out.bounds.width / 2,
		out.bounds.y + out.bounds.height / 2);
	out.score = bestScore;
	return out;
}

std::vector<MatchResult> VisionEngine::matchTemplateMulti(
	const cv::Mat& fullFrame,
	const std::string& templatePath,
	const TemplateMatchOptions& options)
{
	cv::Mat tpl = m_cache.load(templatePath);
	if (tpl.empty())
	{
		return {};
	}
	auto results = matchTemplateMulti(fullFrame, tpl, options);
	for (auto& r : results)
	{
		r.label = templatePath;
	}
	return results;
}

std::vector<MatchResult> VisionEngine::matchTemplateMulti(
	const cv::Mat& fullFrame,
	const cv::Mat& templateImg,
	const TemplateMatchOptions& options)
{
	std::vector<MatchResult> matches;
	if (fullFrame.empty() || templateImg.empty())
	{
		return matches;
	}

	cv::Point roiOffset(0, 0);
	cv::Mat searchImg = applyRoi(fullFrame, options.roi, roiOffset);
	if (searchImg.empty())
	{
		return matches;
	}

	cv::Mat scaledTpl = scaleTemplate(templateImg, fullFrame.cols, options.baseWidth);
	if (scaledTpl.empty() || searchImg.cols < scaledTpl.cols || searchImg.rows < scaledTpl.rows)
	{
		return matches;
	}

	cv::Mat result;
	cv::matchTemplate(searchImg, scaledTpl, result, options.matchMethod);

	const bool lowerBetter = isLowerBetter(options.matchMethod);
	struct Candidate
	{
		int x;
		int y;
		float score;
	};
	std::vector<Candidate> candidates;
	for (int y = 0; y < result.rows; ++y)
	{
		const float* row = result.ptr<float>(y);
		for (int x = 0; x < result.cols; ++x)
		{
			const float score = row[x];
			const bool ok = lowerBetter ? (score <= options.threshold) : (score >= options.threshold);
			if (ok)
			{
				candidates.push_back(Candidate{ x, y, score });
			}
		}
	}

	std::sort(candidates.begin(), candidates.end(), [lowerBetter](const Candidate& a, const Candidate& b) {
		return lowerBetter ? (a.score < b.score) : (a.score > b.score);
	});

	const int minDist = std::max(1, options.minDistance);
	for (const auto& c : candidates)
	{
		const cv::Point center(
			c.x + roiOffset.x + scaledTpl.cols / 2,
			c.y + roiOffset.y + scaledTpl.rows / 2);

		bool duplicate = false;
		for (const auto& existing : matches)
		{
			if (std::abs(existing.center.x - center.x) <= minDist &&
				std::abs(existing.center.y - center.y) <= minDist)
			{
				duplicate = true;
				break;
			}
		}
		if (!duplicate)
		{
			MatchResult m;
			m.bounds = cv::Rect(c.x + roiOffset.x, c.y + roiOffset.y, scaledTpl.cols, scaledTpl.rows);
			m.center = center;
			m.score = static_cast<double>(c.score);
			matches.push_back(std::move(m));
		}
	}

	return matches;
}

void VisionEngine::clearCache()
{
	m_cache.clear();
}

} // namespace ase
