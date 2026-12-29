#include "ase/Types.hpp"

#include <algorithm>
#include <cstdlib>
#include <fstream>
#include <stdexcept>

namespace ase
{

namespace
{
std::string defaultBackendForPlatform(ControlMode mode)
{
	if (mode == ControlMode::Adb)
	{
		return "adb";
	}
#ifdef _WIN32
	return "wgc";
#else
	return "x11";
#endif
}
} // namespace

InstanceConfig InstanceConfig::fromJson(const nlohmann::json& j)
{
	InstanceConfig cfg;
	if (!j.is_object() || (!j.contains("controlMode") && !j.contains("controlType")))
		throw std::invalid_argument("Missing controlMode");
	const auto& modeValue = j.at(j.contains("controlType") ? "controlType" : "controlMode");
	if (modeValue != "adb" && modeValue != "ADB" && modeValue != "window" && modeValue != "WINDOW"
		&& !(j.contains("controlType") && modeValue.is_number_integer() && (modeValue == 0 || modeValue == 1)))
		throw std::invalid_argument("Invalid control mode");

	cfg.instanceName = j.value("instanceName", cfg.instanceName);

	cfg.controlMode = (modeValue == "adb" || modeValue == "ADB" || modeValue == 0)
		? ControlMode::Adb : ControlMode::Window;

	cfg.captureBackend = j.value("captureBackend", defaultBackendForPlatform(cfg.controlMode));
	if (cfg.captureBackend == "adb" && cfg.controlMode != ControlMode::Adb)
		throw std::invalid_argument("Window target cannot use ADB capture");

	cfg.inputMode = j.value("inputMode", cfg.inputMode);
	cfg.windowTitle = j.value("windowName", j.value("windowTitle", std::string{}));
	cfg.targetWindowClass = j.value("targetWindowName", j.value("targetWindowClass", std::string{}));
	cfg.adbPath = j.value("adbPath", cfg.adbPath);
	cfg.deviceSerial = j.value("deviceSerial", std::string{});
	cfg.adbPersistentShell = j.value("adbPersistentShell", cfg.adbPersistentShell);

	if (j.contains("device") && j["device"].is_object())
	{
		const auto& dev = j["device"];
		if (dev.contains("hwnd") && dev["hwnd"].is_number_unsigned())
		{
			cfg.windowHandle = dev["hwnd"].get<std::uint64_t>();
		}
		else if (dev.contains("window_id") && dev["window_id"].is_number_unsigned())
		{
			cfg.windowHandle = dev["window_id"].get<std::uint64_t>();
		}
		if (dev.contains("target_hwnd") && dev["target_hwnd"].is_number_unsigned())
		{
			cfg.targetWindowHandle = dev["target_hwnd"].get<std::uint64_t>();
		}
		if (cfg.windowTitle.empty() && dev.contains("title") && dev["title"].is_string())
		{
			cfg.windowTitle = dev["title"].get<std::string>();
		}
		if (cfg.targetWindowClass.empty() && dev.contains("target_class") && dev["target_class"].is_string())
		{
			cfg.targetWindowClass = dev["target_class"].get<std::string>();
		}
		if (cfg.deviceSerial.empty() && dev.contains("serial") && dev["serial"].is_string())
		{
			cfg.deviceSerial = dev["serial"].get<std::string>();
		}
	}

	if (j.contains("ocr") && j["ocr"].is_object())
	{
		const auto& ocr = j["ocr"];
		cfg.ocrBackend = ocr.value("backend", cfg.ocrBackend);
		cfg.ocrHost = ocr.value("host", cfg.ocrHost);
		cfg.ocrTimeoutMs = std::clamp(ocr.value("timeoutMs", cfg.ocrTimeoutMs), 100, 120000);
		cfg.ocrPort = ocr.value("port", cfg.ocrPort);
		cfg.ocrExecutable = ocr.value("executable", cfg.ocrExecutable);
		cfg.ocrConfig = ocr.value("config", cfg.ocrConfig);
		cfg.ocrAutoStart = ocr.value("autoStart", cfg.ocrAutoStart);
	}
	else
	{
		cfg.ocrHost = j.value("ocrHost", cfg.ocrHost);
		cfg.ocrPort = j.value("ocrPort", cfg.ocrPort);
		cfg.ocrExecutable = j.value("ocrExecutable", cfg.ocrExecutable);
		cfg.ocrConfig = j.value("ocrConfig", cfg.ocrConfig);
		cfg.ocrAutoStart = j.value("ocrAutoStart", cfg.ocrAutoStart);
	}

	cfg.baseWidth = j.value("baseWidth", cfg.baseWidth);
	cfg.captureFps = j.value("captureFps", cfg.captureFps);
	cfg.debugSaveScreenshots = j.value("debugSaveScreenshots", cfg.debugSaveScreenshots);
	cfg.saveFailureSnapshots = j.value("saveFailureSnapshots", cfg.saveFailureSnapshots);
	cfg.humanizeInput = j.value("humanizeInput", cfg.humanizeInput);
	if (j.contains("humanization")) cfg.humanization = Humanization::fromJson(j.at("humanization"));
	cfg.artifactsDir = j.value("artifactsDir", cfg.artifactsDir);
	cfg.taskFile = j.value("taskFile", cfg.taskFile);
	cfg.runTaskName = j.value("runTaskName", cfg.runTaskName);

	return cfg;
}

std::string InstanceConfig::defaultPath()
{
	if (const char* dir = std::getenv("ASE_CONFIG_DIR"); dir && *dir)
		return (std::filesystem::path(dir) / "config.json").string();
	const std::filesystem::path local("configs/local/config.json");
	if (std::filesystem::exists(local) || std::filesystem::exists(local.parent_path() / ".initialized"))
		return local.string();
	return "configs/config.json";
}

InstanceConfig InstanceConfig::loadFromFile(const std::filesystem::path& path)
{
	std::ifstream file(path, std::ios::binary);
	if (!file.is_open())
	{
		throw std::runtime_error("Cannot open configuration: " + path.string());
	}
	try
	{
		nlohmann::json j = nlohmann::json::parse(file);
		return fromJson(j);
	}
	catch (const std::exception& ex)
	{
		throw std::runtime_error("Invalid configuration " + path.string() + ": " + ex.what());
	}
}

nlohmann::json InstanceConfig::toJson() const
{
	return nlohmann::json{
		{ "instanceName", instanceName },
		{ "controlMode", controlMode == ControlMode::Adb ? "adb" : "window" },
		{ "captureBackend", captureBackend },
		{ "inputMode", inputMode },
		{ "windowName", windowTitle },
		{ "targetWindowName", targetWindowClass },
		{ "adbPath", adbPath },
		{ "deviceSerial", deviceSerial },
		{ "adbPersistentShell", adbPersistentShell },
		{ "ocr", {
			{ "backend", ocrBackend },
			{ "host", ocrHost },
			{ "port", ocrPort },
			{ "timeoutMs", ocrTimeoutMs },
			{ "executable", ocrExecutable },
			{ "config", ocrConfig },
			{ "autoStart", ocrAutoStart }
		} },
		{ "baseWidth", baseWidth },
		{ "captureFps", captureFps },
		{ "debugSaveScreenshots", debugSaveScreenshots },
		{ "saveFailureSnapshots", saveFailureSnapshots },
		{ "humanizeInput", humanizeInput },
		{ "humanization", humanization.toJson() },
		{ "artifactsDir", artifactsDir },
		{ "taskFile", taskFile },
		{ "runTaskName", runTaskName }
	};
}

} // namespace ase
