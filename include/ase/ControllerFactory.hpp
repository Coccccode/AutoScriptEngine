#pragma once

#include <memory>
#include <string>
#include <vector>

#include "ase/IController.hpp"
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
	static std::unique_ptr<IController> create(const InstanceConfig& config);
	static std::vector<WindowInfo> listWindows(const std::string& targetChildClass = "");
	static std::vector<std::string> supportedBackends();
};

} // namespace ase
