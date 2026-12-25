#include "ase/Logger.hpp"

#include <iostream>
#include <mutex>
#include <unordered_map>

namespace ase
{

namespace
{
std::mutex g_callbackMutex;
std::mutex g_consoleMutex;
std::unordered_map<std::string, LogCallback> g_callbacks;

const char* levelTag(LogLevel level)
{
	switch (level)
	{
		case LogLevel::Debug: return "DEBUG";
		case LogLevel::Info:  return "INFO";
		case LogLevel::Warn:  return "WARN";
		case LogLevel::Error: return "ERROR";
	}
	return "INFO";
}

std::string normalizeKey(const std::string& key)
{
	return key.empty() ? "default" : key;
}
} // namespace

void Logger::setCallback(const std::string& instanceKey, LogCallback callback)
{
	std::lock_guard<std::mutex> lock(g_callbackMutex);
	const auto key = normalizeKey(instanceKey);
	if (callback)
	{
		g_callbacks[key] = std::move(callback);
	}
	else
	{
		g_callbacks.erase(key);
	}
}

void Logger::clearCallback(const std::string& instanceKey)
{
	std::lock_guard<std::mutex> lock(g_callbackMutex);
	g_callbacks.erase(normalizeKey(instanceKey));
}

void Logger::log(const std::string& instanceKey, LogLevel level, const std::string& message)
{
	LogCallback cb;
	{
		std::lock_guard<std::mutex> lock(g_callbackMutex);
		auto it = g_callbacks.find(normalizeKey(instanceKey));
		if (it != g_callbacks.end())
		{
			cb = it->second;
		}
	}

	if (cb)
	{
		try
		{
			cb(level, message);
		}
		catch (...)
		{
		}
		return;
	}

	std::lock_guard<std::mutex> lock(g_consoleMutex);
	std::ostream& out = (level == LogLevel::Error || level == LogLevel::Warn) ? std::cerr : std::cout;
	out << "[" << levelTag(level) << "] " << message << std::endl;
}

void Logger::debug(const std::string& instanceKey, const std::string& message)
{
	log(instanceKey, LogLevel::Debug, message);
}

void Logger::info(const std::string& instanceKey, const std::string& message)
{
	log(instanceKey, LogLevel::Info, message);
}

void Logger::warn(const std::string& instanceKey, const std::string& message)
{
	log(instanceKey, LogLevel::Warn, message);
}

void Logger::error(const std::string& instanceKey, const std::string& message)
{
	log(instanceKey, LogLevel::Error, message);
}

} // namespace ase
