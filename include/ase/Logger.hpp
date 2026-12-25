#pragma once

#include <functional>
#include <string>

#include "ase/Types.hpp"

namespace ase
{

using LogCallback = std::function<void(LogLevel level, const std::string& message)>;

class Logger
{
public:
	static void setCallback(const std::string& instanceKey, LogCallback callback);
	static void clearCallback(const std::string& instanceKey);

	static void log(const std::string& instanceKey, LogLevel level, const std::string& message);
	static void debug(const std::string& instanceKey, const std::string& message);
	static void info(const std::string& instanceKey, const std::string& message);
	static void warn(const std::string& instanceKey, const std::string& message);
	static void error(const std::string& instanceKey, const std::string& message);
};

} // namespace ase
