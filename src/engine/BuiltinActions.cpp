#include "ase/BuiltinActions.hpp"

#include <algorithm>
#include <filesystem>
#include <regex>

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

// ---------- Built-in Recognizers ----------

std::optional<MatchResult> recognizeTemplate(
	ExecutionContext& ctx,
	const nlohmann::json& spec,
	const cv::Mat& frame)
{
	const std::string tplPath = spec.value("template", std::string{});
	if (tplPath.empty())
	{
		ctx.logError("Template recognizer missing 'template' field");
		return std::nullopt;
	}

	TemplateMatchOptions opts;
	opts.threshold = spec.value("threshold", 0.89);
	opts.matchMethod = spec.contains("method")
		? parseTemplateMatchMethod(spec["method"], cv::TM_CCOEFF_NORMED)
		: cv::TM_CCOEFF_NORMED;
	opts.baseWidth = spec.contains("baseWidth")
		? spec["baseWidth"].get<int>()
		: stepIntOrDefault(ctx, spec, "baseWidth", ctx.config().baseWidth);
	if (spec.contains("roi") && spec["roi"].is_object())
	{
		opts.roi = spec["roi"];
	}

	auto match = ctx.vision().matchTemplate(frame, tplPath, opts);
	if (match)
	{
		ctx.logDebug("Template matched '" + tplPath + "' score=" + std::to_string(match->score)
			+ " at (" + std::to_string(match->center.x) + "," + std::to_string(match->center.y) + ")");
	}
	return match;
}

std::optional<MatchResult> recognizeOcr(
	ExecutionContext& ctx,
	const nlohmann::json& spec,
	const cv::Mat& frame)
{
	if (!ctx.ocr())
	{
		ctx.logError("OCR recognizer requested but no OCR engine is configured");
		return std::nullopt;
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

	const auto results = ctx.ocr()->recognize(targetImg, ocrConfig);
	if (targetText.empty())
	{
		if (results.empty()) return std::nullopt;
		const auto& first = results.front();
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
			ctx.logError(std::string("Invalid OCR regex '") + targetText + "': " + ex.what());
			return std::nullopt;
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
		const bool random = spec.value("random", true);
		const int px = random ? Random::rangeInt(x1, x2) : (x1 + x2) / 2;
		const int py = random ? Random::rangeInt(y1, y2) : (y1 + y2) / 2;
		out.center = cv::Point(px, py);
		out.bounds = cv::Rect(x1, y1, std::max(1, x2 - x1), std::max(1, y2 - y1));
		return out;
	}

	if (spec.contains("x") && spec.contains("y"))
	{
		const int px = ctx.resolveX(spec["x"], sz.width);
		const int py = ctx.resolveY(spec["y"], sz.height);
		out.center = cv::Point(px, py);
		out.bounds = cv::Rect(px, py, 1, 1);
		return out;
	}

	ctx.logError("Direct recognizer requires either 'x'/'y' or 'box': [x1, y1, x2, y2]");
	return std::nullopt;
}

// ---------- Built-in Actions ----------

std::optional<MatchResult> resolveStepTarget(ExecutionContext& ctx, const nlohmann::json& step)
{
	if (!step.contains("recognizer") || !step["recognizer"].is_object())
	{
		ctx.logError("Step missing 'recognizer' object");
		return std::nullopt;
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
		return ActionResult::failed();
	}

	const int beforeMs = step.value("beforeDelayMs", 0);
	if (beforeMs > 0 && !ctx.sleepMs(beforeMs)) return ActionResult::failed();

	if (mode == "click")
	{
		ctx.controller().click(target->center.x, target->center.y);
	}
	else if (mode == "doubleClick")
	{
		ctx.controller().doubleClick(target->center.x, target->center.y);
	}
	else if (mode == "longClick")
	{
		const int durationMs = step.value("durationMs", 1000);
		ctx.controller().longClick(target->center.x, target->center.y, durationMs);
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
		return ActionResult::failed();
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

	if (params.contains("jitter") && params["jitter"].is_object())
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

ActionResult actionOcr(ExecutionContext& ctx, const nlohmann::json& step)
{
	auto target = resolveStepTarget(ctx, step);
	if (!target)
	{
		return ActionResult::failed();
	}

	if (step.contains("saveAs") && step["saveAs"].is_string())
	{
		ctx.state()[step["saveAs"].get<std::string>()] = target->label;
	}

	if (step.value("click", false))
	{
		const int beforeMs = step.value("beforeDelayMs", 0);
		if (beforeMs > 0 && !ctx.sleepMs(beforeMs)) return ActionResult::failed();
		ctx.controller().click(target->center.x, target->center.y);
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

} // namespace

void registerBuiltinActions(ActionRegistry& registry)
{
	// Built-in recognizers
	registry.registerRecognizer("template", recognizeTemplate);
	registry.registerRecognizer("ocr", recognizeOcr);
	registry.registerRecognizer("direct", recognizeDirect);

	// Built-in generic actions
	registry.registerAction("noop", actionNoop);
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
	registry.registerAction("swipe", [](ExecutionContext& ctx, const nlohmann::json& step) {
		return actionSwipe(ctx, step, false);
	});
	registry.registerAction("drag", [](ExecutionContext& ctx, const nlohmann::json& step) {
		return actionSwipe(ctx, step, true);
	});
	registry.registerAction("ocr", actionOcr);
	registry.registerAction("callTask", actionCallTask);
	registry.registerAction("setVar", actionSetVar);
	registry.registerAction("branch", actionBranch);
}

} // namespace ase
