#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <algorithm>
#include <fstream>
#include <memory>
#include <mutex>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <vector>

#include <nlohmann/json.hpp>
#include <opencv2/imgcodecs.hpp>
#include <opencv2/imgproc.hpp>

#include "ase/ActionRegistry.hpp"
#include "ase/BuiltinActions.hpp"
#include "ase/CachedController.hpp"
#include "ase/CaptureService.hpp"
#include "ase/ControllerFactory.hpp"
#include "ase/EventBus.hpp"
#include "ase/ExecutionContext.hpp"
#include "ase/FrameCache.hpp"
#include "ase/Logger.hpp"
#include "ase/PaddleOcrClient.hpp"
#include "ase/TaskControl.hpp"
#include "ase/TaskEngine.hpp"
#include "ase/Types.hpp"
#include "ase/Vision.hpp"

#ifdef _WIN32
#include "../controller/win/Win32WindowController.hpp"
#endif

namespace py = pybind11;

namespace
{

// ---------- Track Python-owned callbacks for safe interpreter teardown ----------

std::mutex g_pyCallbacksMutex;
std::unordered_set<std::string> g_pyActionNames;
std::unordered_set<std::string> g_pyRecognizerNames;
std::unordered_set<std::string> g_pyEventKeys;
std::unordered_set<std::string> g_pyLogKeys;

void clearAllPythonCallbacks()
{
	std::unordered_set<std::string> actions;
	std::unordered_set<std::string> recognizers;
	std::unordered_set<std::string> eventKeys;
	std::unordered_set<std::string> logKeys;
	{
		std::lock_guard<std::mutex> lock(g_pyCallbacksMutex);
		actions.swap(g_pyActionNames);
		recognizers.swap(g_pyRecognizerNames);
		eventKeys.swap(g_pyEventKeys);
		logKeys.swap(g_pyLogKeys);
	}
	for (const auto& name : actions)
	{
		ase::ActionRegistry::global().unregisterAction(name);
	}
	for (const auto& name : recognizers)
	{
		ase::ActionRegistry::global().unregisterRecognizer(name);
	}
	for (const auto& key : eventKeys)
	{
		ase::EventBus::clearCallback(key);
	}
	for (const auto& key : logKeys)
	{
		ase::Logger::clearCallback(key);
	}
}

// ---------- JSON <-> Python conversion ----------

py::object jsonToPy(const nlohmann::json& j)
{
	if (j.is_null()) return py::none();
	if (j.is_boolean()) return py::bool_(j.get<bool>());
	if (j.is_number_integer()) return py::int_(j.get<int64_t>());
	if (j.is_number_unsigned()) return py::int_(j.get<uint64_t>());
	if (j.is_number_float()) return py::float_(j.get<double>());
	if (j.is_string()) return py::str(j.get<std::string>());
	if (j.is_array())
	{
		py::list lst;
		for (const auto& elem : j)
		{
			lst.append(jsonToPy(elem));
		}
		return lst;
	}
	if (j.is_object())
	{
		py::dict d;
		for (auto it = j.begin(); it != j.end(); ++it)
		{
			d[py::str(it.key())] = jsonToPy(it.value());
		}
		return d;
	}
	return py::none();
}

nlohmann::json pyToJson(const py::handle& obj)
{
	if (obj.is_none()) return nullptr;
	if (py::isinstance<py::bool_>(obj)) return obj.cast<bool>();
	if (py::isinstance<py::int_>(obj)) return obj.cast<int64_t>();
	if (py::isinstance<py::float_>(obj)) return obj.cast<double>();
	if (py::isinstance<py::str>(obj)) return obj.cast<std::string>();
	if (py::isinstance<py::list>(obj) || py::isinstance<py::tuple>(obj))
	{
		nlohmann::json arr = nlohmann::json::array();
		for (const auto& item : obj)
		{
			arr.push_back(pyToJson(item));
		}
		return arr;
	}
	if (py::isinstance<py::dict>(obj))
	{
		nlohmann::json d = nlohmann::json::object();
		for (const auto& kv : py::reinterpret_borrow<py::dict>(obj))
		{
			d[py::str(kv.first).cast<std::string>()] = pyToJson(kv.second);
		}
		return d;
	}
	return py::str(obj).cast<std::string>();
}

py::dict matchToPyDict(const ase::MatchResult& m)
{
	py::dict d;
	d["x"] = m.center.x;
	d["y"] = m.center.y;
	d["score"] = m.score;
	d["label"] = m.label;
	py::dict bounds;
	bounds["x"] = m.bounds.x;
	bounds["y"] = m.bounds.y;
	bounds["w"] = m.bounds.width;
	bounds["h"] = m.bounds.height;
	d["bounds"] = bounds;
	return d;
}

py::dict eventToPyDict(const ase::StepEvent& ev)
{
	py::dict d;
	d["type"] = ev.type;
	d["instance_key"] = ev.instanceKey;
	d["task_name"] = ev.taskName;
	d["step_id"] = ev.stepId;
	d["action"] = ev.action;
	d["ok"] = ev.ok;
	d["score"] = ev.score;
	d["elapsed_ms"] = ev.elapsedMs;
	d["attempt"] = ev.attempt;
	d["message"] = ev.message;
	py::dict bounds;
	bounds["x"] = ev.bounds.x;
	bounds["y"] = ev.bounds.y;
	bounds["w"] = ev.bounds.width;
	bounds["h"] = ev.bounds.height;
	d["bounds"] = bounds;
	return d;
}

// ---------- Shared per-instance device registry ----------

struct SharedDevice
{
	std::string rawConfig;
	ase::InstanceConfig config;
	std::shared_ptr<ase::CachedController> controller;
	std::unique_ptr<ase::CaptureService> captureService;
};

std::mutex g_devicesMutex;
std::unordered_map<std::string, std::unique_ptr<SharedDevice>> g_devices;

std::string normalizeKey(const std::string& configPath)
{
	return configPath.empty() ? "configs/config.json" : configPath;
}

std::string readFileText(const std::string& path)
{
	std::ifstream f(path, std::ios::binary);
	if (!f.is_open()) return {};
	return std::string(std::istreambuf_iterator<char>(f), std::istreambuf_iterator<char>());
}

SharedDevice* getOrCreateDevice(const std::string& configPath)
{
	std::lock_guard<std::mutex> lock(g_devicesMutex);
	const std::string key = normalizeKey(configPath);
	const std::string raw = readFileText(key);

	auto& slot = g_devices[key];
	if (!slot)
	{
		slot = std::make_unique<SharedDevice>();
		slot->captureService = std::make_unique<ase::CaptureService>();
	}

	if (slot->controller && slot->rawConfig == raw)
	{
		return slot.get();
	}

	slot->captureService->stop();
	slot->config = ase::InstanceConfig::loadFromFile(key);
	auto rawCtrl = ase::ControllerFactory::create(slot->config);
	slot->controller = std::make_shared<ase::CachedController>(std::move(rawCtrl), key);
	slot->rawConfig = raw;
	ase::FrameCache::clear(key);
	return slot.get();
}

cv::Mat resizeToFit(const cv::Mat& image, int maxWidth, int maxHeight)
{
	if (image.empty() || maxWidth <= 0 || maxHeight <= 0) return image;
	const double scale = std::min(
		static_cast<double>(maxWidth) / image.cols,
		static_cast<double>(maxHeight) / image.rows);
	if (scale >= 1.0) return image;

	cv::Mat resized;
	cv::resize(
		image,
		resized,
		cv::Size(std::max(1, static_cast<int>(image.cols * scale)),
			std::max(1, static_cast<int>(image.rows * scale))),
		0.0,
		0.0,
		cv::INTER_AREA);
	return resized;
}

py::bytes matToPngBytes(const cv::Mat& image)
{
	if (image.empty()) return py::bytes();
	std::vector<uchar> buf;
	std::vector<int> params = { cv::IMWRITE_PNG_COMPRESSION, 3 };
	if (!cv::imencode(".png", image, buf, params))
	{
		return py::bytes();
	}
	return py::bytes(reinterpret_cast<const char*>(buf.data()), buf.size());
}

// ---------- Python-facing ExecutionContext proxy for plugins ----------

class PyExecutionContext
{
public:
	explicit PyExecutionContext(ase::ExecutionContext* ctx)
		: m_ctx(ctx)
	{
	}

	std::pair<int, int> screenSize()
	{
		const cv::Size sz = m_ctx->screenSize();
		return { sz.width, sz.height };
	}

	void click(int x, int y)
	{
		py::gil_scoped_release release;
		m_ctx->controller().click(x, y);
	}

	void doubleClick(int x, int y)
	{
		py::gil_scoped_release release;
		m_ctx->controller().doubleClick(x, y);
	}

	void longClick(int x, int y, int durationMs)
	{
		py::gil_scoped_release release;
		m_ctx->controller().longClick(x, y, durationMs);
	}

	void swipe(int x1, int y1, int x2, int y2, int durationMs)
	{
		py::gil_scoped_release release;
		m_ctx->controller().swipe(x1, y1, x2, y2, durationMs);
	}

	void drag(int x1, int y1, int x2, int y2, int durationMs)
	{
		py::gil_scoped_release release;
		m_ctx->controller().drag(x1, y1, x2, y2, durationMs);
	}

	void keyPress(const std::string& key)
	{
		py::gil_scoped_release release;
		m_ctx->controller().keyPress(key);
	}

	void inputText(const std::string& text)
	{
		py::gil_scoped_release release;
		m_ctx->controller().inputText(text);
	}

	py::object matchTemplate(
		const std::string& templatePath,
		double threshold,
		const py::object& methodObj,
		const py::object& roiObj,
		int baseWidth,
		bool useMask,
		bool grayscale)
	{
		ase::TemplateMatchOptions opts;
		opts.threshold = threshold;
		opts.matchMethod = methodObj.is_none()
			? cv::TM_CCOEFF_NORMED
			: ase::parseTemplateMatchMethod(pyToJson(methodObj), cv::TM_CCOEFF_NORMED);
		opts.baseWidth = baseWidth >= 0 ? baseWidth : m_ctx->config().baseWidth;
		opts.useMask = useMask;
		opts.grayscale = grayscale;
		if (!roiObj.is_none())
		{
			opts.roi = pyToJson(roiObj);
		}

		std::optional<ase::MatchResult> res;
		{
			py::gil_scoped_release release;
			cv::Mat frame = m_ctx->capture();
			res = m_ctx->vision().matchTemplate(frame, templatePath, opts);
		}
		if (!res) return py::none();
		return matchToPyDict(*res);
	}

	py::list matchTemplateMulti(
		const std::string& templatePath,
		double threshold,
		const py::object& methodObj,
		int minDistance,
		const py::object& roiObj,
		int baseWidth,
		bool useMask,
		bool grayscale)
	{
		ase::TemplateMatchOptions opts;
		opts.threshold = threshold;
		opts.matchMethod = methodObj.is_none()
			? cv::TM_CCOEFF_NORMED
			: ase::parseTemplateMatchMethod(pyToJson(methodObj), cv::TM_CCOEFF_NORMED);
		opts.minDistance = minDistance;
		opts.baseWidth = baseWidth >= 0 ? baseWidth : m_ctx->config().baseWidth;
		opts.useMask = useMask;
		opts.grayscale = grayscale;
		if (!roiObj.is_none())
		{
			opts.roi = pyToJson(roiObj);
		}

		std::vector<ase::MatchResult> matches;
		{
			py::gil_scoped_release release;
			cv::Mat frame = m_ctx->capture();
			matches = m_ctx->vision().matchTemplateMulti(frame, templatePath, opts);
		}

		py::list out;
		for (const auto& m : matches)
		{
			out.append(matchToPyDict(m));
		}
		return out;
	}

	py::object matchColor(
		const std::vector<double>& lowerHsv,
		const std::vector<double>& upperHsv,
		double minRatio,
		const py::object& roiObj)
	{
		if (lowerHsv.size() < 3 || upperHsv.size() < 3)
		{
			return py::none();
		}
		ase::ColorMatchOptions opts;
		opts.lowerHsv = cv::Scalar(lowerHsv[0], lowerHsv[1], lowerHsv[2]);
		opts.upperHsv = cv::Scalar(upperHsv[0], upperHsv[1], upperHsv[2]);
		opts.minRatio = minRatio;
		if (!roiObj.is_none())
		{
			opts.roi = pyToJson(roiObj);
		}

		std::optional<ase::MatchResult> res;
		{
			py::gil_scoped_release release;
			cv::Mat frame = m_ctx->capture();
			res = m_ctx->vision().matchColor(frame, opts);
		}
		if (!res) return py::none();
		return matchToPyDict(*res);
	}

	py::list ocr(const py::object& roiObj, const std::string& ocrConfig)
	{
		nlohmann::json roiJson = roiObj.is_none() ? nlohmann::json() : pyToJson(roiObj);
		const std::string cfgName = ocrConfig.empty() ? m_ctx->config().ocrConfig : ocrConfig;

		std::vector<ase::OcrResult> results;
		cv::Point offset(0, 0);
		{
			py::gil_scoped_release release;
			if (m_ctx->ocr())
			{
				cv::Mat frame = m_ctx->capture();
				cv::Mat cropped = roiJson.is_object()
					? ase::VisionEngine::applyRoi(frame, roiJson, offset)
					: frame;
				if (!cropped.empty())
				{
					results = m_ctx->ocr()->recognize(cropped, cfgName);
				}
			}
		}

		py::list out;
		for (const auto& r : results)
		{
			py::dict d;
			d["text"] = r.text;
			d["score"] = r.score;
			d["x"] = r.bounds.x + offset.x + r.bounds.width / 2;
			d["y"] = r.bounds.y + offset.y + r.bounds.height / 2;
			out.append(d);
		}
		return out;
	}

	py::object waitResolveRecognizer(const py::dict& recognizerSpec, int timeoutMs, int intervalMs)
	{
		const nlohmann::json spec = pyToJson(recognizerSpec);
		std::optional<ase::MatchResult> res;
		{
			py::gil_scoped_release release;
			res = m_ctx->waitResolveRecognizer(spec, timeoutMs, intervalMs);
		}
		if (!res) return py::none();
		return matchToPyDict(*res);
	}

	void snapshotFrame(const std::string& slotName)
	{
		py::gil_scoped_release release;
		m_snapshots[slotName] = m_ctx->capture().clone();
	}

	double diffFromSnapshot(const std::string& slotName)
	{
		py::gil_scoped_release release;
		auto it = m_snapshots.find(slotName);
		if (it == m_snapshots.end() || it->second.empty())
		{
			return 255.0;
		}
		cv::Mat current = m_ctx->capture();
		return ase::VisionEngine::frameDiff(it->second, current);
	}

	py::object getState(const std::string& key, py::object defaultVal) const
	{
		if (m_ctx->state().contains(key))
		{
			return jsonToPy(m_ctx->state()[key]);
		}
		return defaultVal;
	}

	void setState(const std::string& key, const py::object& value)
	{
		m_ctx->state()[key] = pyToJson(value);
	}

	bool shouldStop() const
	{
		return m_ctx->shouldStop();
	}

	bool sleepMs(int ms) const
	{
		py::gil_scoped_release release;
		return m_ctx->sleepMs(ms);
	}

	void log(const std::string& msg, const std::string& level) const
	{
		if (level == "error") m_ctx->logError(msg);
		else if (level == "warn") m_ctx->logWarn(msg);
		else if (level == "debug") m_ctx->logDebug(msg);
		else m_ctx->logInfo(msg);
	}

private:
	ase::ExecutionContext* m_ctx;
	std::unordered_map<std::string, cv::Mat> m_snapshots;
};

// ---------- Module functions ----------

void registerPythonAction(const std::string& name, py::function fn)
{
	{
		std::lock_guard<std::mutex> lock(g_pyCallbacksMutex);
		g_pyActionNames.insert(name);
	}
	auto sharedFn = std::make_shared<py::function>(std::move(fn));
	ase::ActionRegistry::global().registerAction(name, [sharedFn](ase::ExecutionContext& ctx, const nlohmann::json& step) {
		py::gil_scoped_acquire gil;
		PyExecutionContext pyCtx(&ctx);
		py::object pyStep = jsonToPy(step);
		py::object ret = (*sharedFn)(&pyCtx, pyStep);

		if (ret.is_none())
		{
			return ase::ActionResult::succeeded();
		}
		if (py::isinstance<py::bool_>(ret))
		{
			return ret.cast<bool>() ? ase::ActionResult::succeeded() : ase::ActionResult::failed();
		}
		if (py::isinstance<py::dict>(ret))
		{
			py::dict d = ret.cast<py::dict>();
			const bool ok = d.contains("ok") ? d["ok"].cast<bool>() : true;
			if (!ok) return ase::ActionResult::failed();
			if (d.contains("next") && !d["next"].is_none())
			{
				std::vector<std::string> nextSteps;
				if (py::isinstance<py::str>(d["next"]))
				{
					nextSteps.push_back(d["next"].cast<std::string>());
				}
				else
				{
					for (const auto& item : d["next"])
					{
						nextSteps.push_back(item.cast<std::string>());
					}
				}
				return ase::ActionResult::jumpTo(std::move(nextSteps));
			}
			return ase::ActionResult::succeeded();
		}
		return ase::ActionResult::succeeded();
	});
}

void registerPythonRecognizer(const std::string& name, py::function fn)
{
	{
		std::lock_guard<std::mutex> lock(g_pyCallbacksMutex);
		g_pyRecognizerNames.insert(name);
	}
	auto sharedFn = std::make_shared<py::function>(std::move(fn));
	ase::ActionRegistry::global().registerRecognizer(
		name,
		[sharedFn](ase::ExecutionContext& ctx, const nlohmann::json& spec, const cv::Mat& /*frame*/)
			-> std::optional<ase::MatchResult> {
			py::gil_scoped_acquire gil;
			PyExecutionContext pyCtx(&ctx);
			py::object ret = (*sharedFn)(&pyCtx, jsonToPy(spec));
			if (ret.is_none() || !py::isinstance<py::dict>(ret))
			{
				return std::nullopt;
			}
			py::dict d = ret.cast<py::dict>();
			ase::MatchResult m;
			m.center = cv::Point(d["x"].cast<int>(), d["y"].cast<int>());
			m.score = d.contains("score") ? d["score"].cast<double>() : 1.0;
			m.label = d.contains("label") ? d["label"].cast<std::string>() : "";
			return m;
		});
}

void setEventCallback(const std::string& configPath, py::object callback)
{
	const std::string key = normalizeKey(configPath);
	if (callback.is_none())
	{
		ase::EventBus::clearCallback(key);
		std::lock_guard<std::mutex> lock(g_pyCallbacksMutex);
		g_pyEventKeys.erase(key);
		return;
	}

	{
		std::lock_guard<std::mutex> lock(g_pyCallbacksMutex);
		g_pyEventKeys.insert(key);
	}
	auto cbPtr = std::make_shared<py::object>(std::move(callback));
	ase::EventBus::setCallback(key, [cbPtr](const ase::StepEvent& ev) {
		py::gil_scoped_acquire gil;
		try
		{
			(*cbPtr)(eventToPyDict(ev));
		}
		catch (const py::error_already_set&)
		{
			PyErr_Clear();
		}
	});
}

void clearEventCallback(const std::string& configPath)
{
	const std::string key = normalizeKey(configPath);
	ase::EventBus::clearCallback(key);
	std::lock_guard<std::mutex> lock(g_pyCallbacksMutex);
	g_pyEventKeys.erase(key);
}

void startCapture(const std::string& configPath, int fps)
{
	SharedDevice* dev = getOrCreateDevice(configPath);
	if (dev && dev->captureService)
	{
		dev->captureService->start(dev->controller.get(), fps <= 0 ? 30 : fps);
	}
}

void stopCapture(const std::string& configPath)
{
	const std::string key = normalizeKey(configPath);
	if (!ase::FrameCache::isTaskRunning(key))
	{
		SharedDevice* dev = getOrCreateDevice(key);
		if (dev && dev->captureService)
		{
			dev->captureService->stop();
		}
	}
}

bool isCaptureRunning(const std::string& configPath)
{
	SharedDevice* dev = getOrCreateDevice(configPath);
	return dev && dev->captureService && dev->captureService->isRunning();
}

bool isTaskRunning(const std::string& configPath)
{
	return ase::FrameCache::isTaskRunning(normalizeKey(configPath));
}

void pauseTask(const std::string& configPath)
{
	ase::TaskControl::pause(normalizeKey(configPath));
}

void resumeTask(const std::string& configPath)
{
	ase::TaskControl::resume(normalizeKey(configPath));
}

bool isTaskPaused(const std::string& configPath)
{
	return ase::TaskControl::isPaused(normalizeKey(configPath));
}

bool runTask(
	const std::string& taskFile,
	const std::string& configPath,
	const std::string& entryOverride,
	py::object logCallback)
{
	const std::string key = normalizeKey(configPath);
	ase::TaskControl::resetStop(key);

	if (!logCallback.is_none())
	{
		{
			std::lock_guard<std::mutex> lock(g_pyCallbacksMutex);
			g_pyLogKeys.insert(key);
		}
		auto cbPtr = std::make_shared<py::object>(logCallback);
		ase::Logger::setCallback(key, [cbPtr](ase::LogLevel level, const std::string& msg) {
			py::gil_scoped_acquire gil;
			try
			{
				const char* tag = "INFO";
				if (level == ase::LogLevel::Debug) tag = "DEBUG";
				else if (level == ase::LogLevel::Warn) tag = "WARN";
				else if (level == ase::LogLevel::Error) tag = "ERROR";
				(*cbPtr)(std::string("[") + tag + "] " + msg);
			}
			catch (const py::error_already_set&)
			{
				PyErr_Clear();
			}
		});
	}

	SharedDevice* dev = getOrCreateDevice(key);
	if (!dev || !dev->controller)
	{
		ase::Logger::clearCallback(key);
		return false;
	}

	dev->captureService->start(dev->controller.get(), dev->config.captureFps);
	ase::FrameCache::setTaskRunning(key, true);

	ase::OcrClientOptions ocrOpts;
	ocrOpts.host = dev->config.ocrHost;
	ocrOpts.port = dev->config.ocrPort;
	ocrOpts.executablePath = dev->config.ocrExecutable;
	ocrOpts.configName = dev->config.ocrConfig;
	ocrOpts.autoStart = dev->config.ocrAutoStart;
	auto ocr = ase::OcrServicePool::acquire(ocrOpts);

	bool ok = false;
	try
	{
		ase::TaskEngine engine(dev->controller, dev->config, key, ocr);
		py::gil_scoped_release release;
		ok = engine.runTaskFile(taskFile, entryOverride);
	}
	catch (...)
	{
		ase::FrameCache::setTaskRunning(key, false);
		ase::Logger::clearCallback(key);
		std::lock_guard<std::mutex> lock(g_pyCallbacksMutex);
		g_pyLogKeys.erase(key);
		throw;
	}

	ase::FrameCache::setTaskRunning(key, false);
	ase::Logger::clearCallback(key);
	{
		std::lock_guard<std::mutex> lock(g_pyCallbacksMutex);
		g_pyLogKeys.erase(key);
	}
	return ok;
}

py::dict testStep(
	const std::string& configPath,
	const py::dict& stepDict,
	const py::object& varsObj)
{
	const std::string key = normalizeKey(configPath);
	const nlohmann::json stepJson = pyToJson(stepDict);
	const nlohmann::json varsJson = varsObj.is_none() ? nlohmann::json::object() : pyToJson(varsObj);

	SharedDevice* dev = getOrCreateDevice(key);
	if (!dev || !dev->controller)
	{
		py::dict err;
		err["ok"] = false;
		err["matched"] = false;
		err["error"] = "Device controller unavailable";
		return err;
	}

	ase::OcrClientOptions ocrOpts;
	ocrOpts.host = dev->config.ocrHost;
	ocrOpts.port = dev->config.ocrPort;
	ocrOpts.executablePath = dev->config.ocrExecutable;
	ocrOpts.configName = dev->config.ocrConfig;
	ocrOpts.autoStart = dev->config.ocrAutoStart;
	auto ocr = ase::OcrServicePool::acquire(ocrOpts);

	nlohmann::json result;
	{
		py::gil_scoped_release release;
		ase::TaskEngine engine(dev->controller, dev->config, key, ocr);
		result = engine.testStep(stepJson, varsJson);
	}
	if (result.is_object() && !result.contains("ok"))
	{
		result["ok"] = result.value("matched", false);
	}
	return jsonToPy(result).cast<py::dict>();
}

void requestStop(const std::string& configPath)
{
	ase::TaskControl::requestStop(normalizeKey(configPath));
}

void requestStopAll()
{
	ase::TaskControl::requestStopAll();
}

py::bytes latestPng(const std::string& configPath, int maxWidth, int maxHeight, int maxAgeMs)
{
	cv::Mat image;
	if (!ase::FrameCache::latest(normalizeKey(configPath), image, maxAgeMs))
	{
		return py::bytes();
	}
	return matToPngBytes(resizeToFit(image, maxWidth, maxHeight));
}

py::bytes capturePng(const std::string& configPath, int maxWidth, int maxHeight)
{
	const std::string key = normalizeKey(configPath);
	if (!isCaptureRunning(key))
	{
		startCapture(key, 30);
	}

	cv::Mat image;
	bool got = false;
	{
		py::gil_scoped_release release;
		got = ase::FrameCache::waitLatest(key, image, 3000, 500);
		if (!got)
		{
			SharedDevice* dev = getOrCreateDevice(key);
			if (dev && dev->controller)
			{
				image = dev->controller->captureFresh();
			}
		}
	}
	return matToPngBytes(resizeToFit(image, maxWidth, maxHeight));
}

py::list listWindows(const std::string& targetChildClass)
{
	py::list out;
	for (const auto& w : ase::ControllerFactory::listWindows(targetChildClass))
	{
		py::dict d;
		d["hwnd"] = w.handle;
		d["window_id"] = w.handle;
		d["target_hwnd"] = w.targetHandle;
		d["title"] = w.title;
		d["class"] = w.className;
		d["target_class"] = w.targetClass;
		out.append(d);
	}
	return out;
}

bool setWindowStealthBackground(std::uint64_t hwnd, bool enable)
{
#ifdef _WIN32
	return ase::Win32WindowController::setWindowStealthBackground(hwnd, enable);
#else
	(void)hwnd;
	(void)enable;
	return false;
#endif
}

void shutdownAll()
{
	ase::TaskControl::requestStopAll();
	{
		std::lock_guard<std::mutex> lock(g_devicesMutex);
		for (auto& [_, dev] : g_devices)
		{
			if (dev && dev->captureService)
			{
				dev->captureService->stop();
			}
		}
		g_devices.clear();
	}
	ase::OcrServicePool::shutdownAll();
	clearAllPythonCallbacks();
}

} // namespace

PYBIND11_MODULE(autoscript_engine, m)
{
	m.doc() = "Cross-platform (Windows + Ubuntu) C++17 automation engine bindings";

	// Ensure all held py::function / py::object callbacks are released BEFORE Py_Finalize tears down the GIL
	m.add_object("_cleanup", py::capsule([]() {
		shutdownAll();
	}));

	py::class_<PyExecutionContext>(m, "ExecutionContext")
		.def("screen_size", &PyExecutionContext::screenSize)
		.def("click", &PyExecutionContext::click, py::arg("x"), py::arg("y"))
		.def("double_click", &PyExecutionContext::doubleClick, py::arg("x"), py::arg("y"))
		.def("long_click", &PyExecutionContext::longClick, py::arg("x"), py::arg("y"), py::arg("duration_ms") = 1000)
		.def("swipe", &PyExecutionContext::swipe, py::arg("x1"), py::arg("y1"), py::arg("x2"), py::arg("y2"), py::arg("duration_ms") = 300)
		.def("drag", &PyExecutionContext::drag, py::arg("x1"), py::arg("y1"), py::arg("x2"), py::arg("y2"), py::arg("duration_ms") = 500)
		.def("key_press", &PyExecutionContext::keyPress, py::arg("key"))
		.def("input_text", &PyExecutionContext::inputText, py::arg("text"))
		.def("match_template", &PyExecutionContext::matchTemplate,
			py::arg("template_path"),
			py::arg("threshold") = 0.89,
			py::arg("method") = py::none(),
			py::arg("roi") = py::none(),
			py::arg("base_width") = -1,
			py::arg("use_mask") = false,
			py::arg("grayscale") = false)
		.def("match_template_multi", &PyExecutionContext::matchTemplateMulti,
			py::arg("template_path"),
			py::arg("threshold") = 0.89,
			py::arg("method") = py::none(),
			py::arg("min_distance") = 24,
			py::arg("roi") = py::none(),
			py::arg("base_width") = -1,
			py::arg("use_mask") = false,
			py::arg("grayscale") = false)
		.def("match_color", &PyExecutionContext::matchColor,
			py::arg("lower_hsv"),
			py::arg("upper_hsv"),
			py::arg("min_ratio") = 0.05,
			py::arg("roi") = py::none())
		.def("ocr", &PyExecutionContext::ocr, py::arg("roi") = py::none(), py::arg("ocr_config") = "")
		.def("wait_resolve_recognizer", &PyExecutionContext::waitResolveRecognizer,
			py::arg("recognizer"), py::arg("timeout_ms") = 5000, py::arg("interval_ms") = 500)
		.def("snapshot_frame", &PyExecutionContext::snapshotFrame, py::arg("slot") = "default")
		.def("diff_from_snapshot", &PyExecutionContext::diffFromSnapshot, py::arg("slot") = "default")
		.def("get_state", &PyExecutionContext::getState, py::arg("key"), py::arg("default") = py::none())
		.def("set_state", &PyExecutionContext::setState, py::arg("key"), py::arg("value"))
		.def("should_stop", &PyExecutionContext::shouldStop)
		.def("sleep_ms", &PyExecutionContext::sleepMs, py::arg("duration_ms"))
		.def("log", &PyExecutionContext::log, py::arg("message"), py::arg("level") = "info");

	m.def("register_action", &registerPythonAction, py::arg("name"), py::arg("handler"));
	m.def("register_recognizer", &registerPythonRecognizer, py::arg("name"), py::arg("handler"));
	m.def("list_actions", []() { return ase::ActionRegistry::global().listActions(); });
	m.def("list_recognizers", []() { return ase::ActionRegistry::global().listRecognizers(); });

	m.def("set_event_callback", &setEventCallback, py::arg("config_path"), py::arg("callback"));
	m.def("clear_event_callback", &clearEventCallback, py::arg("config_path"));

	m.def("run_task", &runTask,
		py::arg("task_file"),
		py::arg("config_path") = "configs/config.json",
		py::arg("entry") = "",
		py::arg("log_callback") = py::none());
	m.def("test_step", &testStep,
		py::arg("config_path") = "configs/config.json",
		py::arg("step") = py::dict(),
		py::arg("vars") = py::none());
	m.def("pause_task", &pauseTask, py::arg("config_path") = "configs/config.json");
	m.def("resume_task", &resumeTask, py::arg("config_path") = "configs/config.json");
	m.def("is_task_paused", &isTaskPaused, py::arg("config_path") = "configs/config.json");
	m.def("request_stop", &requestStop, py::arg("config_path") = "configs/config.json");
	m.def("request_stop_all", &requestStopAll);

	m.def("start_capture", &startCapture, py::arg("config_path") = "configs/config.json", py::arg("fps") = 30);
	m.def("stop_capture", &stopCapture, py::arg("config_path") = "configs/config.json");
	m.def("is_capture_running", &isCaptureRunning, py::arg("config_path") = "configs/config.json");
	m.def("is_task_running", &isTaskRunning, py::arg("config_path") = "configs/config.json");
	m.def("latest_png", &latestPng,
		py::arg("config_path") = "configs/config.json",
		py::arg("max_width") = 0,
		py::arg("max_height") = 0,
		py::arg("max_age_ms") = 0);
	m.def("capture_png", &capturePng,
		py::arg("config_path") = "configs/config.json",
		py::arg("max_width") = 0,
		py::arg("max_height") = 0);

	m.def("list_windows", &listWindows, py::arg("target_child_class") = "");
	m.def("supported_backends", &ase::ControllerFactory::supportedBackends);
	m.def("set_window_stealth_background", &setWindowStealthBackground, py::arg("hwnd"), py::arg("enable"));
	m.def("shutdown", &shutdownAll);
}
