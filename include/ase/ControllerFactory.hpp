#pragma once

#include <memory>
#include <string>
#include <vector>

#include "ase/CachedController.hpp"
#include "ase/Types.hpp"

namespace ase
{

struct WindowInfo
{
	std::uint64_t handle = 0;
	std::uint64_t targetHandle = 0;
	std::string title;
	std::string className;
	std::string targetClass;
};

class ControllerFactory
{
public:
	// Use the same instance key as TaskEngine for cache invalidation and pause/stop.
	static std::unique_ptr<CachedController> create(const InstanceConfig& config,
		const std::string& instanceKey = "");
	static std::vector<WindowInfo> listWindows(const std::string& targetChildClass = "");
	static std::vector<std::string> supportedBackends();
};

} // namespace ase
