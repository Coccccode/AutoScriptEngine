#pragma once

#include <string>

namespace ase
{

class TaskControl
{
public:
	static void requestStop(const std::string& instanceKey = "default");
	static void requestStopAll();
	static void resetStop(const std::string& instanceKey = "default");
	static bool shouldStop(const std::string& instanceKey = "default");

	// Sleeps up to durationMs, returning false immediately if stop is requested.
	static bool sleepInterruptible(const std::string& instanceKey, int durationMs);
};

} // namespace ase
