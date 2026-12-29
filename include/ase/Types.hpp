#pragma once

#include "ase/Humanization.hpp"
#include <cstdint>
#include <filesystem>
#include <optional>
#include <string>
#include <vector>

#include <nlohmann/json.hpp>
#include <opencv2/core.hpp>

namespace ase
{

enum class ControlMode
{
	Adb = 0,
	Window = 1
};

enum class LogLevel
{
	Debug = 0,
	Info = 1,
	Warn = 2,
	Error = 3
};

enum class TargetKind { Recognized, DirectPoint, RandomBox, Exact };

struct MatchResult
{
	cv::Point center{ 0, 0 };
	cv::Rect bounds{ 0, 0, 0, 0 };
	double score = 0.0;
	std::string label;
	TargetKind targetKind = TargetKind::Recognized;
};

struct OcrResult
{
	std::string text;
	double score = 0.0;
	cv::Rect bounds{ 0, 0, 0, 0 };

	cv::Point center() const
	{
		return cv::Point(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2);
	}
};

struct StepEvent
{
	std::string type; // step_*, task_*, transition_*, exception_matched, watchdog_triggered
	std::string instanceKey;
	std::string taskName;
	std::string stepId;
	std::string action;
	bool ok = false;
	double score = 0.0;
	cv::Rect bounds{ 0, 0, 0, 0 };
	int elapsedMs = 0;
	int attempt = 0;
	std::string message;
	nlohmann::json variables;
};

struct InstanceConfig
{
	std::string instanceName = "Instance 1";
	ControlMode controlMode = ControlMode::Adb;
	std::string captureBackend = "auto"; // auto | wgc | gdi | x11 | wayland | adb
	std::string inputMode = "send_message"; // Win32: send_message | post_message | send_input

	// Window controller settings (Windows / Linux X11 / Wayland)
	std::string windowTitle;
	std::string targetWindowClass;
	std::uint64_t windowHandle = 0;       // HWND on Windows, X11 Window ID on Linux
	std::uint64_t targetWindowHandle = 0; // Child HWND on Windows (optional)

	// ADB settings (Windows + Linux)
	std::string adbPath = "adb";
	std::string deviceSerial;
	bool adbPersistentShell = true;

	// OCR settings
	std::string ocrBackend = "auto"; // auto | native | tcp
	std::string ocrHost = "127.0.0.1";
	int ocrPort = 8888;
	int ocrTimeoutMs = 10000;
	std::string ocrExecutable;
	std::string ocrConfig = "config_chinese.txt";
	bool ocrAutoStart = true;

	// Engine runtime settings
	int baseWidth = 1280; // Reference width for template scaling (0 = disable scaling)
	int captureFps = 30;
	bool debugSaveScreenshots = false;
	bool saveFailureSnapshots = true;
	bool humanizeInput = true;
	Humanization humanization;
	std::string artifactsDir = "artifacts";

	// UI metadata
	std::string taskFile;
	std::string runTaskName;

	static InstanceConfig fromJson(const nlohmann::json& j);
	static std::string defaultPath();
	static InstanceConfig loadFromFile(const std::filesystem::path& path);
	nlohmann::json toJson() const;
};

} // namespace ase
