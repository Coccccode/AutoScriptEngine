#include "ase/TaskControl.hpp"

#include <chrono>
#include <condition_variable>
#include <memory>
#include <mutex>
#include <unordered_map>

namespace ase
{

namespace
{
struct StopState
{
	std::mutex mutex;
	std::condition_variable cv;
	bool stopRequested = false;
	bool paused = false;
};

std::mutex g_statesMutex;
std::unordered_map<std::string, std::shared_ptr<StopState>> g_states;

std::string normalizeKey(const std::string& key)
{
	return key.empty() ? "default" : key;
}

std::shared_ptr<StopState> getState(const std::string& key)
{
	std::lock_guard<std::mutex> lock(g_statesMutex);
	const auto k = normalizeKey(key);
	auto& ptr = g_states[k];
	if (!ptr)
	{
		ptr = std::make_shared<StopState>();
	}
	return ptr;
}
} // namespace

void TaskControl::requestStop(const std::string& instanceKey)
{
	auto state = getState(instanceKey);
	{
		std::lock_guard<std::mutex> lock(state->mutex);
		state->stopRequested = true;
	}
	state->cv.notify_all();
}

void TaskControl::requestStopAll()
{
	std::unordered_map<std::string, std::shared_ptr<StopState>> snapshot;
	{
		std::lock_guard<std::mutex> lock(g_statesMutex);
		snapshot = g_states;
	}
	for (const auto& kv : snapshot)
	{
		const auto& state = kv.second;
		if (!state) continue;
		{
			std::lock_guard<std::mutex> lock(state->mutex);
			state->stopRequested = true;
		}
		state->cv.notify_all();
	}
}

void TaskControl::resetStop(const std::string& instanceKey)
{
	auto state = getState(instanceKey);
	{
		std::lock_guard<std::mutex> lock(state->mutex);
		state->stopRequested = false;
		state->paused = false;
	}
	state->cv.notify_all();
}

bool TaskControl::shouldStop(const std::string& instanceKey)
{
	auto state = getState(instanceKey);
	std::lock_guard<std::mutex> lock(state->mutex);
	return state->stopRequested;
}

void TaskControl::pause(const std::string& instanceKey)
{
	auto state = getState(instanceKey);
	{
		std::lock_guard<std::mutex> lock(state->mutex);
		state->paused = true;
	}
	state->cv.notify_all();
}

void TaskControl::resume(const std::string& instanceKey)
{
	auto state = getState(instanceKey);
	{
		std::lock_guard<std::mutex> lock(state->mutex);
		state->paused = false;
	}
	state->cv.notify_all();
}

bool TaskControl::isPaused(const std::string& instanceKey)
{
	auto state = getState(instanceKey);
	std::lock_guard<std::mutex> lock(state->mutex);
	return state->paused;
}

bool TaskControl::waitIfPaused(const std::string& instanceKey)
{
	auto state = getState(instanceKey);
	std::unique_lock<std::mutex> lock(state->mutex);
	state->cv.wait(lock, [&] {
		return state->stopRequested || !state->paused;
	});
	return !state->stopRequested;
}

bool TaskControl::sleepInterruptible(const std::string& instanceKey, int durationMs)
{
	if (durationMs <= 0)
	{
		return !shouldStop(instanceKey);
	}
	auto state = getState(instanceKey);
	std::unique_lock<std::mutex> lock(state->mutex);
	const bool stopped = state->cv.wait_for(
		lock,
		std::chrono::milliseconds(durationMs),
		[&] { return state->stopRequested; });
	return !stopped;
}

} // namespace ase
