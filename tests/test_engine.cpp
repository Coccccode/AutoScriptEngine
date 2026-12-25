#include <cassert>
#include <chrono>
#include <cmath>
#include <fstream>
#include <iostream>
#include <memory>
#include <string>
#include <thread>
#include <vector>

#include <opencv2/imgproc.hpp>

#include "ase/ActionRegistry.hpp"
#include "ase/ControllerFactory.hpp"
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

	explicit MockController(cv::Mat img)
		: frame(std::move(img))
	{
	}

	std::string backendName() const override { return "mock"; }
	bool isConnected() const override { return true; }
	cv::Mat captureScreen() override { return frame.clone(); }
	void click(int x, int y) override { clicks.emplace_back(x, y); }
	void doubleClick(int x, int y) override { clicks.emplace_back(x, y); clicks.emplace_back(x, y); }
	void longClick(int x, int y, int) override { clicks.emplace_back(x, y); }
	void swipe(int x1, int y1, int x2, int y2, int dur) override { swipes.emplace_back(x1, y1, x2, y2, dur); }
	void drag(int x1, int y1, int x2, int y2, int dur) override { swipes.emplace_back(x1, y1, x2, y2, dur); }
	cv::Size screenSize() override { return frame.size(); }
};

class MockOcrEngine : public ase::IOcrEngine
{
public:
	std::vector<ase::OcrResult> cannedResults;

	bool ensureReady() override { return true; }
	bool isReady() const override { return true; }
	std::vector<ase::OcrResult> recognize(const cv::Mat&, const std::string&) override
	{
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

	std::cout << "[PASS] testVisionRoiScalingAndMultiMatch\n";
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

void testProjectJsonFilesValid()
{
	for (const char* path : { "configs/config.json", "tasks/start.json", "tasks/JieJieKa.json" })
	{
		std::ifstream f(path, std::ios::binary);
		if (!f.is_open()) continue; // Allow running test binary from build/ directory
		auto j = nlohmann::json::parse(f);
		assert(j.is_object());
	}
	std::cout << "[PASS] testProjectJsonFilesValid\n";
}

} // namespace

int main()
{
	testVisionRoiScalingAndMultiMatch();
	testTaskEngineVarsBranchAndPluginAction();
	testMultiInstanceIsolationAndInterruptibleSleep();
	testProjectJsonFilesValid();
	std::cout << "All AutoScriptEngine tests passed!\n";
	return 0;
}
