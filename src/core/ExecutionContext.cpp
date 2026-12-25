#include "ase/ExecutionContext.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <iomanip>
#include <sstream>

#include <opencv2/imgcodecs.hpp>

#include "ase/Logger.hpp"
#include "ase/TaskControl.hpp"
#include "ase/TaskEngine.hpp"

namespace ase
{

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

cv::Mat ExecutionContext::capture()
{
	return m_controller.captureScreen();
}

cv::Size ExecutionContext::screenSize()
{
	return m_controller.screenSize();
}

std::optional<MatchResult> ExecutionContext::resolveRecognizer(const nlohmann::json& recognizerSpec)
{
	if (!recognizerSpec.is_object())
	{
		return std::nullopt;
	}

	const std::string type = recognizerSpec.value("type", std::string("template"));
	auto handler = m_engine.findRecognizer(type);
	if (!handler)
	{
		logError("Unknown recognizer type: " + type);
		return std::nullopt;
	}

	cv::Mat frame;
	if (type != "direct")
	{
		frame = capture();
		if (frame.empty())
		{
			logWarn("Capture returned empty frame for recognizer: " + type);
			return std::nullopt;
		}
	}

	return handler(*this, recognizerSpec, frame);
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
		if (shouldStop())
		{
			return std::nullopt;
		}

		auto match = resolveRecognizer(recognizerSpec);
		if (match.has_value())
		{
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

bool ExecutionContext::sleepMs(int durationMs) const
{
	return TaskControl::sleepInterruptible(m_instanceKey, durationMs);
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
	oss << std::setw(4) << std::setfill('0') << m_screenshotCounter++ << "_" << tag << ".png";
	const std::filesystem::path file = dir / oss.str();
	cv::imwrite(file.string(), frame);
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
