#include "ase/EventBus.hpp"

#include <mutex>
#include <unordered_map>

namespace ase
{

namespace
{
std::mutex g_eventMutex;
std::unordered_map<std::string, EventCallback> g_eventCallbacks;

std::string normalizeKey(const std::string& key)
{
	return key.empty() ? "default" : key;
}
} // namespace

void EventBus::setCallback(const std::string& instanceKey, EventCallback callback)
{
	std::lock_guard<std::mutex> lock(g_eventMutex);
	const auto key = normalizeKey(instanceKey);
	if (callback)
	{
		g_eventCallbacks[key] = std::move(callback);
	}
	else
	{
		g_eventCallbacks.erase(key);
	}
}

void EventBus::clearCallback(const std::string& instanceKey)
{
	std::lock_guard<std::mutex> lock(g_eventMutex);
	g_eventCallbacks.erase(normalizeKey(instanceKey));
}

void EventBus::emit(const StepEvent& event)
{
	EventCallback cb;
	{
		std::lock_guard<std::mutex> lock(g_eventMutex);
		auto it = g_eventCallbacks.find(normalizeKey(event.instanceKey));
		if (it != g_eventCallbacks.end())
		{
			cb = it->second;
		}
	}

	if (cb)
	{
		try
		{
			cb(event);
		}
		catch (...)
		{
		}
	}
}

} // namespace ase
