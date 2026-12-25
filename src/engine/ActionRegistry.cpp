#include "ase/ActionRegistry.hpp"

#include <algorithm>

#include "ase/BuiltinActions.hpp"

namespace ase
{

ActionRegistry& ActionRegistry::global()
{
	static ActionRegistry instance;
	static std::once_flag initFlag;
	std::call_once(initFlag, [] {
		registerBuiltinActions(instance);
	});
	return instance;
}

void ActionRegistry::registerAction(const std::string& name, ActionHandler handler)
{
	std::lock_guard<std::mutex> lock(m_mutex);
	if (handler)
	{
		m_actions[name] = std::move(handler);
	}
}

void ActionRegistry::unregisterAction(const std::string& name)
{
	std::lock_guard<std::mutex> lock(m_mutex);
	m_actions.erase(name);
}

ActionHandler ActionRegistry::findAction(const std::string& name) const
{
	std::lock_guard<std::mutex> lock(m_mutex);
	auto it = m_actions.find(name);
	return it != m_actions.end() ? it->second : nullptr;
}

std::vector<std::string> ActionRegistry::listActions() const
{
	std::lock_guard<std::mutex> lock(m_mutex);
	std::vector<std::string> names;
	names.reserve(m_actions.size());
	for (const auto& [k, _] : m_actions)
	{
		names.push_back(k);
	}
	std::sort(names.begin(), names.end());
	return names;
}

void ActionRegistry::registerRecognizer(const std::string& name, RecognizerHandler handler)
{
	std::lock_guard<std::mutex> lock(m_mutex);
	if (handler)
	{
		m_recognizers[name] = std::move(handler);
	}
}

void ActionRegistry::unregisterRecognizer(const std::string& name)
{
	std::lock_guard<std::mutex> lock(m_mutex);
	m_recognizers.erase(name);
}

RecognizerHandler ActionRegistry::findRecognizer(const std::string& name) const
{
	std::lock_guard<std::mutex> lock(m_mutex);
	auto it = m_recognizers.find(name);
	return it != m_recognizers.end() ? it->second : nullptr;
}

std::vector<std::string> ActionRegistry::listRecognizers() const
{
	std::lock_guard<std::mutex> lock(m_mutex);
	std::vector<std::string> names;
	names.reserve(m_recognizers.size());
	for (const auto& [k, _] : m_recognizers)
	{
		names.push_back(k);
	}
	std::sort(names.begin(), names.end());
	return names;
}

} // namespace ase
