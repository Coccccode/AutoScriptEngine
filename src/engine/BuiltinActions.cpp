#include "ase/BuiltinActions.hpp"
#include "PageNavigator.hpp"

#include <algorithm>
#include <cmath>
#include <filesystem>
#include <regex>
#include <string>
#include <vector>

#include <opencv2/imgcodecs.hpp>

#include "ase/ExecutionContext.hpp"
#include "ase/Random.hpp"
#include "ase/TaskEngine.hpp"

namespace ase
{

int parseTemplateMatchMethod(const nlohmann::json& val, int fallback)
{
	if (val.is_number_integer())
	{
		return val.get<int>();
	}
	if (val.is_string())
	{
		const auto s = val.get<std::string>();
		if (s == "sqdiff") return cv::TM_SQDIFF;
		if (s == "sqdiff_normed") return cv::TM_SQDIFF_NORMED;
		if (s == "ccorr") return cv::TM_CCORR;
		if (s == "ccorr_normed") return cv::TM_CCORR_NORMED;
		if (s == "ccoeff") return cv::TM_CCOEFF;
		if (s == "ccoeff_normed") return cv::TM_CCOEFF_NORMED;
	}
	return fallback;
}

namespace
{

int stepIntOrDefault(const ExecutionContext& ctx, const nlohmann::json& step, const char* key, int fallback)
{
	if (step.contains(key) && step[key].is_number_integer())
	{
		return step[key].get<int>();
	}
	if (ctx.defaults().contains(key) && ctx.defaults()[key].is_number_integer())
	{
		return ctx.defaults()[key].get<int>();
	}
	return fallback;
}

std::string stepStrOrDefault(const ExecutionContext& ctx, const nlohmann::json& step, const char* key, const std::string& fallback)
{
	if (step.contains(key) && step[key].is_string())
	{
		return step[key].get<std::string>();
	}
	if (ctx.defaults().contains(key) && ctx.defaults()[key].is_string())
	{
		return ctx.defaults()[key].get<std::string>();
	}
	return fallback;
}

std::vector<std::string> jsonStringList(const nlohmann::json& val)
{
	std::vector<std::string> out;
	if (val.is_string())
	{
		out.push_back(val.get<std::string>());
	}
	else if (val.is_array())
	{
		for (const auto& item : val)
		{
			if (item.is_string())
			{
				out.push_back(item.get<std::string>());
			}
		}
	}
	return out;
}

cv::Scalar parseHsvScalar(const nlohmann::json& arr, const cv::Scalar& fallback)
{
	if (!arr.is_array() || arr.size() < 3)
	{
		return fallback;
	}
	if (!arr[0].is_number() || !arr[1].is_number() || !arr[2].is_number())
	{
		return fallback;
	}
	return cv::Scalar(arr[0].get<double>(), arr[1].get<double>(), arr[2].get<double>());
}

TemplateMatchOptions buildTemplateOptions(ExecutionContext& ctx, const nlohmann::json& spec)
{
	TemplateMatchOptions opts;
	opts.threshold = spec.value("threshold", 0.89);
	opts.grayscale = spec.value("grayscale", false);
	opts.useMask = spec.value("useMask", false);
	const int defaultMethod = opts.useMask ? cv::TM_CCORR_NORMED : cv::TM_CCOEFF_NORMED;
	opts.matchMethod = spec.contains("method")
		? parseTemplateMatchMethod(spec["method"], defaultMethod)
		: defaultMethod;
	opts.baseWidth = spec.contains("baseWidth")
		? spec["baseWidth"].get<int>()
		: stepIntOrDefault(ctx, spec, "baseWidth", ctx.config().baseWidth);
	opts.minDistance = spec.value("minDistance", 24);
	if (spec.contains("roi") && spec["roi"].is_object())
	{
		opts.roi = spec["roi"];
	}
	return opts;
}

std::string interpolateStateVars(const std::string& input, const nlohmann::json& state)
{
	if (!state.is_object() || input.find("${state.") == std::string::npos)
	{
		return input;
	}

	std::string out;
	out.reserve(input.size());
	std::size_t pos = 0;
	while (pos < input.size())
	{
		const std::size_t open = input.find("${state.", pos);
		if (open == std::string::npos)
		{
			out.append(input.substr(pos));
			break;
		}
		out.append(input.substr(pos, open - pos));
		const std::size_t close = input.find('}', open + 8);
		if (close == std::string::npos)
		{
			out.append(input.substr(open));
			break;
		}
		const std::string key = input.substr(open + 8, close - (open + 8));
		if (state.contains(key))
		{
			const auto& v = state[key];
			if (v.is_string())
			{
				out.append(v.get<std::string>());
			}
			else
			{
				out.append(v.dump());
			}
		}
		else
		{
			out.append(input.substr(open, close - open + 1));
		}
		pos = close + 1;
	}
	return out;
}

// ---------- Built-in Recognizers ----------

std::optional<MatchResult> recognizeTemplate(
	ExecutionContext& ctx,
	const nlohmann::json& spec,
	const cv::Mat& frame)
{
	const std::string tplPath = spec.value("template", std::string{});
	if (tplPath.empty())
	{
		throw std::invalid_argument("Template recognizer missing 'template' field");
	}

	const TemplateMatchOptions opts = buildTemplateOptions(ctx, spec);
	auto match = ctx.vision().matchTemplate(frame, tplPath, opts);
	if (match)
	{
		ctx.logDebug("Template matched '" + tplPath + "' score=" + std::to_string(match->score)
			+ " at (" + std::to_string(match->center.x) + "," + std::to_string(match->center.y) + ")");
	}
	return match;
}

std::optional<MatchResult> recognizeMultiTemplate(
	ExecutionContext& ctx,
	const nlohmann::json& spec,
	const cv::Mat& frame)
{
	const std::string tplPath = spec.value("template", std::string{});
	if (tplPath.empty())
	{
		throw std::invalid_argument("multi_template recognizer missing 'template' field");
	}

	const TemplateMatchOptions opts = buildTemplateOptions(ctx, spec);
	const int minCount = std::max(1, spec.value("minCount", 1));
	const std::string saveAs = spec.value("saveAs", std::string("_lastMultiMatches"));

	const auto matches = ctx.vision().matchTemplateMulti(frame, tplPath, opts);
	if (static_cast<int>(matches.size()) < minCount)
	{
		return std::nullopt;
	}

	nlohmann::json points = nlohmann::json::array();
	for (const auto& m : matches)
	{
		points.push_back({
			{ "x", m.center.x },
			{ "y", m.center.y },
			{ "score", m.score }
		});
	}
	ctx.state()[saveAs] = std::move(points);

	ctx.logDebug("multi_template matched '" + tplPath + "' count=" + std::to_string(matches.size()));
	return matches.front();
}

std::optional<MatchResult> recognizeColor(
	ExecutionContext& ctx,
	const nlohmann::json& spec,
	const cv::Mat& frame)
{
	ColorMatchOptions opts;
	opts.lowerHsv = parseHsvScalar(spec.value("lower", nlohmann::json::array()), cv::Scalar(0, 0, 0));
	opts.upperHsv = parseHsvScalar(spec.value("upper", nlohmann::json::array()), cv::Scalar(180, 255, 255));
	opts.minRatio = spec.value("minRatio", 0.05);
	if (spec.contains("roi") && spec["roi"].is_object())
	{
		opts.roi = spec["roi"];
	}

	auto match = ctx.vision().matchColor(frame, opts);
	if (match)
	{
		ctx.logDebug("Color matched ratio=" + std::to_string(match->score)
			+ " at (" + std::to_string(match->center.x) + "," + std::to_string(match->center.y) + ")");
	}
	return match;
}

std::optional<MatchResult> recognizePixel(
	ExecutionContext& ctx,
	const nlohmann::json& spec,
	const cv::Mat& frame)
{
	if (frame.empty() || !spec.contains("points") || !spec["points"].is_array() || spec["points"].empty())
	{
		throw std::invalid_argument("Pixel recognizer requires non-empty 'points' array");
	}

	const auto& pts = spec["points"];
	const int defaultTol = std::max(0, spec.value("tolerance", 15));
	const bool matchAll = spec.value("matchAll", true);
	const int totalPoints = static_cast<int>(pts.size());
	const int required = spec.contains("minMatches") && spec["minMatches"].is_number_integer()
		? std::max(1, spec["minMatches"].get<int>())
		: (matchAll ? totalPoints : 1);

	const std::string defaultUnit = spec.value("unit", std::string{});

	int matchedCount = 0;
	long long sumX = 0;
	long long sumY = 0;
	int minX = frame.cols;
	int minY = frame.rows;
	int maxX = 0;
	int maxY = 0;

	for (const auto& pt : pts)
	{
		if (!pt.is_object() || !pt.contains("x") || !pt.contains("y") ||
			!pt.contains("rgb") || !pt["rgb"].is_array() || pt["rgb"].size() < 3)
		{
			continue;
		}

		const std::string unit = pt.value("unit", defaultUnit);
		int px = (unit == "px")
			? static_cast<int>(std::round(pt["x"].get<double>()))
			: ctx.resolveX(pt["x"], frame.cols);
		int py = (unit == "px")
			? static_cast<int>(std::round(pt["y"].get<double>()))
			: ctx.resolveY(pt["y"], frame.rows);

		if (px == frame.cols) px = frame.cols - 1;
		if (py == frame.rows) py = frame.rows - 1;
		if (px < 0 || px >= frame.cols || py < 0 || py >= frame.rows)
		{
			continue;
		}

		const int expR = pt["rgb"][0].get<int>();
		const int expG = pt["rgb"][1].get<int>();
		const int expB = pt["rgb"][2].get<int>();
		const int tol = std::max(0, pt.value("tolerance", defaultTol));

		int actR = 0;
		int actG = 0;
		int actB = 0;
		if (frame.channels() >= 3)
		{
			const uchar* rowPtr = frame.ptr<uchar>(py);
			const int offset = px * frame.channels();
			actB = static_cast<int>(rowPtr[offset + 0]);
			actG = static_cast<int>(rowPtr[offset + 1]);
			actR = static_cast<int>(rowPtr[offset + 2]);
		}
		else
		{
			const int gray = static_cast<int>(frame.at<uchar>(py, px));
			actR = gray;
			actG = gray;
			actB = gray;
		}

		if (std::abs(actR - expR) <= tol &&
			std::abs(actG - expG) <= tol &&
			std::abs(actB - expB) <= tol)
		{
			++matchedCount;
			sumX += px;
			sumY += py;
			minX = std::min(minX, px);
			minY = std::min(minY, py);
			maxX = std::max(maxX, px);
			maxY = std::max(maxY, py);
		}
	}

	if (matchedCount < required || matchedCount <= 0)
	{
		return std::nullopt;
	}

	MatchResult out;
	out.center = cv::Point(
		static_cast<int>(sumX / matchedCount),
		static_cast<int>(sumY / matchedCount));
	out.bounds = cv::Rect(minX, minY, std::max(1, maxX - minX + 1), std::max(1, maxY - minY + 1));
	out.score = static_cast<double>(matchedCount) / static_cast<double>(totalPoints);
	out.label = "pixel";
	return out;
}

std::optional<MatchResult> recognizeComposite(
	ExecutionContext& ctx,
	const nlohmann::json& spec,
	const cv::Mat& frame)
{
	const bool hasAllOf = spec.contains("allOf") && spec["allOf"].is_array() && !spec["allOf"].empty();
	const bool hasAnyOf = spec.contains("anyOf") && spec["anyOf"].is_array() && !spec["anyOf"].empty();
	const bool hasNot = spec.contains("not") && (spec["not"].is_object() || (spec["not"].is_array() && !spec["not"].empty()));

	if (!hasAllOf && !hasAnyOf && !hasNot)
	{
		throw std::invalid_argument("Composite recognizer requires at least one of 'allOf', 'anyOf', or 'not'");
	}

	std::optional<MatchResult> primaryMatch;

	if (hasAllOf)
	{
		for (const auto& sub : spec["allOf"])
		{
			auto m = ctx.resolveRecognizer(sub, frame);
			if (!m.has_value())
			{
				return std::nullopt;
			}
			if (!primaryMatch.has_value())
			{
				primaryMatch = m;
			}
		}
	}

	if (hasAnyOf)
	{
		std::optional<MatchResult> anyMatch;
		for (const auto& sub : spec["anyOf"])
		{
			auto m = ctx.resolveRecognizer(sub, frame);
			if (m.has_value())
			{
				anyMatch = m;
				break;
			}
		}
		if (!anyMatch.has_value())
		{
			return std::nullopt;
		}
		if (!primaryMatch.has_value())
		{
			primaryMatch = anyMatch;
		}
	}

	if (hasNot)
	{
		const auto& notSpec = spec["not"];
		if (notSpec.is_object())
		{
			if (ctx.resolveRecognizer(notSpec, frame).has_value())
			{
				return std::nullopt;
			}
		}
		else if (notSpec.is_array())
		{
			for (const auto& sub : notSpec)
			{
				if (ctx.resolveRecognizer(sub, frame).has_value())
				{
					return std::nullopt;
				}
			}
		}
	}

	if (primaryMatch.has_value())
	{
		return primaryMatch;
	}

	MatchResult out;
	out.center = cv::Point(frame.cols / 2, frame.rows / 2);
	out.bounds = cv::Rect(0, 0, frame.cols, frame.rows);
	out.score = 1.0;
	out.label = "composite:not";
	return out;
}

std::optional<MatchResult> recognizeOcr(
	ExecutionContext& ctx,
	const nlohmann::json& spec,
	const cv::Mat& frame)
{
	if (!ctx.ocr())
	{
		throw std::invalid_argument("OCR recognizer requested but no OCR engine is configured");
	}

	cv::Point roiOffset(0, 0);
	cv::Mat targetImg = spec.contains("roi") ? VisionEngine::applyRoi(frame, spec["roi"], roiOffset) : frame;
	if (targetImg.empty())
	{
		return std::nullopt;
	}

	const std::string ocrConfig = stepStrOrDefault(ctx, spec, "ocrConfig", ctx.config().ocrConfig);
	const std::string targetText = spec.value("text", spec.value("target", std::string{}));
	const double minScore = spec.value("minScore", 0.5);
	const bool useRegex = spec.value("regex", false);

	const auto results = ctx.recognizeText(targetImg, ocrConfig);

	nlohmann::json ocrList = nlohmann::json::array();
	for (const auto& item : results)
	{
		const cv::Rect fullBounds(
			item.bounds.x + roiOffset.x,
			item.bounds.y + roiOffset.y,
			item.bounds.width,
			item.bounds.height);
		ocrList.push_back({
			{ "text", item.text },
			{ "score", item.score },
			{ "x", fullBounds.x + fullBounds.width / 2 },
			{ "y", fullBounds.y + fullBounds.height / 2 },
			{ "bounds", {
				{ "x", fullBounds.x },
				{ "y", fullBounds.y },
				{ "w", fullBounds.width },
				{ "h", fullBounds.height }
			} }
		});
	}
	ctx.state()["_lastOcrResults"] = std::move(ocrList);

	if (targetText.empty())
	{
		const auto it = std::find_if(results.begin(), results.end(),
			[minScore](const auto& r) { return r.score >= minScore; });
		if (it == results.end()) return std::nullopt;
		const auto& first = *it;
		MatchResult out;
		out.bounds = cv::Rect(first.bounds.x + roiOffset.x, first.bounds.y + roiOffset.y, first.bounds.width, first.bounds.height);
		out.center = cv::Point(out.bounds.x + out.bounds.width / 2, out.bounds.y + out.bounds.height / 2);
		out.score = first.score;
		out.label = first.text;
		ctx.state()["_lastOcrText"] = first.text;
		return out;
	}

	std::optional<std::regex> pattern;
	if (useRegex)
	{
		try
		{
			pattern.emplace(targetText);
		}
		catch (const std::regex_error& ex)
		{
			throw std::invalid_argument(std::string("Invalid OCR regex '") + targetText + "': " + ex.what());
		}
	}

	for (const auto& item : results)
	{
		if (item.score < minScore) continue;
		const bool matched = useRegex
			? std::regex_search(item.text, *pattern)
			: (item.text.find(targetText) != std::string::npos);

		if (matched)
		{
			MatchResult out;
			out.bounds = cv::Rect(item.bounds.x + roiOffset.x, item.bounds.y + roiOffset.y, item.bounds.width, item.bounds.height);
			out.center = cv::Point(out.bounds.x + out.bounds.width / 2, out.bounds.y + out.bounds.height / 2);
			out.score = item.score;
			out.label = item.text;
			ctx.state()["_lastOcrText"] = item.text;
			ctx.logInfo("OCR matched '" + item.text + "' at (" + std::to_string(out.center.x) + "," + std::to_string(out.center.y) + ")");
			return out;
		}
	}

	return std::nullopt;
}

std::optional<MatchResult> recognizeDirect(
	ExecutionContext& ctx,
	const nlohmann::json& spec,
	const cv::Mat& /*frame*/)
{
	const cv::Size sz = ctx.screenSize();
	if (sz.empty()) throw std::runtime_error("Cannot determine target size");
	MatchResult out;
	out.score = 1.0;

	if (spec.contains("box") && spec["box"].is_array() && spec["box"].size() == 4)
	{
		int x1 = ctx.resolveX(spec["box"][0], sz.width);
		int y1 = ctx.resolveY(spec["box"][1], sz.height);
		int x2 = ctx.resolveX(spec["box"][2], sz.width);
		int y2 = ctx.resolveY(spec["box"][3], sz.height);
		if (x2 < x1) std::swap(x1, x2);
		if (y2 < y1) std::swap(y1, y2);
		if (x2 < 0 || y2 < 0 || x1 >= sz.width || y1 >= sz.height)
			throw std::invalid_argument("Direct box outside screen");
		x1 = std::max(0, x1);
		y1 = std::max(0, y1);
		x2 = std::min(sz.width - 1, x2);
		y2 = std::min(sz.height - 1, y2);
		out.targetKind = ctx.config().humanizeInput && spec.value("random", true)
			? TargetKind::RandomBox : TargetKind::Exact;
		out.center = cv::Point(x1 + (x2 - x1) / 2, y1 + (y2 - y1) / 2);
		out.bounds = cv::Rect(x1, y1, x2 - x1 + 1, y2 - y1 + 1);
		return out;
	}

	if (spec.contains("x") && spec.contains("y"))
	{
		const bool pixels = spec.value("unit", "") == "px";
		const int px = pixels ? spec.at("x").get<int>() : ctx.resolveX(spec["x"], sz.width);
		const int py = pixels ? spec.at("y").get<int>() : ctx.resolveY(spec["y"], sz.height);
		out.targetKind = TargetKind::DirectPoint;
		out.center = cv::Point(px, py);
		if (!pixels && px == sz.width && spec["x"].get<double>() <= 1.0) --out.center.x;
		if (!pixels && py == sz.height && spec["y"].get<double>() <= 1.0) --out.center.y;
		out.bounds = cv::Rect(out.center, cv::Size(1, 1));
		return out;
	}

	throw std::invalid_argument("Direct recognizer requires either 'x'/'y' or 'box': [x1, y1, x2, y2]");
}

// ---------- Built-in Actions ----------

std::optional<MatchResult> resolveStepTarget(ExecutionContext& ctx, const nlohmann::json& step)
{
	// The selected guard supplies the target unless a distinct recognizer was requested.
	if (step.contains("when") && (!step.contains("recognizer") || step["recognizer"] == step["when"]))
		return ctx.lastMatch();
	if (!step.contains("recognizer") || !step["recognizer"].is_object())
	{
		throw std::invalid_argument("Step missing 'recognizer' object");
	}
	const int timeoutMs = stepIntOrDefault(ctx, step, "timeoutMs", 0);
	const int intervalMs = stepIntOrDefault(ctx, step, "intervalMs", 500);
	return ctx.waitResolveRecognizer(step["recognizer"], timeoutMs, intervalMs);
}

ActionResult actionNoop(ExecutionContext& ctx, const nlohmann::json& step)
{
	const int delayMs = step.value("delayMs", step.value("afterDelayMs", 0));
	if (delayMs > 0 && !ctx.sleepMs(delayMs))
	{
		return ActionResult::failed();
	}
	return ActionResult::succeeded();
}

ActionResult actionClickCommon(ExecutionContext& ctx, const nlohmann::json& step, const std::string& mode)
{
	auto target = resolveStepTarget(ctx, step);
	if (!target)
	{
		return ActionResult::timeout();
	}

	cv::Point offset;

	const nlohmann::json* offsetNode = nullptr;
	if (step.contains("offset") && step["offset"].is_array() && step["offset"].size() >= 2)
	{
		offsetNode = &step["offset"];
	}
	else if (step.contains("params") && step["params"].is_object() &&
		step["params"].contains("offset") && step["params"]["offset"].is_array() &&
		step["params"]["offset"].size() >= 2)
	{
		offsetNode = &step["params"]["offset"];
	}

	if (offsetNode && (*offsetNode)[0].is_number() && (*offsetNode)[1].is_number())
	{
		offset.x = static_cast<int>(std::round((*offsetNode)[0].get<double>()));
		offset.y = static_cast<int>(std::round((*offsetNode)[1].get<double>()));
	}

	const int beforeMs = step.value("beforeDelayMs", 0);
	if (beforeMs > 0 && !ctx.sleepMs(beforeMs)) return ActionResult::failed();

	const int repeat = std::max(1, step.value("repeat", 1));
	const int repeatIntervalMs = std::max(0, step.value("repeatIntervalMs", 200));

	for (int i = 0; i < repeat; ++i)
	{
		const auto kind = mode == "longClick" ? ClickKind::Long :
			mode == "doubleClick" ? ClickKind::Double : ClickKind::Single;
		ctx.clickTarget(*target, step, kind, offset);

		if (i + 1 < repeat && repeatIntervalMs > 0)
		{
			if (!ctx.sleepMs(repeatIntervalMs)) return ActionResult::failed();
		}
	}

	const int afterMs = step.value("afterDelayMs", 0);
	if (afterMs > 0 && !ctx.sleepMs(afterMs)) return ActionResult::failed();

	if (ctx.config().debugSaveScreenshots)
	{
		ctx.saveDebugScreenshot(ctx.capture(), mode);
	}
	return ActionResult::succeeded();
}

ActionResult actionWaitFor(ExecutionContext& ctx, const nlohmann::json& step)
{
	auto target = resolveStepTarget(ctx, step);
	if (!target)
	{
		return ActionResult::timeout();
	}
	const int afterMs = step.value("afterDelayMs", 0);
	if (afterMs > 0 && !ctx.sleepMs(afterMs)) return ActionResult::failed();
	return ActionResult::succeeded();
}

ActionResult actionWaitVanish(ExecutionContext& ctx, const nlohmann::json& step)
{
	if (!step.contains("recognizer") || !step["recognizer"].is_object())
	{
		ctx.logError("waitVanish missing 'recognizer' object");
		return ActionResult::failed();
	}

	nlohmann::json invertedSpec = step["recognizer"];
	invertedSpec["invert"] = !invertedSpec.value("invert", false);

	const int timeoutMs = stepIntOrDefault(ctx, step, "timeoutMs", 0);
	const int intervalMs = stepIntOrDefault(ctx, step, "intervalMs", 500);

	auto res = ctx.waitResolveRecognizer(invertedSpec, timeoutMs, intervalMs);
	if (!res)
	{
		return ActionResult::timeout();
	}

	const int afterMs = step.value("afterDelayMs", 0);
	if (afterMs > 0 && !ctx.sleepMs(afterMs)) return ActionResult::failed();
	return ActionResult::succeeded();
}

ActionResult actionSwipe(ExecutionContext& ctx, const nlohmann::json& step, bool isDrag)
{
	const nlohmann::json& params = step.contains("params") && step["params"].is_object() ? step["params"] : step;
	const cv::Size sz = ctx.screenSize();

	int x1 = 0, y1 = 0, x2 = 0, y2 = 0;
	if (params.contains("from") && params["from"].is_array() && params["from"].size() == 2 &&
		params.contains("to") && params["to"].is_array() && params["to"].size() == 2)
	{
		x1 = ctx.resolveX(params["from"][0], sz.width);
		y1 = ctx.resolveY(params["from"][1], sz.height);
		x2 = ctx.resolveX(params["to"][0], sz.width);
		y2 = ctx.resolveY(params["to"][1], sz.height);
	}
	else
	{
		x1 = ctx.resolveX(params.value("x1", 0), sz.width);
		y1 = ctx.resolveY(params.value("y1", 0), sz.height);
		x2 = ctx.resolveX(params.value("x2", 0), sz.width);
		y2 = ctx.resolveY(params.value("y2", 0), sz.height);
	}

	int durationMs = params.value("durationMs", isDrag ? 500 : 300);

	if (ctx.config().humanizeInput && params.contains("jitter") && params["jitter"].is_object())
	{
		const auto& j = params["jitter"];
		const int jx = j.value("x", 0);
		const int jy = j.value("y", 0);
		const int jd = j.value("durationMs", 0);
		if (jx > 0)
		{
			x1 += Random::rangeInt(-jx, jx);
			x2 += Random::rangeInt(-jx, jx);
		}
		if (jy > 0)
		{
			y1 += Random::rangeInt(-jy, jy);
			y2 += Random::rangeInt(-jy, jy);
		}
		if (jd > 0)
		{
			durationMs = std::max(80, durationMs + Random::rangeInt(-jd, jd));
		}
	}

	if (sz.width > 0 && sz.height > 0)
	{
		x1 = std::clamp(x1, 0, sz.width - 1);
		x2 = std::clamp(x2, 0, sz.width - 1);
		y1 = std::clamp(y1, 0, sz.height - 1);
		y2 = std::clamp(y2, 0, sz.height - 1);
	}

	const int beforeMs = step.value("beforeDelayMs", 0);
	if (beforeMs > 0 && !ctx.sleepMs(beforeMs)) return ActionResult::failed();

	if (isDrag)
	{
		ctx.controller().drag(x1, y1, x2, y2, durationMs);
	}
	else
	{
		ctx.controller().swipe(x1, y1, x2, y2, durationMs);
	}

	const int afterMs = step.value("afterDelayMs", 0);
	if (afterMs > 0 && !ctx.sleepMs(afterMs)) return ActionResult::failed();
	return ActionResult::succeeded();
}

ActionResult actionKeyPress(ExecutionContext& ctx, const nlohmann::json& step)
{
	const nlohmann::json& params = step.contains("params") && step["params"].is_object() ? step["params"] : step;
	const std::string key = params.value("key", step.value("key", std::string{}));
	if (key.empty())
	{
		ctx.logError("keyPress requires 'key' field");
		return ActionResult::failed();
	}

	if (step.contains("recognizer") && step["recognizer"].is_object())
	{
		if (!resolveStepTarget(ctx, step).has_value())
		{
			return ActionResult::timeout();
		}
	}

	const int beforeMs = step.value("beforeDelayMs", params.value("beforeDelayMs", 0));
	if (beforeMs > 0 && !ctx.sleepMs(beforeMs)) return ActionResult::failed();

	ctx.controller().keyPress(key);

	const int afterMs = step.value("afterDelayMs", params.value("afterDelayMs", 0));
	if (afterMs > 0 && !ctx.sleepMs(afterMs)) return ActionResult::failed();
	return ActionResult::succeeded();
}

ActionResult actionInputText(ExecutionContext& ctx, const nlohmann::json& step)
{
	const nlohmann::json& params = step.contains("params") && step["params"].is_object() ? step["params"] : step;
	if (!params.contains("text") && !step.contains("text"))
	{
		ctx.logError("inputText requires 'text' field");
		return ActionResult::failed();
	}
	const std::string text = params.contains("text") && params["text"].is_string()
		? params["text"].get<std::string>()
		: step.value("text", std::string{});

	if (step.contains("recognizer") && step["recognizer"].is_object())
	{
		auto target = resolveStepTarget(ctx, step);
		if (!target.has_value())
		{
			return ActionResult::timeout();
		}
		if (step.value("click", params.value("click", false)))
		{
			ctx.clickTarget(*target, step);
		}
	}

	const int beforeMs = step.value("beforeDelayMs", params.value("beforeDelayMs", 0));
	if (beforeMs > 0 && !ctx.sleepMs(beforeMs)) return ActionResult::failed();

	const bool clearFirst = params.value("clearFirst", step.value("clearFirst", false));
	if (clearFirst)
	{
		ctx.controller().keyPress("ctrl+a");
		ctx.controller().keyPress("backspace");
	}

	ctx.controller().inputText(text);

	const int afterMs = step.value("afterDelayMs", params.value("afterDelayMs", 0));
	if (afterMs > 0 && !ctx.sleepMs(afterMs)) return ActionResult::failed();
	return ActionResult::succeeded();
}

ActionResult actionLoop(ExecutionContext& ctx, const nlohmann::json& step)
{
	const nlohmann::json& params = step.contains("params") && step["params"].is_object() ? step["params"] : step;
	std::string id = params.value("id", step.value("id", std::string{}));
	if (id.empty())
	{
		id = ctx.state().value("_currentStepId", std::string("default"));
	}

	const int count = params.value("count", step.value("count", 1));
	const std::string stateKey = "_loop_" + id;
	const int current = ctx.state().value(stateKey, 0);

	if (current < count)
	{
		ctx.state()[stateKey] = current + 1;
		const nlohmann::json& bodyNode = step.contains("body")
			? step["body"]
			: (params.contains("body") ? params["body"] : nlohmann::json());
		const auto bodySteps = jsonStringList(bodyNode);
		if (bodySteps.empty())
		{
			ctx.logError("loop step '" + id + "' missing 'body' target");
			return ActionResult::failed();
		}
		return ActionResult::jumpTo(bodySteps);
	}

	if (params.value("reset", step.value("reset", false)))
	{
		ctx.state()[stateKey] = 0;
	}

	return ActionResult::succeeded();
}

ActionResult actionOcr(ExecutionContext& ctx, const nlohmann::json& step)
{
	auto target = resolveStepTarget(ctx, step);
	if (!target)
	{
		return ActionResult::timeout();
	}

	if (step.contains("saveAs") && step["saveAs"].is_string())
	{
		ctx.state()[step["saveAs"].get<std::string>()] = target->label;
	}

	if (step.value("click", false))
	{
		const int beforeMs = step.value("beforeDelayMs", 0);
		if (beforeMs > 0 && !ctx.sleepMs(beforeMs)) return ActionResult::failed();
		ctx.clickTarget(*target, step);
	}

	const int afterMs = step.value("afterDelayMs", 0);
	if (afterMs > 0 && !ctx.sleepMs(afterMs)) return ActionResult::failed();
	return ActionResult::succeeded();
}

ActionResult actionCallTask(ExecutionContext& ctx, const nlohmann::json& step)
{
	const nlohmann::json& params = step.contains("params") && step["params"].is_object() ? step["params"] : step;
	std::string file = params.value("file", std::string{});
	if (file.empty())
	{
		ctx.logError("callTask missing 'file' field");
		return ActionResult::failed();
	}

	std::filesystem::path filePath(file);
	if (filePath.extension().empty())
	{
		filePath += ".json";
	}
	if (!filePath.has_parent_path())
	{
		filePath = std::filesystem::path("tasks") / filePath;
	}

	const std::string entry = params.value("entry", std::string{});
	const int currentDepth = ctx.state().value("_depth", 0);
	if (!ctx.engine().runTaskFile(filePath, entry, currentDepth + 1))
	{
		return ActionResult::failed();
	}

	const int afterMs = step.value("afterDelayMs", 0);
	if (afterMs > 0 && !ctx.sleepMs(afterMs)) return ActionResult::failed();
	return ActionResult::succeeded();
}

ActionResult actionSetVar(ExecutionContext& ctx, const nlohmann::json& step)
{
	const nlohmann::json& params = step.contains("params") && step["params"].is_object() ? step["params"] : step;
	const std::string key = params.value("key", std::string{});
	if (key.empty() || !params.contains("value"))
	{
		ctx.logError("setVar requires 'key' and 'value'");
		return ActionResult::failed();
	}
	ctx.state()[key] = params["value"];
	return ActionResult::succeeded();
}

ActionResult actionBranch(ExecutionContext& ctx, const nlohmann::json& step)
{
	bool cond = false;
	if (step.contains("recognizer") && step["recognizer"].is_object())
	{
		cond = resolveStepTarget(ctx, step).has_value();
	}
	else if (step.contains("var") && step["var"].is_string())
	{
		const std::string key = step["var"].get<std::string>();
		if (ctx.state().contains(key))
		{
			const auto& actual = ctx.state()[key];
			if (step.contains("equals"))
			{
				cond = (actual == step["equals"]);
			}
			else if (actual.is_boolean())
			{
				cond = actual.get<bool>();
			}
			else
			{
				cond = !actual.is_null() && !(actual.is_string() && actual.get<std::string>().empty());
			}
		}
	}

	const char* branchKey = cond ? "onTrue" : "onFalse";
	if (step.contains(branchKey))
	{
		return ActionResult::jumpTo(jsonStringList(step[branchKey]));
	}
	return cond ? ActionResult::succeeded() : ActionResult::failed();
}

ActionResult actionScreenshot(ExecutionContext& ctx, const nlohmann::json& step)
{
	const nlohmann::json& params = step.contains("params") && step["params"].is_object() ? step["params"] : step;
	cv::Mat frame = ctx.capture();
	if (frame.empty())
	{
		ctx.logError("screenshot action failed: empty frame");
		return ActionResult::failed();
	}

	cv::Mat targetImg = frame;
	const nlohmann::json* roiNode = nullptr;
	if (params.contains("roi") && params["roi"].is_object())
	{
		roiNode = &params["roi"];
	}
	else if (step.contains("roi") && step["roi"].is_object())
	{
		roiNode = &step["roi"];
	}
	if (roiNode)
	{
		cv::Point offset(0, 0);
		targetImg = VisionEngine::applyRoi(frame, *roiNode, offset);
		if (targetImg.empty())
		{
			ctx.logError("screenshot action failed: invalid ROI");
			return ActionResult::failed();
		}
	}

	std::filesystem::path outPath;
	const std::string explicitPath = params.value("path", step.value("path", std::string{}));
	if (!explicitPath.empty())
	{
		outPath = std::filesystem::path(explicitPath);
	}
	else
	{
		std::string tag = params.value("tag", step.value("tag", std::string("screenshot")));
		if (tag.empty()) tag = "screenshot";
		if (tag.size() < 4 || tag.substr(tag.size() - 4) != ".png")
		{
			tag += ".png";
		}
		outPath = std::filesystem::path(ctx.config().artifactsDir) / "screenshots" / tag;
	}

	std::error_code ec;
	if (outPath.has_parent_path())
	{
		std::filesystem::create_directories(outPath.parent_path(), ec);
	}

	if (!cv::imwrite(outPath.string(), targetImg))
	{
		ctx.logError("screenshot action failed to write: " + outPath.string());
		return ActionResult::failed();
	}

	ctx.state()["_lastScreenshotPath"] = outPath.string();
	if (step.contains("saveAs") && step["saveAs"].is_string())
	{
		ctx.state()[step["saveAs"].get<std::string>()] = outPath.string();
	}

	const int afterMs = step.value("afterDelayMs", params.value("afterDelayMs", 0));
	if (afterMs > 0 && !ctx.sleepMs(afterMs)) return ActionResult::failed();
	return ActionResult::succeeded();
}

ActionResult actionLog(ExecutionContext& ctx, const nlohmann::json& step)
{
	const nlohmann::json& params = step.contains("params") && step["params"].is_object() ? step["params"] : step;
	const std::string rawMsg = params.value("message", step.value("message", std::string{}));
	const std::string level = params.value("level", step.value("level", std::string("info")));
	const std::string msg = interpolateStateVars(rawMsg, ctx.state());

	if (level == "error")
	{
		ctx.logError(msg);
	}
	else if (level == "warn" || level == "warning")
	{
		ctx.logWarn(msg);
	}
	else if (level == "debug")
	{
		ctx.logDebug(msg);
	}
	else
	{
		ctx.logInfo(msg);
	}
	return ActionResult::succeeded();
}

ActionResult actionStop(ExecutionContext& ctx, const nlohmann::json& step)
{
	const nlohmann::json& params = step.contains("params") && step["params"].is_object() ? step["params"] : step;
	const bool success = params.value("success", step.value("success", true));
	const std::string rawMsg = params.value("message", step.value("message", std::string{}));
	const std::string msg = interpolateStateVars(rawMsg, ctx.state());

	if (!msg.empty())
	{
		if (success) ctx.logInfo(msg);
		else ctx.logWarn(msg);
	}

	ctx.state()["_stopWorkflow"] = true;
	ctx.state()["_stopSuccess"] = success;
	ctx.state()["_stopMessage"] = msg;
	return success ? ActionResult::succeeded() : ActionResult::failed();
}

} // namespace

void registerBuiltinActions(ActionRegistry& registry)
{
	// Built-in recognizers
	registry.registerRecognizer("template", recognizeTemplate);
	registry.registerRecognizer("multi_template", recognizeMultiTemplate);
	registry.registerRecognizer("color", recognizeColor);
	registry.registerRecognizer("pixel", recognizePixel);
	registry.registerRecognizer("composite", recognizeComposite);
	registry.registerRecognizer("ocr", recognizeOcr);
	registry.registerRecognizer("direct", recognizeDirect);

	// Built-in generic actions
	registry.registerAction("noop", actionNoop);
	registry.registerAction("goto", navigateToPage);
	registry.registerAction("click", [](ExecutionContext& ctx, const nlohmann::json& step) {
		return actionClickCommon(ctx, step, "click");
	});
	registry.registerAction("doubleClick", [](ExecutionContext& ctx, const nlohmann::json& step) {
		return actionClickCommon(ctx, step, "doubleClick");
	});
	registry.registerAction("longClick", [](ExecutionContext& ctx, const nlohmann::json& step) {
		return actionClickCommon(ctx, step, "longClick");
	});
	registry.registerAction("waitFor", actionWaitFor);
	registry.registerAction("waitVanish", actionWaitVanish);
	registry.registerAction("swipe", [](ExecutionContext& ctx, const nlohmann::json& step) {
		return actionSwipe(ctx, step, false);
	});
	registry.registerAction("drag", [](ExecutionContext& ctx, const nlohmann::json& step) {
		return actionSwipe(ctx, step, true);
	});
	registry.registerAction("keyPress", actionKeyPress);
	registry.registerAction("inputText", actionInputText);
	registry.registerAction("loop", actionLoop);
	registry.registerAction("ocr", actionOcr);
	registry.registerAction("callTask", actionCallTask);
	registry.registerAction("setVar", actionSetVar);
	registry.registerAction("branch", actionBranch);
	registry.registerAction("screenshot", actionScreenshot);
	registry.registerAction("log", actionLog);
	registry.registerAction("stop", actionStop);
}

} // namespace ase
