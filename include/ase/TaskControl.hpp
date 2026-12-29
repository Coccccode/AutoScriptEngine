#pragma once

#include <string>
#include <vector>
#include <cstdint>

namespace ase
{

class TaskControl
{
public:
	static void release(const std::string& instanceKey);
	static void requestStop(const std::string& instanceKey = "default");
	static void requestStopAll();
	static void resetStop(const std::string& instanceKey = "default");
	static bool shouldStop(const std::string& instanceKey = "default");

	static std::uint64_t pauseEpoch(const std::string& instanceKey);
	static void configureDebug(const std::string& key, const std::vector<std::string>& breakpoints, bool pauseOnEntry);
	static bool checkpoint(const std::string& key, const std::string& stepId, int depth);
	static bool stepOnce(const std::string& key);
	static void pause(const std::string& instanceKey = "default");
	static void resume(const std::string& instanceKey = "default");
	static bool isPaused(const std::string& instanceKey = "default");

	// Blocks while paused; returns false immediately if stop is requested, true once resumed.
	static bool waitIfPaused(const std::string& instanceKey = "default");

	// Sleeps up to durationMs, returning false immediately if stop is requested.
	static bool sleepInterruptible(const std::string& instanceKey, int durationMs);
};

} // namespace ase
