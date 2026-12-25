#pragma once

#include <memory>
#include <optional>
#include <string>
#include <vector>

#include <nlohmann/json.hpp>
#include <opencv2/core.hpp>

#include "ase/IController.hpp"
#include "ase/IOcrEngine.hpp"
#include "ase/Types.hpp"
#include "ase/Vision.hpp"

namespace ase
{

class TaskEngine;

class ExecutionContext
{
public:
	ExecutionContext(
		TaskEngine& engine,
		IController& controller,
		VisionEngine& vision,
		IOcrEngine* ocr,
		InstanceConfig config,
		std::string instanceKey);

	IController& controller() { return m_controller; }
	VisionEngine& vision() { return m_vision; }
	IOcrEngine* ocr() { return m_ocr; }
	TaskEngine& engine() { return m_engine; }
	const InstanceConfig& config() const { return m_config; }
	const std::string& instanceKey() const { return m_instanceKey; }

	// Blackboard state shared across steps and plugins within a run
	nlohmann::json& state() { return m_state; }
	const nlohmann::json& state() const { return m_state; }

	// Active task defaults (timeoutMs, intervalMs, ocrConfig, baseWidth, etc.)
	nlohmann::json& defaults() { return m_defaults; }
	const nlohmann::json& defaults() const { return m_defaults; }

	cv::Mat capture();
	const cv::Mat& lastCapture() const { return m_lastCapture; }
	cv::Size screenSize();

	std::optional<MatchResult> resolveRecognizer(const nlohmann::json& recognizerSpec);
	std::optional<MatchResult> resolveRecognizer(const nlohmann::json& recognizerSpec, const cv::Mat& frame);
	std::optional<MatchResult> waitResolveRecognizer(
		const nlohmann::json& recognizerSpec,
		int timeoutMs,
		int intervalMs);

	const std::optional<MatchResult>& lastMatch() const { return m_lastMatch; }
	void clearLastMatch() { m_lastMatch.reset(); }

	bool shouldStop() const;
	bool waitIfPaused() const;
	bool sleepMs(int durationMs) const;

	void emitEvent(StepEvent event) const;

	void logDebug(const std::string& msg) const;
	void logInfo(const std::string& msg) const;
	void logWarn(const std::string& msg) const;
	void logError(const std::string& msg) const;

	void saveDebugScreenshot(const cv::Mat& frame, const std::string& tag);
	std::string saveFailureDiagnostic(
		const cv::Mat& frame,
		const std::string& stepId,
		const nlohmann::json& recognizerSpec);

	// Helper for resolving pixel or [0..1] normalized coordinates against current screen size
	int resolveX(const nlohmann::json& val, int screenW) const;
	int resolveY(const nlohmann::json& val, int screenH) const;

private:
	TaskEngine& m_engine;
	IController& m_controller;
	VisionEngine& m_vision;
	IOcrEngine* m_ocr;
	InstanceConfig m_config;
	std::string m_instanceKey;
	nlohmann::json m_state = nlohmann::json::object();
	nlohmann::json m_defaults = nlohmann::json::object();
	cv::Mat m_lastCapture;
	std::optional<MatchResult> m_lastMatch;
	int m_screenshotCounter = 0;
	int m_failureCounter = 0;
};

} // namespace ase
