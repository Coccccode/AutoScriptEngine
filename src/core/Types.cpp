#include "ase/Types.hpp"

#include <fstream>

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
	if (!j.is_object())
	{
		return cfg;
	}

	cfg.instanceName = j.value("instanceName", cfg.instanceName);

	if (j.contains("controlType"))
	{
		if (j["controlType"].is_number_integer())
		{
			cfg.controlMode = j["controlType"].get<int>() == 0 ? ControlMode::Adb : ControlMode::Window;
		}
		else if (j["controlType"].is_string())
		{
			const auto mode = j["controlType"].get<std::string>();
			cfg.controlMode = (mode == "adb" || mode == "ADB") ? ControlMode::Adb : ControlMode::Window;
		}
	}
	else if (j.contains("controlMode") && j["controlMode"].is_string())
	{
		const auto mode = j["controlMode"].get<std::string>();
		cfg.controlMode = (mode == "adb" || mode == "ADB") ? ControlMode::Adb : ControlMode::Window;
	}

	cfg.captureBackend = j.value("captureBackend", defaultBackendForPlatform(cfg.controlMode));
	if (cfg.captureBackend == "adb")
	{
		cfg.controlMode = ControlMode::Adb;
	}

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
		cfg.ocrHost = ocr.value("host", cfg.ocrHost);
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
	cfg.artifactsDir = j.value("artifactsDir", cfg.artifactsDir);
	cfg.taskFile = j.value("taskFile", cfg.taskFile);
	cfg.runTaskName = j.value("runTaskName", cfg.runTaskName);

	return cfg;
}

InstanceConfig InstanceConfig::loadFromFile(const std::filesystem::path& path)
{
	std::ifstream file(path, std::ios::binary);
	if (!file.is_open())
	{
		return InstanceConfig{};
	}
	try
	{
		nlohmann::json j = nlohmann::json::parse(file);
		return fromJson(j);
	}
	catch (...)
	{
		return InstanceConfig{};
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
			{ "host", ocrHost },
			{ "port", ocrPort },
			{ "executable", ocrExecutable },
			{ "config", ocrConfig },
			{ "autoStart", ocrAutoStart }
		} },
		{ "baseWidth", baseWidth },
		{ "captureFps", captureFps },
		{ "debugSaveScreenshots", debugSaveScreenshots },
		{ "saveFailureSnapshots", saveFailureSnapshots },
		{ "humanizeInput", humanizeInput },
		{ "artifactsDir", artifactsDir },
		{ "taskFile", taskFile },
		{ "runTaskName", runTaskName }
	};
}

} // namespace ase
