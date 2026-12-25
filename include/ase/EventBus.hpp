#pragma once

#include <functional>
#include <string>

#include "ase/Types.hpp"

namespace ase
{

using EventCallback = std::function<void(const StepEvent& event)>;

class EventBus
{
public:
	static void setCallback(const std::string& instanceKey, EventCallback callback);
	static void clearCallback(const std::string& instanceKey);
	static void emit(const StepEvent& event);
};

} // namespace ase
