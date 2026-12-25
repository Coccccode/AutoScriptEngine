#include "ase/ControllerFactory.hpp"

#include "ase/AdbController.hpp"
#include "ase/Logger.hpp"

#ifdef _WIN32
#include "win/Win32WindowController.hpp"
#elif defined(__linux__) && defined(ASE_HAS_X11)
#include "linux/X11WindowController.hpp"
#endif

namespace ase
{

std::unique_ptr<IController> ControllerFactory::create(const InstanceConfig& config)
{
	if (config.controlMode == ControlMode::Adb || config.captureBackend == "adb")
	{
		return std::make_unique<AdbController>(config.adbPath, config.deviceSerial);
	}

#ifdef _WIN32
	return std::make_unique<Win32WindowController>(config);
#elif defined(__linux__) && defined(ASE_HAS_X11)
	if (config.captureBackend == "x11" || config.captureBackend == "auto" || config.captureBackend == "window")
	{
		return std::make_unique<X11WindowController>(config);
	}
	return std::make_unique<AdbController>(config.adbPath, config.deviceSerial);
#else
	Logger::warn("factory", "Window backend not compiled on this platform; falling back to ADB.");
	return std::make_unique<AdbController>(config.adbPath, config.deviceSerial);
#endif
}

std::vector<WindowInfo> ControllerFactory::listWindows(const std::string& targetChildClass)
{
#ifdef _WIN32
	return Win32WindowController::listWindows(targetChildClass);
#elif defined(__linux__) && defined(ASE_HAS_X11)
	(void)targetChildClass;
	return X11WindowController::listWindows();
#else
	(void)targetChildClass;
	return {};
#endif
}

std::vector<std::string> ControllerFactory::supportedBackends()
{
	std::vector<std::string> backends;
#ifdef _WIN32
	backends.push_back("wgc");
	backends.push_back("gdi");
#elif defined(__linux__) && defined(ASE_HAS_X11)
	backends.push_back("x11");
#endif
	backends.push_back("adb");
	return backends;
}

} // namespace ase
