#pragma once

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

struct MatchResult
{
	cv::Point center{ 0, 0 };
	cv::Rect bounds{ 0, 0, 0, 0 };
	double score = 0.0;
	std::string label;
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

struct InstanceConfig
{
	std::string instanceName = "Instance 1";
	ControlMode controlMode = ControlMode::Adb;
	std::string captureBackend = "auto"; // auto | wgc | gdi | x11 | adb

	// Window controller settings (Windows / Linux X11)
	std::string windowTitle;
	std::string targetWindowClass;
	std::uint64_t windowHandle = 0;       // HWND on Windows, X11 Window ID on Linux
	std::uint64_t targetWindowHandle = 0; // Child HWND on Windows (optional)

	// ADB settings (Windows + Linux)
	std::string adbPath = "adb";
	std::string deviceSerial;

	// OCR settings
	std::string ocrHost = "127.0.0.1";
	int ocrPort = 8888;
	std::string ocrExecutable;
	std::string ocrConfig = "config_chinese.txt";
	bool ocrAutoStart = true;

	// Engine runtime settings
	int baseWidth = 1280; // Reference width for template scaling (0 = disable scaling)
	int captureFps = 30;
	bool debugSaveScreenshots = false;
	std::string artifactsDir = "artifacts";

	// UI metadata
	std::string taskFile;
	std::string runTaskName;

	static InstanceConfig fromJson(const nlohmann::json& j);
	static InstanceConfig loadFromFile(const std::filesystem::path& path);
	nlohmann::json toJson() const;
};

} // namespace ase
