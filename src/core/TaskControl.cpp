#include "ase/TaskControl.hpp"

#include <chrono>
#include <condition_variable>
#include <memory>
#include <mutex>
#include <unordered_map>
#include <unordered_set>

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
	bool pauseNext = false;
	std::unordered_set<std::string> breakpoints;
	std::uint64_t epoch = 0;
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

void TaskControl::release(const std::string& instanceKey)
{
	std::lock_guard<std::mutex> lock(g_statesMutex);
	g_states.erase(normalizeKey(instanceKey));
}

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
		state->breakpoints.clear();
		state->paused = false;
		state->pauseNext = false;
	}
	state->cv.notify_all();
}

bool TaskControl::shouldStop(const std::string& instanceKey)
{
	auto state = getState(instanceKey);
	std::lock_guard<std::mutex> lock(state->mutex);
	return state->stopRequested;
}

std::uint64_t TaskControl::pauseEpoch(const std::string& instanceKey)
{
	auto state = getState(instanceKey);
	std::lock_guard<std::mutex> lock(state->mutex);
	return state->epoch;
}

void TaskControl::configureDebug(const std::string& key, const std::vector<std::string>& breakpoints, bool pauseOnEntry)
{
	auto state = getState(key);
	std::lock_guard<std::mutex> lock(state->mutex);
	state->breakpoints = std::unordered_set<std::string>(breakpoints.begin(), breakpoints.end());
	state->pauseNext = pauseOnEntry;
}

bool TaskControl::checkpoint(const std::string& key, const std::string& stepId, int depth)
{
	auto state = getState(key);
	std::lock_guard<std::mutex> lock(state->mutex);
	if (state->stopRequested || (!state->pauseNext && (depth != 0 || !state->breakpoints.count(stepId))))
		return false;
	state->pauseNext = false;
	state->paused = true;
	++state->epoch;
	return true;
}

bool TaskControl::stepOnce(const std::string& key)
{
	auto state = getState(key);
	{
		std::lock_guard<std::mutex> lock(state->mutex);
		if (state->stopRequested || !state->paused) return false;
		state->pauseNext = true;
		state->paused = false;
	}
	state->cv.notify_all();
	return true;
}

void TaskControl::pause(const std::string& instanceKey)
{
	auto state = getState(instanceKey);
	{
		std::lock_guard<std::mutex> lock(state->mutex);
		if (!state->paused) ++state->epoch;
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
		state->pauseNext = false;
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
	using Clock = std::chrono::steady_clock;
	auto state = getState(instanceKey);
	std::unique_lock<std::mutex> lock(state->mutex);
	Clock::duration remaining = std::chrono::milliseconds(durationMs);
	for (;;)
	{
		state->cv.wait(lock, [&] { return state->stopRequested || !state->paused; });
		if (state->stopRequested) return false;
		if (remaining <= Clock::duration::zero()) return true;
		const auto start = Clock::now();
		state->cv.wait_for(lock, remaining, [&] { return state->stopRequested || state->paused; });
		remaining -= Clock::now() - start;
	}
}

} // namespace ase
