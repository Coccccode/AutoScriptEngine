#pragma once

#include <map>
#include <string>
#include <utility>

#include "ase/ExecutionContext.hpp"

namespace ase
{
// Count successful dispatches and failed attempts alike. A persistent popup must
// not cause unbounded input, even when the task revisits the same origin.
class RecoveryPolicy
{
public:
	static void validate(const nlohmann::json& step, const nlohmann::json& pages);
	bool begin(ExecutionContext& ctx, const std::string& task, const std::string& from,
		const std::string& id, const nlohmann::json& policy);
	bool finish(ExecutionContext& ctx, const nlohmann::json& step);

private:
	std::map<std::pair<std::string, std::string>, int> m_attempts;
};
} // namespace ase
