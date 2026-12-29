#include "Replay.hpp"

#include <atomic>
#include <condition_variable>
#include <filesystem>
#include <fstream>
#include <thread>
#include <opencv2/imgcodecs.hpp>

#include "ase/BuiltinActions.hpp"
#include "ase/EventBus.hpp"
#include "ase/Logger.hpp"
#include "ase/NativeOcr.hpp"
#include "ase/TaskControl.hpp"
#include "ase/TaskEngine.hpp"

namespace ase
{
namespace
{
using Json = nlohmann::json;

// No device factory, OCR server, plugin callbacks or input backend on this path.
class ReplayDevice final : public IController, public IOcrEngine
{
public:
	explicit ReplayDevice(const Json& frames) : m_frames(frames)
	{
		if (!frames.is_array() || frames.empty()) throw std::invalid_argument("Replay requires frames");
		load(0);
	}

	bool ensureReady() override { return true; }
	bool isReady() const override { return true; }
	bool cacheByPixels() const override { return m_native; }
	bool isConnected() const override { return true; }
	std::string backendName() const override { return "replay"; }
	cv::Size screenSize() override { return m_image.size(); }
	cv::Mat captureScreen() override
	{
		if (count >= m_frames.size())
		{
			error = "Replay ran out of frames";
			throw std::runtime_error(error);
		}
		try { if (count) load(count); }
		catch (const std::exception& ex) { error = ex.what(); throw; }
		++count;
		return m_image;
	}

	std::vector<OcrResult> recognize(const cv::Mat& image, const std::string&) override
	{
		std::vector<OcrResult> results;
		cv::Size whole;
		cv::Point offset;
		image.locateROI(whole, offset);
		if (m_native)
		{
			const auto words = nativeOcrEngine()->recognize(image, "");
			for (const auto& word : words)
				detected.push_back({{"frame", count}, {"text", word.text}, {"score", word.score},
					{"bounds", {word.bounds.x + offset.x, word.bounds.y + offset.y,
						word.bounds.width, word.bounds.height}}});
			return words;
		}
		const cv::Rect roi(offset, image.size());
		for (auto word : m_words)
		{
			if (!roi.contains(word.center())) continue;
			word.bounds -= offset;
			results.push_back(word);
		}
		return results;
	}

	void click(int x, int y) override { record("click", {x, y}); }
	void doubleClick(int x, int y) override { record("doubleClick", {x, y}); }
	void longClick(int x, int y, int ms) override { record("longClick", {x, y, ms}); }
	void swipe(int x, int y, int a, int b, int ms) override { record("swipe", {x, y, a, b, ms}); }
	void drag(int x, int y, int a, int b, int ms) override { record("drag", {x, y, a, b, ms}); }
	void keyPress(const std::string& key) override { record("keyPress", {key}); }
	void inputText(const std::string&) override { record("inputText", {"[redacted]"}); }

	size_t count = 0;
	std::string error;
	Json inputs = Json::array();
	Json detected = Json::array();

private:
	void record(const char* action, const Json& args)
	{
		inputs.push_back({{"frame", count}, {"action", action}, {"args", args}});
	}
	void load(size_t index)
	{
		const auto& item = m_frames.at(index);
		if (!item.is_object()) throw std::invalid_argument("Expected a replay frame object");
		if (item.contains("image"))
		{
			const auto path = std::filesystem::u8path(item.at("image").get<std::string>());
			std::ifstream file(path, std::ios::binary);
			if (!file) throw std::invalid_argument("Cannot open replay image: " + path.u8string());
			std::vector<uchar> bytes((std::istreambuf_iterator<char>(file)), {});
			m_image = cv::imdecode(bytes, cv::IMREAD_COLOR);
			if (m_image.empty()) throw std::invalid_argument("Invalid replay image");
		}
		else
		{
			const auto size = item.value("size", std::vector<int>{1280, 720});
			if (size.size() != 2 || size[0] < 1 || size[1] < 1 || size[0] > 8192 || size[1] > 8192)
				throw std::invalid_argument("Invalid replay size");
			m_image = cv::Mat::zeros(size[1], size[0], CV_8UC3);
		}
		m_words.clear();
		m_native = item.contains("image") && !item.contains("ocr");
		if (!item.contains("ocr")) return;
		if (!item.at("ocr").is_array()) throw std::invalid_argument("Expected OCR array");
		for (const auto& word : item.at("ocr"))
		{
			const auto box = word.at("bounds").get<std::vector<int>>();
			if (box.size() != 4 || box[0] < 0 || box[1] < 0 || box[2] <= 0 || box[3] <= 0 ||
				box[0] > m_image.cols - box[2] || box[1] > m_image.rows - box[3])
				throw std::invalid_argument("Invalid OCR bounds");
			m_words.push_back({word.at("text").get<std::string>(), word.value("score", 1.0),
				{box[0], box[1], box[2], box[3]}});
		}
	}

	const Json& m_frames;
	cv::Mat m_image;
	bool m_native = false;
	std::vector<OcrResult> m_words;
};
} // namespace

Json replayTask(const Json& task, const Json& frames, const std::string& entry, int timeoutMs)
{
	if (timeoutMs < 1 || timeoutMs > 300000) throw std::invalid_argument("Invalid replay timeout");
	auto device = std::make_shared<ReplayDevice>(frames);
	ActionRegistry isolated;
	registerBuiltinActions(isolated);
	isolated.unregisterAction("callTask");
	isolated.unregisterAction("screenshot");
	InstanceConfig config;
	config.saveFailureSnapshots = false;
	config.humanizeInput = false;
	static std::atomic<unsigned long long> serial{0};
	const auto key = std::string("ase:replay:") + std::to_string(++serial);
	TaskEngine engine(device, config, key, device, &isolated, true);
	Json events = Json::array(), logs = Json::array();
	struct Cleanup
	{
		std::string key;
		~Cleanup()
		{
			EventBus::clearCallback(key);
			Logger::clearCallback(key);
			TaskControl::release(key);
		}
	} cleanup{key};
	EventBus::setCallback(key, [&](const StepEvent& e) {
		events.push_back({{"frame", device->count}, {"type", e.type}, {"step_id", e.stepId},
			{"action", e.action}, {"ok", e.ok}, {"message", e.message}, {"attempt", e.attempt},
			{"score", e.score}, {"elapsed_ms", e.elapsedMs}});
	});
	Logger::setCallback(key, [&](LogLevel, const std::string& message) { logs.push_back(message); });
	std::mutex mutex;
	std::condition_variable signal;
	bool finished = false, expired = false;
	std::thread timer([&] {
		std::unique_lock<std::mutex> lock(mutex);
		if (!signal.wait_for(lock, std::chrono::milliseconds(timeoutMs), [&] { return finished; }))
		{
			expired = true;
			TaskControl::requestStop(key);
		}
	});
	const bool ok = engine.runTaskJson(task, entry);
	{
		std::lock_guard<std::mutex> lock(mutex);
		finished = true;
	}
	signal.notify_one();
	timer.join();
	if (expired) device->error = "Replay timeout";
	if (!ok && device->error.empty())
	{
		if (!events.empty() && events.back().at("type") == "task_finished")
			device->error = events.back().at("message").get<std::string>();
		if (device->error.empty() || device->error == "All candidate steps failed")
			device->error = logs.empty() ? "Task failed" : logs.back().get<std::string>();
	}
	return {{"ok", ok && device->error.empty()}, {"error", device->error}, {"frames_used", device->count},
		{"inputs", device->inputs}, {"detected", device->detected}, {"events", events}, {"logs", logs}};
}
} // namespace ase
