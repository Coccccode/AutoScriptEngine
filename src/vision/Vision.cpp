#include "ase/Vision.hpp"

#include <algorithm>
#include <cmath>
#include <filesystem>
#include <iomanip>
#include <sstream>

#include <opencv2/imgcodecs.hpp>

namespace ase
{

namespace
{

cv::Mat ensureBgr(const cv::Mat& src)
{
	if (src.empty()) return {};
	if (src.channels() == 3) return src;
	cv::Mat out;
	if (src.channels() == 4)
	{
		cv::cvtColor(src, out, cv::COLOR_BGRA2BGR);
		return out;
	}
	if (src.channels() == 1)
	{
		cv::cvtColor(src, out, cv::COLOR_GRAY2BGR);
		return out;
	}
	return src;
}

cv::Mat ensureGray(const cv::Mat& src)
{
	if (src.empty()) return {};
	if (src.channels() == 1) return src;
	cv::Mat out;
	if (src.channels() == 4)
	{
		cv::cvtColor(src, out, cv::COLOR_BGRA2GRAY);
		return out;
	}
	if (src.channels() == 3)
	{
		cv::cvtColor(src, out, cv::COLOR_BGR2GRAY);
		return out;
	}
	return src;
}

struct PreparedTemplatePair
{
	cv::Mat search;
	cv::Mat templ;
	cv::Mat mask; // Non-empty only when useMask is true, alpha > 127 has foreground pixels, and method supports mask
};

bool prepareMatchInputs(
	const cv::Mat& searchRoi,
	const cv::Mat& templateImg,
	int fullFrameWidth,
	const TemplateMatchOptions& options,
	bool allowMask,
	PreparedTemplatePair& out)
{
	if (searchRoi.empty() || templateImg.empty())
	{
		return false;
	}

	cv::Mat rawMask;
	cv::Mat tplBase;
	if (templateImg.channels() == 4)
	{
		if (options.useMask)
		{
			cv::Mat alpha;
			cv::extractChannel(templateImg, alpha, 3);
			cv::threshold(alpha, rawMask, 127.0, 255.0, cv::THRESH_BINARY);
		}
		cv::cvtColor(templateImg, tplBase, cv::COLOR_BGRA2BGR);
	}
	else
	{
		tplBase = templateImg;
	}

	const bool useGray = options.grayscale || searchRoi.channels() == 1 || tplBase.channels() == 1;
	if (useGray)
	{
		out.search = ensureGray(searchRoi);
		out.templ = ensureGray(tplBase);
	}
	else
	{
		out.search = ensureBgr(searchRoi);
		out.templ = ensureBgr(tplBase);
	}

	if (options.baseWidth > 0 && fullFrameWidth > 0 && fullFrameWidth != options.baseWidth)
	{
		const double scale = static_cast<double>(fullFrameWidth) / static_cast<double>(options.baseWidth);
		const int targetW = static_cast<int>(std::round(out.templ.cols * scale));
		const int targetH = static_cast<int>(std::round(out.templ.rows * scale));
		if (targetW <= 0 || targetH <= 0)
		{
			return false;
		}
		const int interp = (scale > 1.0) ? cv::INTER_LINEAR : cv::INTER_AREA;
		cv::Mat resizedTpl;
		cv::resize(out.templ, resizedTpl, cv::Size(targetW, targetH), 0.0, 0.0, interp);
		out.templ = resizedTpl;

		if (!rawMask.empty())
		{
			cv::Mat resizedMask;
			cv::resize(rawMask, resizedMask, cv::Size(targetW, targetH), 0.0, 0.0, cv::INTER_NEAREST);
			rawMask = resizedMask;
		}
	}

	if (out.templ.empty() || out.search.cols < out.templ.cols || out.search.rows < out.templ.rows)
	{
		return false;
	}

	if (options.useMask && allowMask && !rawMask.empty() && cv::countNonZero(rawMask) > 0)
	{
		if (out.templ.channels() == 3)
		{
			cv::cvtColor(rawMask, out.mask, cv::COLOR_GRAY2BGR);
		}
		else
		{
			out.mask = rawMask;
		}
	}

	return true;
}

} // namespace

cv::Mat TemplateCache::load(const std::string& path, bool preserveAlpha)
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

	const std::string cacheKey = preserveAlpha ? (path + "|rgba") : (path + "|bgr");
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		auto it = m_entries.find(cacheKey);
		if (it != m_entries.end() && it->second.mtime == mtime && !it->second.image.empty())
		{
			return it->second.image;
		}
	}

	const int flags = preserveAlpha ? cv::IMREAD_UNCHANGED : cv::IMREAD_COLOR;
	cv::Mat loaded = cv::imread(path, flags);
	if (loaded.empty())
	{
		return {};
	}

	{
		std::lock_guard<std::mutex> lock(m_mutex);
		m_entries[cacheKey] = CacheEntry{ loaded, mtime };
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

cv::Mat VisionEngine::renderDiagnosticOverlay(
	const cv::Mat& frame,
	const nlohmann::json& roiJson,
	const std::optional<MatchResult>& matchOpt,
	const std::string& label)
{
	if (frame.empty())
	{
		return {};
	}

	cv::Mat canvas = ensureBgr(frame).clone();

	cv::Rect roiRect(0, 0, 0, 0);
	if (roiJson.is_object() && !roiJson.empty())
	{
		cv::Point roiOffset(0, 0);
		cv::Mat roiView = applyRoi(canvas, roiJson, roiOffset);
		if (!roiView.empty())
		{
			roiRect = cv::Rect(roiOffset.x, roiOffset.y, roiView.cols, roiView.rows);
			cv::rectangle(canvas, roiRect, cv::Scalar(0, 255, 255), 2); // Yellow ROI
		}
	}

	if (matchOpt.has_value())
	{
		const cv::Scalar color = (matchOpt->score > 0.0)
			? cv::Scalar(0, 220, 0)   // Green for match
			: cv::Scalar(0, 0, 255);  // Red for low/fail score
		if (matchOpt->bounds.width > 0 && matchOpt->bounds.height > 0)
		{
			cv::rectangle(canvas, matchOpt->bounds, color, 2);
		}
		cv::circle(canvas, matchOpt->center, 4, color, -1);
	}
	else
	{
		// Indicate miss in red on ROI or frame inset
		const cv::Rect missRect = (roiRect.width > 0 && roiRect.height > 0)
			? cv::Rect(
				std::min(canvas.cols - 1, roiRect.x + 2),
				std::min(canvas.rows - 1, roiRect.y + 2),
				std::max(1, roiRect.width - 4),
				std::max(1, roiRect.height - 4))
			: cv::Rect(2, 2, std::max(1, canvas.cols - 4), std::max(1, canvas.rows - 4));
		cv::rectangle(canvas, missRect, cv::Scalar(0, 0, 255), 2); // Red miss indicator
	}

	std::ostringstream oss;
	if (!label.empty())
	{
		oss << label << " ";
	}
	if (matchOpt.has_value())
	{
		oss << "[MATCH score=" << std::fixed << std::setprecision(3) << matchOpt->score
			<< " @(" << matchOpt->center.x << "," << matchOpt->center.y << ")]";
	}
	else
	{
		oss << "[NO MATCH]";
	}
	const std::string text = oss.str();

	int baseline = 0;
	const double fontScale = 0.6;
	const int thickness = 1;
	const cv::Size textSize = cv::getTextSize(text, cv::FONT_HERSHEY_SIMPLEX, fontScale, thickness, &baseline);
	const int boxW = std::min(canvas.cols, textSize.width + 16);
	const int boxH = std::min(canvas.rows, textSize.height + baseline + 12);
	if (boxW > 0 && boxH > 0)
	{
		cv::rectangle(canvas, cv::Rect(0, 0, boxW, boxH), cv::Scalar(20, 20, 20), cv::FILLED);
		const cv::Scalar textColor = matchOpt.has_value()
			? cv::Scalar(80, 255, 80)
			: cv::Scalar(80, 80, 255);
		cv::putText(
			canvas,
			text,
			cv::Point(8, textSize.height + 6),
			cv::FONT_HERSHEY_SIMPLEX,
			fontScale,
			textColor,
			thickness,
			cv::LINE_AA);
	}

	return canvas;
}

bool VisionEngine::isLowerBetter(int matchMethod)
{
	return matchMethod == cv::TM_SQDIFF || matchMethod == cv::TM_SQDIFF_NORMED;
}

bool VisionEngine::methodSupportsMask(int matchMethod)
{
	return matchMethod == cv::TM_SQDIFF || matchMethod == cv::TM_CCORR_NORMED;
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
	cv::Mat tpl = m_cache.load(templatePath, options.useMask);
	if (tpl.empty()) throw std::runtime_error("Template missing or unreadable: " + templatePath);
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

	PreparedTemplatePair prepared;
	if (!prepareMatchInputs(searchImg, templateImg, fullFrame.cols, options, methodSupportsMask(options.matchMethod), prepared))
	{
		throw std::runtime_error("Template does not fit the search region");
	}

	cv::Mat result;
	if (!prepared.mask.empty())
	{
		cv::matchTemplate(prepared.search, prepared.templ, result, options.matchMethod, prepared.mask);
	}
	else
	{
		cv::matchTemplate(prepared.search, prepared.templ, result, options.matchMethod);
	}

	const bool lowerBetter = isLowerBetter(options.matchMethod);
	cv::patchNaNs(result, lowerBetter ? 1e9 : -1e9);

	double minVal = 0.0;
	double maxVal = 0.0;
	cv::Point minLoc;
	cv::Point maxLoc;
	cv::minMaxLoc(result, &minVal, &maxVal, &minLoc, &maxLoc);

	const double bestScore = lowerBetter ? minVal : maxVal;
	const cv::Point bestLoc = lowerBetter ? minLoc : maxLoc;
	if (!std::isfinite(bestScore))
	{
		return std::nullopt;
	}

	const bool matched = lowerBetter ? (bestScore <= options.threshold) : (bestScore >= options.threshold);
	if (!matched)
	{
		return std::nullopt;
	}

	MatchResult out;
	out.bounds = cv::Rect(
		bestLoc.x + roiOffset.x,
		bestLoc.y + roiOffset.y,
		prepared.templ.cols,
		prepared.templ.rows);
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
	cv::Mat tpl = m_cache.load(templatePath, options.useMask);
	if (tpl.empty()) throw std::runtime_error("Template missing or unreadable: " + templatePath);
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

	PreparedTemplatePair prepared;
	if (!prepareMatchInputs(searchImg, templateImg, fullFrame.cols, options, methodSupportsMask(options.matchMethod), prepared))
	{
		throw std::runtime_error("Template does not fit the search region");
	}

	cv::Mat result;
	if (!prepared.mask.empty())
	{
		cv::matchTemplate(prepared.search, prepared.templ, result, options.matchMethod, prepared.mask);
	}
	else
	{
		cv::matchTemplate(prepared.search, prepared.templ, result, options.matchMethod);
	}

	const bool lowerBetter = isLowerBetter(options.matchMethod);
	cv::patchNaNs(result, lowerBetter ? 1e9 : -1e9);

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
			if (!std::isfinite(score)) continue;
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
			c.x + roiOffset.x + prepared.templ.cols / 2,
			c.y + roiOffset.y + prepared.templ.rows / 2);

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
			m.bounds = cv::Rect(c.x + roiOffset.x, c.y + roiOffset.y, prepared.templ.cols, prepared.templ.rows);
			m.center = center;
			m.score = static_cast<double>(c.score);
			matches.push_back(std::move(m));
		}
	}

	return matches;
}

std::optional<MatchResult> VisionEngine::matchColor(
	const cv::Mat& fullFrame,
	const ColorMatchOptions& options)
{
	if (fullFrame.empty())
	{
		return std::nullopt;
	}

	cv::Point roiOffset(0, 0);
	cv::Mat searchImg = applyRoi(fullFrame, options.roi, roiOffset);
	if (searchImg.empty())
	{
		return std::nullopt;
	}

	cv::Mat bgr = ensureBgr(searchImg);
	cv::Mat hsv;
	cv::cvtColor(bgr, hsv, cv::COLOR_BGR2HSV);

	cv::Mat mask;
	if (options.lowerHsv[0] <= options.upperHsv[0])
	{
		cv::inRange(hsv, options.lowerHsv, options.upperHsv, mask);
	}
	else
	{
		// Support hue wrap-around (e.g., red spanning [170..180] and [0..10])
		cv::Mat mask1, mask2;
		cv::inRange(hsv, options.lowerHsv, cv::Scalar(180.0, options.upperHsv[1], options.upperHsv[2]), mask1);
		cv::inRange(hsv, cv::Scalar(0.0, options.lowerHsv[1], options.lowerHsv[2]), options.upperHsv, mask2);
		cv::bitwise_or(mask1, mask2, mask);
	}

	const int totalPixels = mask.rows * mask.cols;
	if (totalPixels <= 0)
	{
		return std::nullopt;
	}

	const int matchedPixels = cv::countNonZero(mask);
	const double ratio = static_cast<double>(matchedPixels) / static_cast<double>(totalPixels);
	if (matchedPixels <= 0 || ratio < options.minRatio)
	{
		return std::nullopt;
	}

	std::vector<cv::Point> nonZeroPts;
	cv::findNonZero(mask, nonZeroPts);
	if (nonZeroPts.empty())
	{
		return std::nullopt;
	}

	const cv::Rect localBounds = cv::boundingRect(nonZeroPts);
	const cv::Moments m = cv::moments(mask, true);
	int cx = localBounds.x + localBounds.width / 2;
	int cy = localBounds.y + localBounds.height / 2;
	if (m.m00 > 0.0)
	{
		cx = static_cast<int>(std::round(m.m10 / m.m00));
		cy = static_cast<int>(std::round(m.m01 / m.m00));
	}

	MatchResult out;
	out.bounds = cv::Rect(
		localBounds.x + roiOffset.x,
		localBounds.y + roiOffset.y,
		localBounds.width,
		localBounds.height);
	out.center = cv::Point(cx + roiOffset.x, cy + roiOffset.y);
	out.score = ratio;
	out.label = "color";
	return out;
}

void VisionEngine::clearCache()
{
	m_cache.clear();
}

} // namespace ase
