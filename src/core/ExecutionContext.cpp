#include "ase/ExecutionContext.hpp"

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <iomanip>
#include <sstream>

#include <opencv2/imgcodecs.hpp>

#include "ase/EventBus.hpp"
#include "ase/Logger.hpp"
#include "ase/Random.hpp"
#include "ase/TaskControl.hpp"
#include "ase/TaskEngine.hpp"

namespace ase
{

namespace
{
std::string sanitizeFilename(const std::string& raw)
{
	std::string out;
	out.reserve(raw.size());
	for (unsigned char c : raw)
	{
		if (std::isalnum(c) || c == '-' || c == '_')
		{
			out.push_back(static_cast<char>(c));
		}
		else
		{
			out.push_back('_');
		}
	}
	return out.empty() ? "step" : out;
}
} // namespace

ExecutionContext::ExecutionContext(
	TaskEngine& engine,
	IController& controller,
	VisionEngine& vision,
	IOcrEngine* ocr,
	InstanceConfig config,
	std::string instanceKey)
	: m_engine(engine)
	, m_controller(controller)
	, m_vision(vision)
	, m_ocr(ocr)
	, m_config(std::move(config))
	, m_instanceKey(instanceKey.empty() ? "default" : std::move(instanceKey))
{
}

IController& ExecutionContext::controller()
{
	if (!waitIfPaused()) throw std::runtime_error("Task stopped before input");
	if (!m_controller.isConnected()) throw std::runtime_error("Input target disconnected");
	if (!waitIfPaused()) throw std::runtime_error("Task stopped before input");
	if (m_matchEpoch && *m_matchEpoch != TaskControl::pauseEpoch(m_instanceKey))
		throw std::runtime_error("Target predates pause; recognize again before input");
	return m_controller;
}

void ExecutionContext::clickTarget(const MatchResult& target, const nlohmann::json& step,
	ClickKind kind, cv::Point offset)
{
	const bool precise = step.value("preciseClick", false);
	cv::Point p = target.center;
	cv::Rect area = target.bounds;
	if (target.targetKind == TargetKind::DirectPoint) area = {};
	if (target.targetKind == TargetKind::RandomBox && !precise)
	{
		p.x = Random::rangeInt(area.x, area.x + area.width - 1);
		p.y = Random::rangeInt(area.y, area.y + area.height - 1);
	}
	if (offset != cv::Point{})
	{
		const auto size = screenSize();
		if (size.empty()) throw std::runtime_error("Cannot determine target size");
		p.x = static_cast<int>(std::clamp<long long>(static_cast<long long>(p.x) + offset.x, 0, size.width - 1));
		p.y = static_cast<int>(std::clamp<long long>(static_cast<long long>(p.y) + offset.y, 0, size.height - 1));
	}
	// A box already chose its point. An explicit offset may point outside the recognized widget.
	if (precise || target.targetKind == TargetKind::RandomBox || target.targetKind == TargetKind::Exact || offset != cv::Point{})
		area = cv::Rect(p, cv::Size(1, 1));
	controller().clickAt(p, area, kind, kind == ClickKind::Long ? step.value("durationMs", 1000) : 0);
}

std::vector<OcrResult> ExecutionContext::recognizeText(const cv::Mat& image, const std::string& config)
{
	using Clock = std::chrono::steady_clock;
	if (!m_ocr || image.empty()) return {};
	if (!m_ocr->cacheByPixels()) return m_ocr->recognize(image, config);
	const auto now = Clock::now();
	m_ocrCache.erase(std::remove_if(m_ocrCache.begin(), m_ocrCache.end(),
		[now](const OcrEntry& entry) { return entry.expires <= now; }), m_ocrCache.end());
	const auto bytes = [](const cv::Mat& mat) { return mat.total() * mat.elemSize(); };
	size_t used = 0;
	for (const auto& entry : m_ocrCache)
	{
		used += bytes(entry.image);
		if (entry.config == config && image.size() == entry.image.size() &&
			image.type() == entry.image.type() && cv::norm(image, entry.image, cv::NORM_INF) == 0)
			return entry.results;
	}
	// Keep ROI-local coordinates. A failed transport must never turn into a cached miss.
	auto results = m_ocr->recognize(image, config);
	constexpr size_t budget = 8 * 1024 * 1024;
	if (bytes(image) <= budget)
	{
		while (m_ocrCache.size() >= 4 || used + bytes(image) > budget)
		{
			used -= bytes(m_ocrCache.front().image);
			m_ocrCache.erase(m_ocrCache.begin());
		}
		m_ocrCache.push_back({image.clone(), config, results, Clock::now() + std::chrono::seconds(1)});
	}
	return results;
}

cv::Mat ExecutionContext::capture()
{
	cv::Mat frame = m_controller.captureScreen();
	if (!frame.empty())
	{
		m_lastCapture = frame;
	}
	return frame;
}

cv::Size ExecutionContext::screenSize()
{
	return m_controller.screenSize();
}

std::optional<MatchResult> ExecutionContext::resolveRecognizer(const nlohmann::json& recognizerSpec)
{
	if (!recognizerSpec.is_object()) throw std::invalid_argument("Invalid recognizer");

	const std::string type = recognizerSpec.value("type", std::string("template"));
	cv::Mat frame;
	if (type != "direct")
	{
		frame = capture();
		if (frame.empty())
		{
			throw std::runtime_error("Capture returned empty frame for recognizer: " + type);
		}
	}

	return resolveRecognizer(recognizerSpec, frame);
}

std::optional<MatchResult> ExecutionContext::resolveRecognizer(
	const nlohmann::json& recognizerSpec,
	const cv::Mat& frame)
{
	if (!recognizerSpec.is_object()) throw std::invalid_argument("Invalid recognizer");

	const std::string type = recognizerSpec.value("type", std::string("template"));
	auto handler = m_engine.findRecognizer(type);
	if (!handler)
	{
		throw std::runtime_error("Unknown recognizer type: " + type);
	}

	if (type != "direct" && frame.empty())
	{
		throw std::runtime_error("Empty frame provided for recognizer: " + type);
	}

	if (recognizerSpec.contains("roi"))
	{
		const auto& roi = recognizerSpec.at("roi");
		cv::Point offset;
		if (!roi.is_object() || (type != "direct" && VisionEngine::applyRoi(frame, roi, offset).empty()))
			throw std::invalid_argument("Invalid or out-of-frame ROI");
	}
	auto match = handler(*this, recognizerSpec, frame);

	const bool invert = recognizerSpec.value("invert", false);
	if (invert)
	{
		if (match.has_value())
		{
			match = std::nullopt;
		}
		else
		{
			MatchResult inverted;
			inverted.center = cv::Point(0, 0);
			inverted.bounds = cv::Rect(0, 0, 0, 0);
			inverted.score = 1.0;
			inverted.label = "inverted:" + type;
			match = inverted;
		}
	}

	if (match) bindMatch(*match, TaskControl::pauseEpoch(m_instanceKey));
	return match;
}

void ExecutionContext::bindMatch(const MatchResult& match, std::uint64_t epoch)
{
	m_matchEpoch = epoch;
	m_lastMatch = match;
	m_state["_lastMatch"] = {
		{ "x", match.center.x },
		{ "y", match.center.y },
		{ "score", match.score },
		{ "label", match.label },
		{ "bounds", {
			{ "x", match.bounds.x },
			{ "y", match.bounds.y },
			{ "w", match.bounds.width },
			{ "h", match.bounds.height }
		} }
	};
}

std::optional<MatchResult> ExecutionContext::waitResolveRecognizer(
	const nlohmann::json& recognizerSpec,
	int timeoutMs,
	int intervalMs)
{
	intervalMs = std::max(50, intervalMs);
	const auto start = std::chrono::steady_clock::now();

	while (true)
	{
		if (!waitIfPaused())
		{
			return std::nullopt;
		}

		const auto epoch = TaskControl::pauseEpoch(m_instanceKey);
		auto match = resolveRecognizer(recognizerSpec);
		if (!waitIfPaused()) return std::nullopt;
		if (epoch != TaskControl::pauseEpoch(m_instanceKey)) continue;
		if (match.has_value())
		{
			m_matchEpoch = epoch;
			return match;
		}

		if (timeoutMs <= 0)
		{
			return std::nullopt;
		}

		const auto elapsedMs = std::chrono::duration_cast<std::chrono::milliseconds>(
			std::chrono::steady_clock::now() - start).count();
		if (elapsedMs >= timeoutMs)
		{
			return std::nullopt;
		}

		const int remainingMs = static_cast<int>(timeoutMs - elapsedMs);
		if (!sleepMs(std::min(intervalMs, remainingMs)))
		{
			return std::nullopt;
		}
	}
}

bool ExecutionContext::shouldStop() const
{
	return TaskControl::shouldStop(m_instanceKey);
}

bool ExecutionContext::waitIfPaused() const
{
	return TaskControl::waitIfPaused(m_instanceKey);
}

bool ExecutionContext::sleepMs(int durationMs) const
{
	return TaskControl::sleepInterruptible(m_instanceKey, durationMs);
}

void ExecutionContext::emitEvent(StepEvent event) const
{
	if (event.instanceKey.empty())
	{
		event.instanceKey = m_instanceKey;
	}
	EventBus::emit(event);
}

void ExecutionContext::logDebug(const std::string& msg) const
{
	Logger::debug(m_instanceKey, msg);
}

void ExecutionContext::logInfo(const std::string& msg) const
{
	Logger::info(m_instanceKey, msg);
}

void ExecutionContext::logWarn(const std::string& msg) const
{
	Logger::warn(m_instanceKey, msg);
}

void ExecutionContext::logError(const std::string& msg) const
{
	Logger::error(m_instanceKey, msg);
}

void ExecutionContext::saveDebugScreenshot(const cv::Mat& frame, const std::string& tag)
{
	if (!m_config.debugSaveScreenshots || frame.empty())
	{
		return;
	}

	std::error_code ec;
	const std::filesystem::path dir = std::filesystem::path(m_config.artifactsDir) / "screenshots";
	std::filesystem::create_directories(dir, ec);

	std::ostringstream oss;
	oss << std::setw(4) << std::setfill('0') << m_screenshotCounter++ << "_" << sanitizeFilename(tag) << ".png";
	const std::filesystem::path file = dir / oss.str();
	cv::imwrite(file.string(), frame);
}

std::string ExecutionContext::saveFailureDiagnostic(
	const cv::Mat& frame,
	const std::string& stepId,
	const nlohmann::json& recognizerSpec)
{
	if (!m_config.saveFailureSnapshots || frame.empty())
	{
		return {};
	}

	std::error_code ec;
	const std::filesystem::path dir = std::filesystem::path(m_config.artifactsDir) / "failures";
	std::filesystem::create_directories(dir, ec);

	nlohmann::json roiJson = nlohmann::json::object();
	std::string label = "FAIL " + stepId;
	if (recognizerSpec.is_object())
	{
		if (recognizerSpec.contains("roi") && recognizerSpec["roi"].is_object())
		{
			roiJson = recognizerSpec["roi"];
		}
		if (recognizerSpec.contains("type") && recognizerSpec["type"].is_string())
		{
			label += " (" + recognizerSpec["type"].get<std::string>() + ")";
		}
	}

	cv::Mat annotated = VisionEngine::renderDiagnosticOverlay(frame, roiJson, std::nullopt, label);
	if (annotated.empty())
	{
		return {};
	}

	std::ostringstream oss;
	oss << std::setw(4) << std::setfill('0') << m_failureCounter++ << "_" << sanitizeFilename(stepId) << ".png";
	const std::filesystem::path file = dir / oss.str();
	if (!cv::imwrite(file.string(), annotated))
	{
		return {};
	}
	return file.string();
}

int ExecutionContext::resolveX(const nlohmann::json& val, int screenW) const
{
	if (!val.is_number()) return 0;
	const double v = val.get<double>();
	if (v >= 0.0 && v <= 1.0 && screenW > 1)
	{
		return static_cast<int>(std::round(v * screenW));
	}
	return static_cast<int>(std::round(v));
}

int ExecutionContext::resolveY(const nlohmann::json& val, int screenH) const
{
	if (!val.is_number()) return 0;
	const double v = val.get<double>();
	if (v >= 0.0 && v <= 1.0 && screenH > 1)
	{
		return static_cast<int>(std::round(v * screenH));
	}
	return static_cast<int>(std::round(v));
}

} // namespace ase
