#include <atomic>
#include <cassert>
#ifdef NDEBUG
#error "ase_tests requires active assertions"
#endif
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iostream>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <tuple>
#include <vector>

#include <opencv2/imgcodecs.hpp>
#include <opencv2/imgproc.hpp>

#include "ase/ActionRegistry.hpp"
#include "ase/ControllerFactory.hpp"
#include "ase/CachedController.hpp"
#include "ase/PaddleOcrClient.hpp"
#include "ase/EventBus.hpp"
#include "ase/FrameCache.hpp"
#include "ase/IController.hpp"
#include "ase/IOcrEngine.hpp"
#include "ase/Logger.hpp"
#include "ase/TaskControl.hpp"
#include "ase/TaskEngine.hpp"
#include "ase/Vision.hpp"

namespace
{

class MockController : public ase::IController
{
public:
	cv::Mat frame;
	std::vector<cv::Point> clicks;
	std::vector<std::tuple<int, int, int, int, int>> swipes;
	std::vector<std::string> keysPressed;
	std::vector<std::string> textsInput;
	std::function<void(int, int)> onClick;
	std::function<cv::Mat()> onCapture;

	explicit MockController(cv::Mat img)
		: frame(std::move(img))
	{
	}

	std::string backendName() const override { return "mock"; }
	bool connected = true;
	bool isConnected() const override { return connected; }
	cv::Mat captureScreen() override
	{
		if (onCapture) return onCapture();
		return frame.clone();
	}
	void click(int x, int y) override
	{
		clicks.emplace_back(x, y);
		if (onClick) onClick(x, y);
	}
	void doubleClick(int x, int y) override
	{
		clicks.emplace_back(x, y);
		clicks.emplace_back(x, y);
		if (onClick) onClick(x, y);
	}
	void longClick(int x, int y, int) override
	{
		clicks.emplace_back(x, y);
		if (onClick) onClick(x, y);
	}
	void swipe(int x1, int y1, int x2, int y2, int dur) override { swipes.emplace_back(x1, y1, x2, y2, dur); }
	void drag(int x1, int y1, int x2, int y2, int dur) override { swipes.emplace_back(x1, y1, x2, y2, dur); }
	void keyPress(const std::string& key) override { keysPressed.push_back(key); }
	void inputText(const std::string& text) override { textsInput.push_back(text); }
	cv::Size screenSize() override { return frame.size(); }
};

class MockOcrEngine : public ase::IOcrEngine
{
public:
	std::vector<ase::OcrResult> cannedResults;
	int calls = 0;
	bool fail = false;

	bool ensureReady() override { return true; }
	bool isReady() const override { return true; }
	std::vector<ase::OcrResult> recognize(const cv::Mat&, const std::string&) override
	{
		++calls;
		if (fail) throw std::runtime_error("transport failure");
		return cannedResults;
	}
};

cv::Mat makePatternTemplate(int w, int h)
{
	cv::Mat tpl(h, w, CV_8UC3, cv::Scalar(20, 30, 40));
	cv::rectangle(tpl, cv::Rect(2, 2, w - 4, h - 4), cv::Scalar(240, 200, 30), 2);
	cv::line(tpl, cv::Point(4, 4), cv::Point(w - 5, h - 5), cv::Scalar(40, 220, 90), 2);
	cv::circle(tpl, cv::Point(w / 2, h / 2), std::min(w, h) / 4, cv::Scalar(220, 60, 200), -1);
	return tpl;
}

void testVisionRoiScalingAndMultiMatch()
{
	// Create a 1920x1080 frame (1.5x of baseWidth=1280)
	cv::Mat frame(1080, 1920, CV_8UC3, cv::Scalar(15, 15, 15));
	cv::Mat baseTpl = makePatternTemplate(40, 40); // authored at 1280 width
	cv::Mat scaledTpl;
	cv::resize(baseTpl, scaledTpl, cv::Size(60, 60), 0, 0, cv::INTER_LINEAR);

	// Place icon inside a small ROI (x=[960..1440], y=[540..810]) at (1100, 620)
	scaledTpl.copyTo(frame(cv::Rect(1100, 620, 60, 60)));
	// Place second copy at (1250, 680)
	scaledTpl.copyTo(frame(cv::Rect(1250, 680, 60, 60)));

	ase::VisionEngine vision;
	ase::TemplateMatchOptions opts;
	opts.threshold = 0.90;
	opts.matchMethod = cv::TM_CCOEFF_NORMED;
	opts.baseWidth = 1280;
	opts.roi = nlohmann::json{ { "x", 0.5 }, { "y", 0.5 }, { "w", 0.25 }, { "h", 0.25 } };

	auto single = vision.matchTemplate(frame, baseTpl, opts);
	assert(single.has_value());
	// Center of either copy: (1130, 650) or (1280, 710)
	const bool nearFirst = std::abs(single->center.x - 1130) <= 2 && std::abs(single->center.y - 650) <= 2;
	const bool nearSecond = std::abs(single->center.x - 1280) <= 2 && std::abs(single->center.y - 710) <= 2;
	assert(nearFirst || nearSecond);

	auto multi = vision.matchTemplateMulti(frame, baseTpl, opts);
	assert(multi.size() == 2);

	// Verify grayscale option
	ase::TemplateMatchOptions grayOpts = opts;
	grayOpts.grayscale = true;
	auto grayMatch = vision.matchTemplate(frame, baseTpl, grayOpts);
	assert(grayMatch.has_value());

	// Verify TM_SQDIFF_NORMED (lower-is-better)
	ase::TemplateMatchOptions sqOpts = opts;
	sqOpts.matchMethod = cv::TM_SQDIFF_NORMED;
	sqOpts.threshold = 0.05;
	auto sqMatch = vision.matchTemplate(frame, baseTpl, sqOpts);
	assert(sqMatch.has_value());
	assert(sqMatch->score <= 0.05);

	// Verify frameDiff
	assert(ase::VisionEngine::frameDiff(frame, frame) == 0.0);
	cv::Mat white(1080, 1920, CV_8UC3, cv::Scalar(255, 255, 255));
	assert(ase::VisionEngine::frameDiff(frame, white) > 200.0);

	// Verify diagnostic overlay rendering
	cv::Mat overlayOk = ase::VisionEngine::renderDiagnosticOverlay(frame, opts.roi, single, "step_ok");
	assert(!overlayOk.empty() && overlayOk.size() == frame.size());
	cv::Mat overlayMiss = ase::VisionEngine::renderDiagnosticOverlay(frame, opts.roi, std::nullopt, "step_miss");
	assert(!overlayMiss.empty() && overlayMiss.size() == frame.size());

	std::cout << "[PASS] testVisionRoiScalingAndMultiMatch\n";
}

void testAlphaMaskTemplateMatch()
{
	// Create a busy checkerboard background
	cv::Mat frame(300, 400, CV_8UC3, cv::Scalar(20, 20, 20));
	for (int y = 0; y < frame.rows; y += 10)
	{
		for (int x = 0; x < frame.cols; x += 10)
		{
			if (((x / 10) + (y / 10)) % 2 == 0)
			{
				cv::rectangle(frame, cv::Rect(x, y, 10, 10), cv::Scalar(180, 90, 40), cv::FILLED);
			}
		}
	}

	// Draw a distinctive bright yellow circle at (200, 150) radius 16
	const cv::Point targetCenter(200, 150);
	cv::circle(frame, targetCenter, 16, cv::Scalar(30, 230, 240), cv::FILLED);
	cv::circle(frame, targetCenter, 8, cv::Scalar(240, 40, 40), cv::FILLED);

	// Build a 40x40 RGBA template whose transparent corners contain bright magenta noise
	// so unmasked matching would be disturbed, while alpha-masked matching ignores corners.
	cv::Mat rgbaTpl(40, 40, CV_8UC4, cv::Scalar(255, 0, 255, 0));
	cv::circle(rgbaTpl, cv::Point(20, 20), 16, cv::Scalar(30, 230, 240, 255), cv::FILLED);
	cv::circle(rgbaTpl, cv::Point(20, 20), 8, cv::Scalar(240, 40, 40, 255), cv::FILLED);

	const auto tmpPath = std::filesystem::temp_directory_path() / "ase_test_alpha_tpl.png";
	const bool wroteTemplate = cv::imwrite(tmpPath.string(), rgbaTpl);
	assert(wroteTemplate);

	ase::VisionEngine vision;
	ase::TemplateMatchOptions opts;
	opts.baseWidth = 0; // disable scaling
	opts.useMask = true;
	opts.matchMethod = cv::TM_CCORR_NORMED;
	opts.threshold = 0.95;

	auto res = vision.matchTemplate(frame, tmpPath.string(), opts);
	assert(res.has_value());
	assert(std::abs(res->center.x - targetCenter.x) <= 2);
	assert(std::abs(res->center.y - targetCenter.y) <= 2);

	// Also verify TM_SQDIFF with mask
	ase::TemplateMatchOptions sqOpts = opts;
	sqOpts.matchMethod = cv::TM_SQDIFF;
	sqOpts.threshold = 10000.0;
	auto sqRes = vision.matchTemplate(frame, tmpPath.string(), sqOpts);
	assert(sqRes.has_value());
	assert(std::abs(sqRes->center.x - targetCenter.x) <= 2);
	assert(std::abs(sqRes->center.y - targetCenter.y) <= 2);

	// Graceful fallback when method does not support mask (must not throw)
	ase::TemplateMatchOptions fallbackOpts = opts;
	fallbackOpts.matchMethod = cv::TM_CCOEFF_NORMED;
	fallbackOpts.threshold = 0.1;
	(void)vision.matchTemplate(frame, tmpPath.string(), fallbackOpts);

	std::error_code ec;
	std::filesystem::remove(tmpPath, ec);
	std::cout << "[PASS] testAlphaMaskTemplateMatch\n";
}

void testColorHsvAndPixelAndInvertRecognizers()
{
	cv::Mat frame(400, 600, CV_8UC3, cv::Scalar(15, 15, 15));
	// Pure green block (BGR: 0, 255, 0 -> HSV: H=60, S=255, V=255) at (100, 100, 100, 100)
	cv::rectangle(frame, cv::Rect(100, 100, 100, 100), cv::Scalar(0, 255, 0), cv::FILLED);
	// Pure red block (BGR: 0, 0, 255 -> HSV: H=0, S=255, V=255) at (400, 200, 80, 80)
	cv::rectangle(frame, cv::Rect(400, 200, 80, 80), cv::Scalar(0, 0, 255), cv::FILLED);

	ase::VisionEngine vision;
	ase::ColorMatchOptions colorOpts;
	colorOpts.lowerHsv = cv::Scalar(45, 180, 180);
	colorOpts.upperHsv = cv::Scalar(75, 255, 255);
	colorOpts.minRatio = 0.20;
	colorOpts.roi = nlohmann::json{ { "x", 50 }, { "y", 50 }, { "w", 200 }, { "h", 200 }, { "unit", "px" } };

	auto colorRes = vision.matchColor(frame, colorOpts);
	assert(colorRes.has_value());
	assert(std::abs(colorRes->center.x - 150) <= 2);
	assert(std::abs(colorRes->center.y - 150) <= 2);
	assert(colorRes->score >= 0.24 && colorRes->score <= 0.26); // 10000 / 40000 = 0.25

	// Hue wrap-around test for red
	ase::ColorMatchOptions redOpts;
	redOpts.lowerHsv = cv::Scalar(170, 180, 180);
	redOpts.upperHsv = cv::Scalar(10, 255, 255);
	redOpts.minRatio = 0.02;
	auto redRes = vision.matchColor(frame, redOpts);
	assert(redRes.has_value());
	assert(std::abs(redRes->center.x - 440) <= 2);
	assert(std::abs(redRes->center.y - 240) <= 2);

	// Test color, pixel, and invert via ExecutionContext
	auto ctrl = std::make_shared<MockController>(frame);
	ase::InstanceConfig cfg;
	cfg.saveFailureSnapshots = false;
	ase::TaskControl::resetStop("color_pixel_inst");
	ase::TaskEngine engine(ctrl, cfg, "color_pixel_inst");

	const nlohmann::json colorSpec = {
		{ "type", "color" },
		{ "lower", { 45, 180, 180 } },
		{ "upper", { 75, 255, 255 } },
		{ "minRatio", 0.03 }
	};
	auto recColor = engine.context().resolveRecognizer(colorSpec);
	assert(recColor.has_value());
	assert(engine.context().state().contains("_lastMatch"));

	// Pixel recognizer: check green point (150, 150) RGB(0,255,0) and red point (440, 240) RGB(255,0,0)
	const nlohmann::json pixelSpec = {
		{ "type", "pixel" },
		{ "matchAll", true },
		{ "points", {
			{ { "x", 150 }, { "y", 150 }, { "rgb", { 0, 255, 0 } }, { "tolerance", 10 } },
			{ { "x", 440 }, { "y", 240 }, { "rgb", { 255, 0, 0 } }, { "tolerance", 10 } }
		} }
	};
	auto recPixel = engine.context().resolveRecognizer(pixelSpec);
	assert(recPixel.has_value());
	assert(recPixel->score == 1.0);

	// Pixel mismatch fails, and with invert=true succeeds!
	const nlohmann::json bluePixelSpec = {
		{ "type", "pixel" },
		{ "points", {
			{ { "x", 150 }, { "y", 150 }, { "rgb", { 0, 0, 255 } }, { "tolerance", 10 } }
		} }
	};
	assert(!engine.context().resolveRecognizer(bluePixelSpec).has_value());

	nlohmann::json invertedBlue = bluePixelSpec;
	invertedBlue["invert"] = true;
	auto invMatch = engine.context().resolveRecognizer(invertedBlue);
	assert(invMatch.has_value());
	assert(invMatch->center == cv::Point(0, 0));
	assert(invMatch->score == 1.0);

	// Inverting a matching recognizer returns nullopt
	nlohmann::json invertedGreen = pixelSpec;
	invertedGreen["invert"] = true;
	assert(!engine.context().resolveRecognizer(invertedGreen).has_value());

	std::cout << "[PASS] testColorHsvAndPixelAndInvertRecognizers\n";
}

void testCompositeRecognizer()
{
	cv::Mat frame(400, 600, CV_8UC3, cv::Scalar(10, 10, 10));
	// Green square
	cv::rectangle(frame, cv::Rect(50, 50, 80, 80), cv::Scalar(0, 255, 0), cv::FILLED);
	// Blue square (BGR: 255, 0, 0 -> HSV: H=120)
	cv::rectangle(frame, cv::Rect(300, 100, 80, 80), cv::Scalar(255, 0, 0), cv::FILLED);

	auto ctrl = std::make_shared<MockController>(frame);
	ase::InstanceConfig cfg;
	cfg.saveFailureSnapshots = false;
	ase::TaskControl::resetStop("comp_inst");
	ase::TaskEngine engine(ctrl, cfg, "comp_inst");

	const nlohmann::json greenRec = {
		{ "type", "color" }, { "lower", { 50, 200, 200 } }, { "upper", { 70, 255, 255 } }, { "minRatio", 0.02 }
	};
	const nlohmann::json blueRec = {
		{ "type", "color" }, { "lower", { 110, 200, 200 } }, { "upper", { 130, 255, 255 } }, { "minRatio", 0.02 }
	};
	const nlohmann::json redRec = {
		{ "type", "color" }, { "lower", { 170, 200, 200 } }, { "upper", { 10, 255, 255 } }, { "minRatio", 0.02 }
	};

	// allOf(green, blue) + not(red) -> MATCH
	const nlohmann::json compOk = {
		{ "type", "composite" },
		{ "allOf", { greenRec, blueRec } },
		{ "not", redRec }
	};
	auto m1 = engine.context().resolveRecognizer(compOk);
	assert(m1.has_value());
	assert(std::abs(m1->center.x - 90) <= 2); // primary target is green square center

	// allOf(green, red) -> FAIL
	const nlohmann::json compFailAll = {
		{ "type", "composite" },
		{ "allOf", { greenRec, redRec } }
	};
	assert(!engine.context().resolveRecognizer(compFailAll).has_value());

	// anyOf(red, blue) -> MATCH (returns blue center)
	const nlohmann::json compAny = {
		{ "type", "composite" },
		{ "anyOf", { redRec, blueRec } }
	};
	auto m2 = engine.context().resolveRecognizer(compAny);
	assert(m2.has_value());
	assert(std::abs(m2->center.x - 340) <= 2);

	// not(green) -> FAIL (green is present)
	const nlohmann::json compNotFail = {
		{ "type", "composite" },
		{ "not", greenRec }
	};
	assert(!engine.context().resolveRecognizer(compNotFail).has_value());

	// not(red) -> MATCH (red is absent)
	const nlohmann::json compNotOk = {
		{ "type", "composite" },
		{ "not", redRec }
	};
	assert(engine.context().resolveRecognizer(compNotOk).has_value());

	std::cout << "[PASS] testCompositeRecognizer\n";
}

void testTaskEngineVarsBranchAndPluginAction()
{
	cv::Mat frame(720, 1280, CV_8UC3, cv::Scalar(30, 30, 30));
	auto ctrl = std::make_shared<MockController>(frame);
	auto ocr = std::make_shared<MockOcrEngine>();
	ocr->cannedResults.push_back(ase::OcrResult{ "进入游戏", 0.96, cv::Rect(600, 400, 120, 40) });

	ase::ActionRegistry localReg;
	bool pluginRan = false;
	localReg.registerAction("demo.custom_plugin", [&](ase::ExecutionContext& ctx, const nlohmann::json& step) {
		pluginRan = true;
		const auto& params = step["params"];
		assert(params["tag"] == "from_vars");
		ctx.state()["plugin_result"] = "ok";
		ctx.controller().click(123, 456);
		return ase::ActionResult::succeeded();
	});

	const nlohmann::json workflow = {
		{ "schemaVersion", 2 },
		{ "name", "UnitTestWorkflow" },
		{ "entry", "step_ocr" },
		{ "vars", {
			{ "shared_tag", "from_vars" },
			{ "target_roi", { { "x", 0.0 }, { "y", 0.0 }, { "w", 1.0 }, { "h", 1.0 } } }
		} },
		{ "steps", {
			{ "step_ocr", {
				{ "action", "ocr" },
				{ "click", true },
				{ "saveAs", "matched_btn" },
				{ "recognizer", {
					{ "type", "ocr" },
					{ "text", "进入游戏" },
					{ "minScore", 0.5 },
					{ "roi", "$vars.target_roi" }
				} },
				{ "next", { "step_plugin" } }
			} },
			{ "step_plugin", {
				{ "action", "demo.custom_plugin" },
				{ "params", { { "tag", "$vars.shared_tag" } } },
				{ "next", { "step_branch" } }
			} },
			{ "step_branch", {
				{ "action", "branch" },
				{ "var", "plugin_result" },
				{ "equals", "ok" },
				{ "onTrue", { "step_direct" } },
				{ "onFalse", nlohmann::json::array() }
			} },
			{ "step_direct", {
				{ "action", "click" },
				{ "recognizer", { { "type", "direct" }, { "x", 0.5 }, { "y", 0.5 } } },
				{ "next", nlohmann::json::array() }
			} }
		} }
	};

	ase::InstanceConfig cfg;
	cfg.saveFailureSnapshots = false;
	ase::TaskControl::resetStop("test_inst");
	ase::TaskEngine engine(ctrl, cfg, "test_inst", ocr, &localReg);
	const bool ok = engine.runTaskJson(workflow);

	assert(ok);
	assert(pluginRan);
	assert(engine.context().state()["matched_btn"] == "进入游戏");
	assert(engine.context().state()["plugin_result"] == "ok");
	assert(ctrl->clicks.size() == 3);
	assert(ctrl->clicks[0] == cv::Point(660, 420)); // OCR box center
	assert(ctrl->clicks[1] == cv::Point(123, 456)); // Custom plugin click
	assert(ctrl->clicks[2] == cv::Point(640, 360)); // Direct ratio (0.5, 0.5) on 1280x720

	std::cout << "[PASS] testTaskEngineVarsBranchAndPluginAction\n";
}

void testKeyPressInputTextLoopOffsetAndStopActions()
{
	cv::Mat frame(720, 1280, CV_8UC3, cv::Scalar(25, 25, 25));
	auto ctrl = std::make_shared<MockController>(frame);

	std::vector<std::string> logs;
	ase::Logger::setCallback("actions_inst", [&](ase::LogLevel, const std::string& msg) {
		logs.push_back(msg);
	});

	const nlohmann::json workflow = {
		{ "schemaVersion", 2 },
		{ "name", "ActionsWorkflow" },
		{ "entry", "step_offset_click" },
		{ "steps", {
			{ "step_offset_click", {
				{ "action", "click" },
				{ "recognizer", { { "type", "direct" }, { "x", 100 }, { "y", 200 } } },
				{ "offset", { 30, -20 } },
				{ "repeat", 2 },
				{ "repeatIntervalMs", 1 },
				{ "next", { "step_disabled" } }
			} },
			{ "step_disabled", {
				{ "enabled", false },
				{ "action", "keyPress" },
				{ "key", "SHOULD_NOT_RUN" },
				{ "next", { "step_key" } }
			} },
			{ "step_key", {
				{ "action", "keyPress" },
				{ "key", "escape" },
				{ "next", { "step_input" } }
			} },
			{ "step_input", {
				{ "action", "inputText" },
				{ "text", "hello_ase" },
				{ "clearFirst", true },
				{ "next", { "step_loop" } }
			} },
			{ "step_loop", {
				{ "action", "loop" },
				{ "id", "farm" },
				{ "count", 3 },
				{ "body", { "step_loop_body" } },
				{ "next", { "step_log" } }
			} },
			{ "step_loop_body", {
				{ "action", "keyPress" },
				{ "key", "space" },
				{ "next", { "step_loop" } }
			} },
			{ "step_log", {
				{ "action", "log" },
				{ "params", { { "message", "Loop count=${state._loop_farm}" }, { "level", "info" } } },
				{ "next", { "step_stop_early" } }
			} },
			{ "step_stop_early", {
				{ "action", "stop" },
				{ "params", { { "success", true }, { "message", "early_done" } } },
				{ "next", { "step_unreachable" } }
			} },
			{ "step_unreachable", {
				{ "action", "keyPress" },
				{ "key", "UNREACHABLE" }
			} }
		} }
	};

	ase::InstanceConfig cfg;
	cfg.saveFailureSnapshots = false;
	ase::TaskControl::resetStop("actions_inst");
	ase::TaskEngine engine(ctrl, cfg, "actions_inst");
	const bool ok = engine.runTaskJson(workflow);

	ase::Logger::clearCallback("actions_inst");

	assert(ok);
	assert(ctrl->clicks.size() == 2);
	assert(ctrl->clicks[0] == cv::Point(130, 180)); // (100+30, 200-20)
	assert(ctrl->clicks[1] == cv::Point(130, 180));
	// Expected keys: "escape", "ctrl+a", "backspace" (from clearFirst), then 3x "space"
	assert(ctrl->keysPressed.size() == 6);
	assert(ctrl->keysPressed[0] == "escape");
	assert(ctrl->keysPressed[1] == "ctrl+a");
	assert(ctrl->keysPressed[2] == "backspace");
	assert(ctrl->keysPressed[3] == "space");
	assert(ctrl->keysPressed[4] == "space");
	assert(ctrl->keysPressed[5] == "space");
	assert(ctrl->textsInput.size() == 1 && ctrl->textsInput[0] == "hello_ase");
	assert(engine.context().state()["_loop_farm"] == 3);

	bool sawInterpolatedLog = false;
	for (const auto& l : logs)
	{
		if (l.find("Loop count=3") != std::string::npos)
		{
			sawInterpolatedLog = true;
			break;
		}
	}
	assert(sawInterpolatedLog);

	// Also verify stop with success=false terminates immediately with return false
	const nlohmann::json failStopWorkflow = {
		{ "schemaVersion", 2 },
		{ "name", "FailStopWorkflow" },
		{ "entry", "step_abort" },
		{ "steps", {
			{ "step_abort", {
				{ "action", "stop" },
				{ "params", { { "success", false }, { "message", "abort_now" } } },
				{ "onFailure", { "step_never" } }
			} },
			{ "step_never", {
				{ "action", "noop" }
			} }
		} }
	};
	const bool failOk = engine.runTaskJson(failStopWorkflow);
	assert(!failOk);

	std::cout << "[PASS] testKeyPressInputTextLoopOffsetAndStopActions\n";
}

void testWatchdogRecoveryAndEventBus()
{
	// Frame 1: red popup covering screen (no green button yet)
	cv::Mat popupFrame(400, 600, CV_8UC3, cv::Scalar(20, 20, 20));
	cv::rectangle(popupFrame, cv::Rect(250, 150, 100, 100), cv::Scalar(0, 0, 255), cv::FILLED); // Red popup close btn

	// Frame 2: clean screen with green target button
	cv::Mat mainFrame(400, 600, CV_8UC3, cv::Scalar(20, 20, 20));
	cv::rectangle(mainFrame, cv::Rect(50, 50, 100, 100), cv::Scalar(0, 255, 0), cv::FILLED); // Green main btn

	auto ctrl = std::make_shared<MockController>(popupFrame);
	bool popupDismissed = false;
	ctrl->onClick = [&](int x, int y) {
		// Clicking inside the red popup box dismisses it
		if (x >= 250 && x <= 350 && y >= 150 && y <= 250)
		{
			popupDismissed = true;
			ctrl->frame = mainFrame.clone();
		}
	};

	std::vector<ase::StepEvent> events;
	std::mutex evMutex;
	ase::EventBus::setCallback("wd_inst", [&](const ase::StepEvent& ev) {
		std::lock_guard<std::mutex> lk(evMutex);
		events.push_back(ev);
	});

	const nlohmann::json workflow = {
		{ "schemaVersion", 2 },
		{ "name", "WatchdogWorkflow" },
		{ "entry", "step_click_green" },
		{ "watchdogs", {
			{
				{ "name", "low_prio_wd" },
				{ "priority", 1 },
				{ "recognizer", {
					{ "type", "color" },
					{ "lower", { 170, 200, 200 } },
					{ "upper", { 10, 255, 255 } },
					{ "minRatio", 0.02 }
				} },
				{ "action", "click" },
				{ "cooldownMs", 100 }
			},
			{
				{ "name", "high_prio_popup_closer" },
				{ "priority", 10 },
				{ "recognizer", {
					{ "type", "color" },
					{ "lower", { 170, 200, 200 } },
					{ "upper", { 10, 255, 255 } },
					{ "minRatio", 0.02 }
				} },
				{ "action", "click" },
				{ "cooldownMs", 100 }
			}
		} },
		{ "steps", {
			{ "step_click_green", {
				{ "action", "click" },
				{ "recognizer", {
					{ "type", "color" },
					{ "lower", { 50, 200, 200 } },
					{ "upper", { 70, 255, 255 } },
					{ "minRatio", 0.02 }
				} },
				{ "next", nlohmann::json::array() }
			} }
		} }
	};

	ase::InstanceConfig cfg;
	cfg.saveFailureSnapshots = false;
	ase::TaskControl::resetStop("wd_inst");
	ase::TaskEngine engine(ctrl, cfg, "wd_inst");
	const bool ok = engine.runTaskJson(workflow);

	ase::EventBus::clearCallback("wd_inst");

	assert(ok);
	assert(popupDismissed);
	assert(ctrl->clicks.size() == 2);
	assert(std::abs(ctrl->clicks[0].x - 300) <= 2 && std::abs(ctrl->clicks[0].y - 200) <= 2); // Popup dismissed
	assert(std::abs(ctrl->clicks[1].x - 100) <= 2 && std::abs(ctrl->clicks[1].y - 100) <= 2); // Green target clicked

	bool sawTaskStarted = false;
	bool sawStepStarted = false;
	bool sawWatchdog = false;
	bool sawStepMatched = false;
	bool sawTaskFinished = false;
	std::string firedWatchdogName;
	for (const auto& ev : events)
	{
		if (ev.type == "task_started") sawTaskStarted = true;
		if (ev.type == "step_started") sawStepStarted = true;
		if (ev.type == "watchdog_triggered")
		{
			sawWatchdog = true;
			firedWatchdogName = ev.stepId;
		}
		if (ev.type == "step_matched") sawStepMatched = true;
		if (ev.type == "task_finished") sawTaskFinished = ev.ok;
	}
	assert(sawTaskStarted);
	assert(sawStepStarted);
	assert(sawWatchdog);
	assert(firedWatchdogName == "high_prio_popup_closer"); // Higher priority fired first
	assert(sawStepMatched);
	assert(sawTaskFinished);

	std::cout << "[PASS] testWatchdogRecoveryAndEventBus\n";
}

void testPauseResumeAndStopWakeup()
{
	ase::TaskControl::resetStop("pause_inst");
	assert(!ase::TaskControl::isPaused("pause_inst"));

	ase::TaskControl::pause("pause_inst");
	assert(ase::TaskControl::isPaused("pause_inst"));

	std::atomic<bool> resumedOk{ false };
	auto t0 = std::chrono::steady_clock::now();
	std::thread worker([&] {
		resumedOk.store(ase::TaskControl::waitIfPaused("pause_inst"));
	});

	std::this_thread::sleep_for(std::chrono::milliseconds(60));
	assert(!resumedOk.load());
	ase::TaskControl::resume("pause_inst");
	worker.join();
	auto elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
		std::chrono::steady_clock::now() - t0).count();
	assert(resumedOk.load());
	assert(elapsed >= 40);
	assert(!ase::TaskControl::isPaused("pause_inst"));

	// Stopping while paused must wake waitIfPaused immediately and return false
	ase::TaskControl::pause("pause_inst");
	std::atomic<bool> waitResult{ true };
	std::thread stopper([&] {
		std::this_thread::sleep_for(std::chrono::milliseconds(40));
		ase::TaskControl::requestStop("pause_inst");
	});
	auto t1 = std::chrono::steady_clock::now();
	waitResult.store(ase::TaskControl::waitIfPaused("pause_inst"));
	stopper.join();
	auto stopElapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
		std::chrono::steady_clock::now() - t1).count();
	assert(!waitResult.load());
	assert(stopElapsed < 1000);

	std::cout << "[PASS] testPauseResumeAndStopWakeup\n";
}

void testStepApiAndRetriesOnTimeout()
{
	cv::Mat frame(400, 600, CV_8UC3, cv::Scalar(20, 20, 20));
	cv::rectangle(frame, cv::Rect(120, 80, 60, 60), cv::Scalar(0, 255, 0), cv::FILLED);

	auto ctrl = std::make_shared<MockController>(frame);
	auto ocr = std::make_shared<MockOcrEngine>();
	ocr->cannedResults.push_back(ase::OcrResult{ "Confirm", 0.94, cv::Rect(200, 150, 80, 30) });

	ase::InstanceConfig cfg;
	cfg.saveFailureSnapshots = false;
	ase::TaskControl::resetStop("teststep_inst");
	ase::TaskEngine engine(ctrl, cfg, "teststep_inst", ocr);

	// testStep with $vars resolution on color recognizer
	const nlohmann::json colorStep = {
		{ "action", "click" },
		{ "recognizer", {
			{ "type", "color" },
			{ "lower", "$vars.green_lo" },
			{ "upper", "$vars.green_hi" },
			{ "minRatio", 0.01 }
		} }
	};
	const nlohmann::json vars = {
		{ "green_lo", { 50, 200, 200 } },
		{ "green_hi", { 70, 255, 255 } }
	};

	const nlohmann::json resColor = engine.testStep(colorStep, vars);
	assert(resColor["matched"] == true);
	assert(std::abs(resColor["x"].get<int>() - 150) <= 2);
	assert(std::abs(resColor["y"].get<int>() - 110) <= 2);
	assert(resColor["bounds"]["w"].get<int>() >= 58);
	assert(resColor["score"].get<double>() > 0.01);

	// testStep on OCR recognizer returns OCR detection boxes
	const nlohmann::json ocrStep = {
		{ "action", "ocr" },
		{ "recognizer", {
			{ "type", "ocr" },
			{ "text", "Confirm" },
			{ "minScore", 0.5 }
		} }
	};
	const nlohmann::json resOcr = engine.testStep(ocrStep);
	assert(resOcr["matched"] == true);
	assert(resOcr["label"] == "Confirm");
	assert(resOcr["x"] == 240 && resOcr["y"] == 165);
	assert(resOcr["ocr"].is_array() && resOcr["ocr"].size() == 1);

	// Test retries + onTimeout + step_failed event + failure diagnostic snapshot
	const auto tmpArtifacts = std::filesystem::temp_directory_path() / "ase_test_artifacts";
	std::error_code ec;
	std::filesystem::remove_all(tmpArtifacts, ec);

	ase::InstanceConfig snapCfg;
	snapCfg.saveFailureSnapshots = true;
	snapCfg.artifactsDir = tmpArtifacts.string();

	int failAttempts = 0;
	bool sawStepFailedEvent = false;
	ase::EventBus::setCallback("retry_inst", [&](const ase::StepEvent& ev) {
		if (ev.type == "step_started" && ev.stepId == "step_missing")
		{
			++failAttempts;
		}
		if (ev.type == "step_failed" && ev.stepId == "step_missing")
		{
			sawStepFailedEvent = true;
		}
	});

	const nlohmann::json retryWorkflow = {
		{ "schemaVersion", 2 },
		{ "name", "RetryTimeoutWorkflow" },
		{ "entry", "step_missing" },
		{ "steps", {
			{ "step_missing", {
				{ "action", "waitFor" },
				{ "retries", 2 },
				{ "recognizer", {
					{ "type", "color" },
					{ "lower", { 110, 200, 200 } },
					{ "upper", { 130, 255, 255 } },
					{ "minRatio", 0.1 }
				} },
				{ "onTimeout", { "step_recover" } }
			} },
			{ "step_recover", {
				{ "action", "setVar" },
				{ "params", { { "key", "recovered" }, { "value", true } } }
			} }
		} }
	};

	ase::TaskControl::resetStop("retry_inst");
	ase::TaskEngine retryEngine(ctrl, snapCfg, "retry_inst");
	const bool retryOk = retryEngine.runTaskJson(retryWorkflow);
	ase::EventBus::clearCallback("retry_inst");

	assert(retryOk);
	assert(failAttempts == 3); // 1 initial + 2 retries
	assert(sawStepFailedEvent);
	assert(retryEngine.context().state()["recovered"] == true);
	assert(std::filesystem::exists(tmpArtifacts / "failures" / "0000_step_missing.png"));

	std::filesystem::remove_all(tmpArtifacts, ec);
	std::cout << "[PASS] testStepApiAndRetriesOnTimeout\n";
}

void testMultiInstanceIsolationAndInterruptibleSleep()
{
	ase::TaskControl::resetStop("inst_a");
	ase::TaskControl::resetStop("inst_b");

	// Logger isolation
	std::vector<std::string> logsA;
	std::vector<std::string> logsB;
	ase::Logger::setCallback("inst_a", [&](ase::LogLevel, const std::string& m) { logsA.push_back(m); });
	ase::Logger::setCallback("inst_b", [&](ase::LogLevel, const std::string& m) { logsB.push_back(m); });

	ase::Logger::info("inst_a", "hello A");
	ase::Logger::info("inst_b", "hello B");
	assert(logsA.size() == 1 && logsA[0] == "hello A");
	assert(logsB.size() == 1 && logsB[0] == "hello B");
	ase::Logger::clearCallback("inst_a");
	ase::Logger::clearCallback("inst_b");

	// EventBus isolation
	std::vector<std::string> evA;
	std::vector<std::string> evB;
	ase::EventBus::setCallback("inst_a", [&](const ase::StepEvent& e) { evA.push_back(e.type); });
	ase::EventBus::setCallback("inst_b", [&](const ase::StepEvent& e) { evB.push_back(e.type); });
	ase::StepEvent eA; eA.type = "step_started"; eA.instanceKey = "inst_a";
	ase::StepEvent eB; eB.type = "step_failed"; eB.instanceKey = "inst_b";
	ase::EventBus::emit(eA);
	ase::EventBus::emit(eB);
	assert(evA.size() == 1 && evA[0] == "step_started");
	assert(evB.size() == 1 && evB[0] == "step_failed");
	ase::EventBus::clearCallback("inst_a");
	ase::EventBus::clearCallback("inst_b");

	// Interruptible sleep wakes immediately on requestStop("inst_a"), while inst_b stays active
	auto t0 = std::chrono::steady_clock::now();
	std::thread stopper([] {
		std::this_thread::sleep_for(std::chrono::milliseconds(50));
		ase::TaskControl::requestStop("inst_a");
	});
	const bool completedSleep = ase::TaskControl::sleepInterruptible("inst_a", 5000);
	stopper.join();
	auto elapsedMs = std::chrono::duration_cast<std::chrono::milliseconds>(
		std::chrono::steady_clock::now() - t0).count();

	assert(!completedSleep);
	assert(elapsedMs < 1000);
	assert(ase::TaskControl::shouldStop("inst_a"));
	assert(!ase::TaskControl::shouldStop("inst_b"));

	// FrameCache isolation
	cv::Mat fA(10, 10, CV_8UC3, cv::Scalar(1, 2, 3));
	cv::Mat fB(20, 20, CV_8UC3, cv::Scalar(4, 5, 6));
	ase::FrameCache::publish("inst_a", fA);
	ase::FrameCache::publish("inst_b", fB);
	cv::Mat outA, outB;
	assert(ase::FrameCache::latest("inst_a", outA, 1000) && outA.cols == 10);
	assert(ase::FrameCache::latest("inst_b", outB, 1000) && outB.cols == 20);

	std::cout << "[PASS] testMultiInstanceIsolationAndInterruptibleSleep\n";
}

using Json = nlohmann::json;

Json singleStep(const Json& step, int limit = 10)
{
	return { {"entry", "start"}, {"maxIterations", limit}, {"steps", {{"start", step}}} };
}

void testStopAndLostTarget()
{
	const std::string key = "stop-input";
	auto ctrl = std::make_shared<MockController>(cv::Mat::zeros(100, 100, CV_8UC3));
	ase::InstanceConfig config;
	config.saveFailureSnapshots = false;
	ase::TaskEngine engine(ctrl, config, key);
	auto repeat = singleStep({
		{"action", "click"}, {"repeat", 5}, {"repeatIntervalMs", 0},
		{"recognizer", {{"type", "direct"}, {"x", 10}, {"y", 20}}}
	});
	ctrl->onClick = [&](int, int) { ase::TaskControl::requestStop(key); };
	assert(!engine.runTaskJson(repeat));
	assert(ctrl->clicks.size() == 1);
	ase::TaskControl::resetStop(key);
	ctrl->clicks.clear();
	ctrl->onClick = nullptr;
	ctrl->onCapture = [&] {
		ase::TaskControl::requestStop(key);
		return ctrl->frame.clone();
	};
	assert(!engine.runTaskJson(singleStep({{"action", "click"}, {"recognizer", {{"type", "color"}}}})));
	assert(ctrl->clicks.empty());
	ase::TaskControl::resetStop(key);
	ctrl->onCapture = nullptr;
	ctrl->connected = false;
	assert(!engine.runTaskJson(repeat));
	assert(ctrl->clicks.empty());
	assert(!engine.runTaskJson(singleStep({{"action", "keyPress"}, {"key", "a"}})));
	assert(ctrl->keysPressed.empty());
	std::cout << "[PASS] testStopAndLostTarget\n";
}

void testFailureRoutingAndIterationLimits()
{
	using namespace ase;
	auto ctrl = std::make_shared<MockController>(cv::Mat::zeros(100, 100, CV_8UC3));
	InstanceConfig cfg;
	cfg.saveFailureSnapshots = false;
	ActionRegistry registry;
	int attempts = 0;
	registry.registerAction("fail", [&](auto&, const auto&) {
		++attempts;
		return ActionResult::failed();
	});
	TaskEngine engine(ctrl, cfg, "routes", nullptr, &registry);
	assert(engine.runTaskJson(singleStep({{"action", "noop"}}, 1)));
	assert(!engine.runTaskJson(singleStep({{"action", "fail"}, {"retries", 0}}, 3)));
	assert(attempts == 1);
	assert(!engine.runTaskJson(singleStep({{"action", "fail"}, {"next", 42}}, 1)));
	assert(attempts == 1);
	auto task = singleStep({{"action", "fail"}, {"onTimeout", "timeout"}, {"onFailure", "failure"}}, 2);
	for (auto name : {"timeout", "failure"})
		task["steps"][name] = {{"action", "setVar"}, {"key", "route"}, {"value", name}};
	assert(engine.runTaskJson(task));
	assert(engine.context().state()["route"] == "failure");
	auto& step = task["steps"]["start"];
	step["action"] = "waitFor";
	step["recognizer"] = {{"type", "color"}, {"minRatio", 2.0}};
	assert(engine.runTaskJson(task));
	assert(engine.context().state()["route"] == "timeout");
	task["vars"] = {{"a", "$vars.b"}, {"b", "$vars.a"}};
	step["recognizer"] = "$vars.a";
	assert(!engine.runTaskJson(task));
	std::cout << "[PASS] testFailureRoutingAndIterationLimits\n";
}

void testRecognitionErrorsAreNotAbsence()
{
	auto ctrl = std::make_shared<MockController>(cv::Mat::zeros(100, 100, CV_8UC3));
	ase::InstanceConfig cfg;
	cfg.saveFailureSnapshots = false;
	ase::OcrClientOptions opts;
	opts.autoStart = false;
	opts.host = "invalid-address";
	ase::TaskEngine offline(ctrl, cfg, "offline", std::make_shared<ase::PaddleOcrClient>(opts));
	auto task = singleStep({{"action", "waitVanish"}, {"recognizer", {{"type", "ocr"}, {"text", "OK"}}}});
	assert(!offline.runTaskJson(task));
	ase::TaskEngine online(ctrl, cfg, "online", std::make_shared<MockOcrEngine>());
	assert(online.runTaskJson(task));
	auto& rec = task["steps"]["start"]["recognizer"];
	rec["roi"] = {{"x", 999}, {"y", 999}, {"w", 20}, {"h", 20}};
	assert(!online.runTaskJson(task));
	rec = {{"type", "template"}, {"template", "missing-for-test.png"}};
	assert(!online.runTaskJson(task));
	std::cout << "[PASS] testRecognitionErrorsAreNotAbsence\n";
}

void testInputInvalidatesCapture()
{
	auto inner = std::make_unique<MockController>(cv::Mat::zeros(100, 100, CV_8UC3));
	auto* mock = inner.get();
	mock->onClick = [mock](int, int) { mock->frame.setTo(cv::Scalar::all(255)); };
	ase::CachedController cached(std::move(inner), "invalidation", 60000);
	assert(cv::mean(cached.captureScreen())[0] == 0);
	cached.click(20, 30);
	assert(cv::mean(cached.captureScreen())[0] == 255);
	std::cout << "[PASS] testInputInvalidatesCapture\n";
}

void testWatchdogDefaultsAndFailure()
{
	auto ctrl = std::make_shared<MockController>(cv::Mat::zeros(100, 100, CV_8UC3));
	ase::InstanceConfig cfg;
	cfg.saveFailureSnapshots = false;
	int attempts = 0;
	ase::ActionRegistry registry;
	registry.registerAction("failedRecovery", [&](auto&, const auto&) {
		++attempts;
		return ase::ActionResult::failed();
	});
	ase::TaskEngine engine(ctrl, cfg, "watchdog", nullptr, &registry);
	auto task = singleStep({{"action", "noop"}, {"next", "end"}}, 2);
	task["steps"]["end"] = {{"action", "noop"}};
	task["defaults"] = {{"watchdogIntervalSteps", 1}};
	task["watchdogs"] = Json::array({{
		{"action", "failedRecovery"}, {"recognizer", {{"type", "direct"}, {"x", 5}, {"y", 6}}}
	}});
	assert(engine.runTaskJson(task));
	assert(attempts == 1);
	std::cout << "[PASS] testWatchdogDefaultsAndFailure\n";
}

void testOcrCache()
{
	auto ctrl = std::make_shared<MockController>(cv::Mat::zeros(16, 16, CV_8UC3));
	auto ocr = std::make_shared<MockOcrEngine>();
	ase::TaskEngine engine(ctrl, {}, "cache", ocr);
	auto& ctx = engine.context();
	auto image = ctrl->frame(cv::Rect(1, 1, 5, 5));
	ctx.recognizeText(image, "a");
	ctx.recognizeText(image.clone(), "a");
	assert(ocr->calls == 1);
	ctrl->frame.at<cv::Vec3b>(1, 1)[0] = 1;
	ctx.recognizeText(image, "a");
	ctx.recognizeText(image, "b");
	assert(ocr->calls == 3);
	ocr->fail = true;
	try { ctx.recognizeText(image, "c"); assert(false); } catch (const std::runtime_error&) {}
	ocr->fail = false;
	ctx.recognizeText(image, "c");
	assert(ocr->calls == 5);
	std::cout << "[PASS] testOcrCache\n";
}

void testRetryPolicyAndPersistentWatchdog()
{
	using namespace ase;
	auto ctrl = std::make_shared<MockController>(cv::Mat::zeros(100, 100, CV_8UC3));
	InstanceConfig cfg;
	cfg.saveFailureSnapshots = false;
	int attempts = 0;
	ActionRegistry registry;
	registry.registerAction("fail", [&](auto&, const auto&) {
		++attempts;
		return ActionResult::failed();
	});
	TaskEngine engine(ctrl, cfg, "policy", nullptr, &registry);
	std::vector<std::string> delays;
	EventBus::setCallback("policy", [&](const StepEvent& event) {
		if (event.type == "step_retry") delays.push_back(event.message);
	});
	auto task = singleStep({{"action", "fail"}, {"onFailure", "end"}}, 2);
	task["steps"]["end"] = {{"action", "noop"}};
	task["vars"] = {{"n", 3}};
	task["defaults"] = {{"retries", "$vars.n"}, {"retryDelayMs", 2}, {"retryBackoff", 2},
		{"maxRetryDelayMs", 3}, {"watchdogIntervalSteps", 1}};
	assert(engine.runTaskJson(task));
	assert(attempts == 4 && delays == std::vector<std::string>({"2 ms", "3 ms", "3 ms"}));
	EventBus::clearCallback("policy");
	task["steps"]["start"]["retries"] = 0;
	task["watchdogs"] = Json::array({{
		{"action", "click"}, {"cooldownMs", 0},
		{"recognizer", {{"type", "direct"}, {"x", 10}, {"y", 10}}}
	}});
	attempts = 0;
	assert(engine.runTaskJson(task));
	assert(attempts == 2 && ctrl->clicks.size() == 2);
	task["watchdogs"][0]["maxTriggers"] = 1;
	assert(engine.runTaskJson(task));
	assert(attempts == 4 && ctrl->clicks.size() == 3);
	task["watchdogs"][0]["next"] = "redirect";
	task["steps"]["redirect"] = {{"action", "setVar"}, {"key", "visited"}, {"value", true}};
	assert(engine.runTaskJson(task));
	assert(attempts == 5 && engine.context().state()["visited"] == true);
	task["watchdogs"][0]["action"] = "stop";
	task["watchdogs"][0]["success"] = false;
	assert(!engine.runTaskJson(task));
	assert(attempts == 6);
	std::cout << "[PASS] testRetryPolicyAndPersistentWatchdog\n";
}

void testScreenTransitions()
{
	using namespace ase;
	const std::string key = "screen-transitions";
	auto ctrl = std::make_shared<MockController>(cv::Mat::zeros(100, 100, CV_8UC3));
	InstanceConfig cfg;
	cfg.saveFailureSnapshots = false;
	ActionRegistry registry;
	int captures = 0, calls = 0, purchase = 0;
	bool popup = true;
	ctrl->onCapture = [&] {
		++captures;
		return ctrl->frame.clone();
	};
	registry.registerRecognizer("mock.check", [&](auto&, const Json& spec, const cv::Mat& frame)
		-> std::optional<MatchResult> {
		++calls;
		assert(!frame.empty());
		const auto name = spec.at("name").get<std::string>();
		if (name == "error") throw std::runtime_error("OCR unavailable");
		if (name == "late") std::this_thread::sleep_for(std::chrono::milliseconds(20));
		if ((name == "popup" && !popup) || name == "miss") return std::nullopt;
		return MatchResult{{captures, name == "popup" ? 20 : 30}, {2, 3, 4, 5}, 0.9, name};
	});
	registry.registerAction("mock.buy", [&](auto&, const auto&) {
		++purchase;
		return ActionResult::succeeded();
	});
	TaskEngine engine(ctrl, cfg, key, nullptr, &registry);
	Json task = Json::parse(R"({
		"entry":"buy", "vars":{"popup":{"type":"mock.check","name":"popup"}},
		"steps":{
			"buy":{"action":"mock.buy","next":["ok"],"exceptions":["blocked","duplicate"],
			       "timeoutMs":0,"retries":5,"onTimeout":"check","onFailure":"failed"},
			"blocked":{"action":"click","when":"$vars.popup"},
			"duplicate":{"action":"noop","when":"$vars.popup"},
			"ok":{"action":"click","when":{"type":"mock.check","name":"ok"}},
			"check":{"action":"setVar","key":"route","value":"timeout"},
			"failed":{"action":"setVar","key":"route","value":"error"}
		}
	})");
	std::vector<std::string> events;
	EventBus::setCallback(key, [&](const StepEvent& ev) {
		events.push_back(ev.type);
		if (ev.type == "step_paused") TaskControl::resume(key);
	});
	assert(engine.runTaskJson(task));
	assert(ctrl->clicks.size() == 1 && ctrl->clicks.back() == cv::Point(1, 20));
	assert(captures == 1 && calls == 1);
	assert(std::count(events.begin(), events.end(), "exception_matched") == 1);
	popup = false;
	assert(engine.runTaskJson(task));
	assert(ctrl->clicks.back() == cv::Point(2, 30));
	assert(captures == 2 && calls == 3); // identical misses shared within the frame only
	TaskControl::configureDebug(key, {"ok"}, false);
	assert(engine.runTaskJson(task));
	assert(captures == 4 && ctrl->clicks.back() == cv::Point(4, 30));
	TaskControl::resetStop(key);
	auto& spec = task["steps"]["ok"]["when"];
	spec["name"] = "miss";
	assert(engine.runTaskJson(task));
	assert(engine.context().state()["route"] == "timeout");
	assert(purchase == 4 && captures == 5);
	spec["name"] = "error";
	assert(engine.runTaskJson(task));
	assert(engine.context().state()["route"] == "error" && purchase == 5);
	assert(ctrl->clicks.size() == 3);
	spec["name"] = "ok";
	task["steps"]["buy"]["next"] = {"ok", "failed"};
	assert(!engine.runTaskJson(task) && purchase == 5);
	task["steps"]["buy"]["next"] = {"ok"};
	task["steps"]["buy"]["exceptions"] = "missing";
	assert(!engine.runTaskJson(task) && purchase == 5);
	task["steps"]["buy"]["exceptions"] = "blocked";
	task["steps"]["buy"]["timeoutMs"] = 5;
	spec["name"] = "late";
	assert(engine.runTaskJson(task));
	assert(engine.context().state()["route"] == "timeout");
	assert(ctrl->clicks.size() == 3 && purchase == 6);
	spec["invert"] = true;
	assert(!engine.runTaskJson(task) && purchase == 6);
	spec.erase("invert");
	spec["name"] = "ok";
	task["steps"]["buy"]["timeoutMs"] = 5000;
	ctrl->onCapture = [&] {
		TaskControl::requestStop(key);
		return ctrl->frame.clone();
	};
	assert(!engine.runTaskJson(task));
	assert(ctrl->clicks.size() == 3);
	TaskControl::resetStop(key);
	EventBus::clearCallback(key);
	std::cout << "[PASS] testScreenTransitions\n";
}

void testRoundPollingAndWatchdogScope()
{
	using namespace ase;
	auto ctrl = std::make_shared<MockController>(cv::Mat::zeros(100, 100, CV_8UC3));
	auto ocr = std::make_shared<MockOcrEngine>();
	int captures = 0;
	ctrl->onCapture = [&] {
		++captures;
		if (captures == 2) ocr->cannedResults = {{"ready", 0.98, {10, 20, 30, 40}}};
		return cv::Mat(100, 100, CV_8UC3, cv::Scalar::all(captures));
	};
	TaskEngine engine(ctrl, {}, "round-poll", ocr);
	auto task = Json::parse(R"({
		"entry":"start", "watchdogIntervalSteps":1,
		"watchdogs":[{"onlySteps":"unrelated","recognizer":{"type":"direct","x":1,"y":2}}],
		"steps":{
			"start":{"next":["a","b"],"timeoutMs":1000,"intervalMs":10},
			"a":{"when":{"type":"ocr","text":"other"},"action":"stop","success":false},
			"b":{"when":{"type":"ocr","text":"ready"},"action":"ocr","saveAs":"result","click":true},
			"unrelated":{"action":"noop"}
		}
	})");
	assert(engine.runTaskJson(task));
	assert(captures == 2 && ocr->calls == 2 && engine.context().state()["result"] == "ready");
	assert(ctrl->clicks.size() == 1 && ctrl->clicks.front() == cv::Point(25, 40));
	task["watchdogs"][0]["onlySteps"] = "b";
	assert(engine.runTaskJson(task));
	assert(ctrl->clicks.size() == 3 && captures == 5);
	assert(ctrl->clicks.back() == cv::Point(25, 40));
	task["watchdogs"][0]["onlySteps"] = "unknown";
	assert(!engine.runTaskJson(task));
	std::cout << "[PASS] testRoundPollingAndWatchdogScope\n";
}

void testPageNavigation()
{
	using namespace ase;
	auto ctrl = std::make_shared<MockController>(cv::Mat::zeros(100, 100, CV_8UC3));
	InstanceConfig cfg;
	cfg.saveFailureSnapshots = false;
	ActionRegistry registry;
	registry.registerRecognizer("mock.page", [](auto&, const Json& spec, const cv::Mat& frame)
		-> std::optional<MatchResult> {
		if (frame.at<cv::Vec3b>(0,0)[0] != spec.at("id").get<int>()) return std::nullopt;
		return MatchResult{{1, 2}, {1, 2, 1, 1}, 1.0, "page"};
	});
	TaskEngine engine(ctrl, cfg, "pages", nullptr, &registry);
	auto task = Json::parse(R"({
		"entry":"go","vars":{"shopButton":{"type":"direct","x":10,"y":11}},
		"pages":{
			"home":{"when":{"type":"mock.page","id":1},"links":[
				{"to":"long","target":{"type":"direct","x":70,"y":11}},
				{"to":"shop","target":"$vars.shopButton"}]},
			"long":{"when":{"type":"mock.page","id":2},"links":[
				{"to":"shop","target":"$vars.shopButton"}]},
			"shop":{"when":{"type":"mock.page","id":3},"links":[
				{"to":"home","target":{"type":"direct","x":80,"y":11}},
				{"to":"item","target":{"type":"direct","x":20,"y":11}}]},
			"item":{"when":{"type":"mock.page","id":4}},
			"lost":{"when":{"type":"mock.page","id":5}}
		},
		"steps":{"go":{"action":"goto","params":{"page":"item"},"timeoutMs":500,"intervalMs":10}}
	})");
	int page = 1, captures = 0;
	ctrl->onCapture = [&] {
		++captures;
		return cv::Mat(100, 100, CV_8UC3, cv::Scalar::all(page));
	};
	ctrl->onClick = [&](int x, int) { page = x == 10 ? 3 : 4; };
	assert(engine.runTaskJson(task));
	assert(captures == 3 && page == 4);
	assert((ctrl->clicks == std::vector<cv::Point>{{10,11}, {20,11}}));
	assert(engine.runTaskJson(task) && ctrl->clicks.size() == 2);
	// A diverted landing gets its own verified path.
	page = 1;
	ctrl->clicks.clear();
	ctrl->onClick = [&](int x, int) { page = (page == 1) ? 2 : (x == 10 ? 3 : 4); };
	assert(engine.runTaskJson(task));
	assert((ctrl->clicks == std::vector<cv::Point>{{10,11}, {10,11}, {20,11}}));
	page = 5;
	ctrl->clicks.clear();
	assert(!engine.runTaskJson(task) && ctrl->clicks.empty());
	page = 1;
	task["steps"]["go"]["params"]["maxHops"] = 1;
	assert(!engine.runTaskJson(task) && ctrl->clicks.size() == 1);
	page = 1;
	ctrl->onClick = nullptr;
	task["steps"]["go"]["timeoutMs"] = 50;
	task["steps"]["go"]["onTimeout"] = "timeout";
	task["steps"]["timeout"] = {{"action", "setVar"}, {"key", "stalled"}, {"value", true}};
	assert(engine.runTaskJson(task));
	assert(ctrl->clicks.size() == 2 && engine.context().state()["stalled"] == true);
	task["pages"]["home"]["links"][0]["to"] = "unknown";
	assert(!engine.runTaskJson(task) && ctrl->clicks.size() == 2);
	assert(engine.context().pages().empty());
	std::cout << "[PASS] testPageNavigation\n";
}

void testSharedProject()
{
	using namespace ase;
	auto ctrl = std::make_shared<MockController>(cv::Mat::zeros(100, 100, CV_8UC3));
	auto ocr = std::make_shared<MockOcrEngine>();
	TaskEngine engine(ctrl, {}, "shared-project", ocr);
	ocr->cannedResults = {{"主界面", 1.0, {0, 0, 8, 8}}, {"进入商店", 1.0, {30, 20, 10, 10}}};
	ctrl->onClick = [&](int, int) {
		ctrl->frame.setTo(cv::Scalar::all(1));
		ocr->cannedResults = {{"商品列表", 1.0, {0, 0, 8, 8}}, {"已售罄", 1.0, {30, 20, 10, 10}}};
	};
	std::string result;
	EventBus::setCallback("shared-project", [&](const StepEvent& ev) {
		if (ev.type == "exception_matched") result = ev.message;
	});
	assert(engine.runTaskFile("examples/shop/tasks/inspect.json"));
	assert(result == "soldOut" && ctrl->clicks.size() == 1 && ctrl->clicks.front() == cv::Point(35, 25));
	assert(ocr->calls == 2);
	assert(engine.context().pages().empty());
	assert(engine.context().defaults().empty());
	EventBus::clearCallback("shared-project");
	std::cout << "[PASS] testSharedProject\n";
}

void testWatchdogDuringTransition()
{
	using namespace ase;
	auto ctrl = std::make_shared<MockController>(cv::Mat::zeros(100, 100, CV_8UC3));
	TaskEngine engine(ctrl, {}, "waiting");
	int frames = 0;
	ctrl->onCapture = [&] { ++frames; return ctrl->frame.clone(); };
	ctrl->onClick = [&](int, int) { ctrl->frame.setTo(cv::Scalar::all(255)); };
	auto task = Json::parse(R"({
		"entry":"start", "watchdogIntervalSteps":0,
		"watchdogs":[{"onlySteps":"start","pollMs":50,"recognizer":{"type":"direct","x":22,"y":33}}],
		"steps":{
			"start":{"action":"keyPress","key":"a","next":"done","timeoutMs":500,"intervalMs":10},
			"done":{"when":{"type":"pixel","points":[{"x":2,"y":3,"rgb":[255,255,255]}]}},
			"redirect":{"action":"setVar","key":"redirect","value":true}
		}
	})");
	assert(engine.runTaskJson(task));
	assert(frames == 2 && ctrl->clicks.size() == 1 && ctrl->keysPressed.size() == 1);
	ctrl->frame.setTo(cv::Scalar::all(0));
	task["watchdogs"][0]["next"] = "redirect";
	assert(engine.runTaskJson(task));
	assert(frames == 3 && engine.context().state()["redirect"] == true);
	ctrl->frame.setTo(cv::Scalar::all(0));
	task["watchdogs"][0]["action"] = "stop";
	task["watchdogs"][0]["success"] = false;
	assert(!engine.runTaskJson(task));
	assert(frames == 4 && ctrl->keysPressed.size() == 3);
	std::cout << "[PASS] testWatchdogDuringTransition\n";
}

void testHumanization()
{
	using Json = nlohmann::json;
	auto cfg = ase::InstanceConfig::fromJson({
		{"controlMode", "window"}, {"humanization", {
			{"maxOffsetPx", 64}, {"pauseMs", {0, 0}}, {"doubleGapMs", {20, 20}},
			{"durationPercent", 25}, {"curvePercent", 20}
		}}
	});
	const auto& profile = cfg.humanization;
	assert(ase::InstanceConfig::fromJson(cfg.toJson()).humanization.toJson() == profile.toJson());
	assert(profile.maxOffsetPx == 64 && profile.holdMs.low == 30);
	for (const auto& invalid : std::vector<Json>{
		Json::array(), {{"holdMs", {90, 10}}}, {{"pauseMs", {-1, 0}}}, {{"maxOffsetPx", true}},
		{{"trajectory", "invalid"}}, {{"moveBeforeClick", 1}},
		{{"durationPercent", 1.2}}, {{"typingMs", {2}}}, {{"curvePercent", 21}},
		{{"maxOffsetPx", 18446744073709551615ULL}}})
	{
		bool rejected = false;
		try { ase::Humanization::fromJson(invalid); }
		catch (const std::invalid_argument&) { rejected = true; }
		assert(rejected);
	}
	const cv::Size screen(100, 50);
	const cv::Rect bounds(92, 48, 8, 2);
	for (int i = 0; i < 500; ++i)
	{
		assert(bounds.contains(profile.landing({96, 49}, bounds, screen)));
		assert(profile.landing({0, 0}, {0, 0, 1, 1}, screen) == cv::Point(0, 0));
		assert(cv::Rect(0, 0, 100, 50).contains(profile.landing({99, 0}, {}, screen)));
		const int hold = profile.duration(1000, true);
		const int swipe = profile.duration(400, false);
		assert(hold >= 1000 && hold <= 1250 && swipe >= 300 && swipe <= 500);
		const auto path = ase::swipePath({0, 0}, {99, 0}, screen, 20, &profile);
		assert(path.front() == cv::Point(0, 0) && path.back() == cv::Point(99, 0));
		for (const auto& pt : path) assert(cv::Rect(0, 0, 100, 50).contains(pt));
	}
	auto mdn = ase::Humanization::fromJson({{"trajectory", "mousecrack"}});
	assert(mdn.toJson()["trajectory"] == "mousecrack");
	const auto plan = ase::planSwipe({0, 10}, {80, 10}, screen, 8, &mdn);
	assert(plan.offset(0, 257).count() == 0 && plan.offset(8, 257).count() == 257000);
	for (int i = 1; i <= 8; ++i) assert(plan.offset(i, 257) > plan.offset(i - 1, 257));
	const auto line = ase::swipePath({0, 10}, {80, 10}, screen, 8, nullptr);
	for (int i = 0; i <= 8; ++i) assert(line[i] == cv::Point(i * 10, 10));

	auto inner = std::make_unique<MockController>(cv::Mat::zeros(screen, CV_8UC3));
	auto* mock = inner.get();
	auto cached = std::make_shared<ase::CachedController>(std::move(inner), "gestures", 250, profile);
	auto ocr = std::make_shared<MockOcrEngine>();
	ocr->cannedResults = {{"tiny", 1.0, {99, 49, 1, 1}}};
	ase::TaskEngine engine(cached, cfg, "gestures", ocr);
	auto task = singleStep({{"action", "click"}, {"recognizer", {{"type", "ocr"}, {"text", "tiny"}}}});
	assert(engine.runTaskJson(task));
	assert(mock->clicks.back() == cv::Point(99, 49));
	auto& step = task["steps"]["start"];
	step["recognizer"] = {{"type", "direct"}, {"box", {10, 12, 30, 40}}, {"random", true}};
	step["preciseClick"] = true;
	assert(engine.runTaskJson(task));
	assert(mock->clicks.back() == cv::Point(20, 26));
	step["recognizer"] = {{"type", "direct"}, {"x", 1.0}, {"y", 1.0}};
	assert(engine.runTaskJson(task));
	assert(mock->clicks.back() == cv::Point(99, 49));
	step.erase("preciseClick");
	step["offset"] = {-20, -15};
	assert(engine.runTaskJson(task));
	assert(mock->clicks.back() == cv::Point(79, 34));
	cached->doubleClick(40, 30);
	assert(mock->clicks.size() == 6 && mock->clicks[4] == mock->clicks[5]);
	mock->onClick = [](int, int) {
		ase::TaskControl::pause("gestures");
		ase::TaskControl::resume("gestures");
	};
	bool interrupted = false;
	try { cached->doubleClick(40, 30); }
	catch (const std::runtime_error&) { interrupted = true; }
	assert(interrupted && mock->clicks.size() == 7);
	mock->onClick = {};
	mock->clicks.clear();
	step.erase("offset");
	step["recognizer"] = {{"type", "direct"}, {"box", {5, 8, 40, 42}}};
	step["repeat"] = 20;
	step["repeatIntervalMs"] = 0;
	assert(engine.runTaskJson(task));
	assert(mock->clicks.size() == 20);
	for (const auto& p : mock->clicks) assert(cv::Rect(5, 8, 36, 35).contains(p));
	step["recognizer"]["random"] = false;
	assert(engine.runTaskJson(task));
	assert(mock->clicks.back() == cv::Point(22, 25));
	ase::TaskControl::release("gestures");
	std::cout << "[PASS] testHumanization\n";
}

void testPointerProtection()
{
	struct Pointer : MockController
	{
		using MockController::MockController;
		std::optional<cv::Point> pointerOrigin(std::optional<cv::Point> previous) override { return previous; }
		int motions = 0;
		void movePointer(cv::Point) override
		{
			++motions;
			ase::TaskControl::requestStop("pointer");
		}
	};
	auto profile = ase::Humanization::fromJson(nlohmann::json::parse(R"({
		"moveBeforeClick":true, "pauseMs":[0,0], "maxOffsetPx":0
	})"));
	assert(ase::Humanization::fromJson(profile.toJson()).toJson() == profile.toJson());
	auto inner = std::make_unique<Pointer>(cv::Mat::zeros(200, 400, CV_8UC3));
	auto* mock = inner.get();
	ase::CachedController device(std::move(inner), "pointer", 250, profile);
	device.click(4, 40);
	assert(mock->clicks.size() == 1 && mock->motions == 0);
	bool interrupted = false;
	try { device.click(260, 40); }
	catch (const std::runtime_error&) { interrupted = true; }
	assert(interrupted && mock->motions == 1 && mock->clicks.size() == 1);
	ase::TaskControl::release("pointer");
}

void testProjectJsonFilesValid()
{
	for (const char* path : { "configs/config.example.json", "tasks/self_check.json", "tasks/start.json", "tasks/JieJieKa.json" })
	{
		std::ifstream f(path, std::ios::binary);
		assert(f.is_open());
		auto j = nlohmann::json::parse(f);
		assert(j.is_object());
	}
	std::cout << "[PASS] testProjectJsonFilesValid\n";
}

} // namespace

int main()
{
	testVisionRoiScalingAndMultiMatch();
	testAlphaMaskTemplateMatch();
	testColorHsvAndPixelAndInvertRecognizers();
	testCompositeRecognizer();
	testTaskEngineVarsBranchAndPluginAction();
	testKeyPressInputTextLoopOffsetAndStopActions();
	testWatchdogRecoveryAndEventBus();
	testPauseResumeAndStopWakeup();
	testStepApiAndRetriesOnTimeout();
	testMultiInstanceIsolationAndInterruptibleSleep();
	testStopAndLostTarget();
	testFailureRoutingAndIterationLimits();
	testRecognitionErrorsAreNotAbsence();
	testInputInvalidatesCapture();
	testWatchdogDefaultsAndFailure();
	testOcrCache();
	testRetryPolicyAndPersistentWatchdog();
	testScreenTransitions();
	testRoundPollingAndWatchdogScope();
	testPageNavigation();
	testSharedProject();
	testWatchdogDuringTransition();
	testHumanization();
	testPointerProtection();
	testProjectJsonFilesValid();
	std::cout << "All AutoScriptEngine tests passed!\n";
	return 0;
}
