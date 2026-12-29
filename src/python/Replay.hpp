#pragma once

#include <nlohmann/json.hpp>

namespace ase
{
nlohmann::json replayTask(const nlohmann::json& task, const nlohmann::json& frames,
	const std::string& entry, int timeoutMs);
} // namespace ase
