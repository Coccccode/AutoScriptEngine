#include "ase/ControllerFactory.hpp"

#include <cstdlib>

#include "ase/AdbController.hpp"
#include "ase/Logger.hpp"

#ifdef _WIN32
#include "win/Win32WindowController.hpp"
#elif defined(__linux__)
#include "linux/WaylandController.hpp"
#ifdef ASE_HAS_X11
#include "linux/X11WindowController.hpp"
#endif
#endif

namespace ase
{

namespace
{
#ifdef __linux__
bool isEnvNonEmpty(const char* name)
{
	const char* val = std::getenv(name);
	return val != nullptr && val[0] != '\0';
}
#endif
} // namespace

static std::unique_ptr<IController> createBackend(const InstanceConfig& config)
{
	if (config.controlMode == ControlMode::Adb)
	{
		return std::make_unique<AdbController>(
			config.adbPath,
			config.deviceSerial,
			config.adbPersistentShell,
			config.humanizeInput);
	}

#ifdef _WIN32
	return std::make_unique<Win32WindowController>(config);
#elif defined(__linux__)
	if (config.captureBackend == "wayland")
	{
		return std::make_unique<WaylandController>(config);
	}

	const bool hasWayland = isEnvNonEmpty("WAYLAND_DISPLAY");
	const bool hasX11Display = isEnvNonEmpty("DISPLAY");

	if (config.captureBackend == "auto" || config.captureBackend == "window")
	{
		if (hasWayland && !hasX11Display)
		{
			return std::make_unique<WaylandController>(config);
		}
#ifdef ASE_HAS_X11
		return std::make_unique<X11WindowController>(config);
#else
		if (hasWayland)
		{
			return std::make_unique<WaylandController>(config);
		}
		throw std::runtime_error("No window capture backend available");
#endif
	}

	if (config.captureBackend == "x11")
	{
#ifdef ASE_HAS_X11
		return std::make_unique<X11WindowController>(config);
#else
		throw std::runtime_error("X11 backend not compiled");
#endif
	}

	throw std::runtime_error("Unsupported window backend: " + config.captureBackend);
#else
	throw std::runtime_error("Window backend not compiled");
#endif
}

std::unique_ptr<CachedController> ControllerFactory::create(const InstanceConfig& config, const std::string& instanceKey)
{
	return std::make_unique<CachedController>(createBackend(config), instanceKey, instanceKey.empty() ? -1 : 250,
		config.humanizeInput ? std::optional(config.humanization) : std::nullopt);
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
#elif defined(__linux__)
#ifdef ASE_HAS_X11
	backends.push_back("x11");
#endif
	backends.push_back("wayland");
#endif
	backends.push_back("adb");
	return backends;
}

} // namespace ase
