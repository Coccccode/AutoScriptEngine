#include "Recovery.hpp"

#include <stdexcept>
#include "PageNavigator.hpp"

namespace ase
{
void RecoveryPolicy::validate(const nlohmann::json& step, const nlohmann::json& pages)
{
	const auto& policy = step.at("recovery");
	if (!policy.is_object() || !step.contains("when"))
		throw std::invalid_argument("Recovery requires a guarded exception step");
	const auto mode = policy.at("mode").get<std::string>();
	if (mode != "resume" && mode != "retry" && mode != "skip" && mode != "renavigate" && mode != "stop")
		throw std::invalid_argument("Unknown recovery mode: " + mode);
	if (mode == "renavigate" && !pages.contains(policy.at("page").get<std::string>()))
		throw std::invalid_argument("Unknown recovery page");
	for (const auto* key : {"maxAttempts", "delayMs"})
	{
		if (!policy.contains(key)) continue;
		const auto& value = policy.at(key);
		const bool attempts = std::string(key) == "maxAttempts";
		if (!value.is_number_integer() || value < (attempts ? 1 : 0) || value > (attempts ? 1000 : 600000))
			throw std::invalid_argument(std::string("Invalid recovery ") + key);
	}
}

bool RecoveryPolicy::begin(ExecutionContext& ctx, const std::string& task, const std::string& from,
	const std::string& id, const nlohmann::json& policy)
{
	auto& count = m_attempts[{from, id}];
	const bool allowed = count < policy.value("maxAttempts", 1);
	StepEvent event;
	event.type = allowed ? "recovery_started" : "recovery_exhausted";
	event.instanceKey = ctx.instanceKey();
	event.taskName = task;
	event.stepId = id;
	event.action = policy.at("mode").get<std::string>();
	event.message = from;
	event.attempt = allowed ? ++count : count;
	event.ok = allowed;
	ctx.emitEvent(event);
	return allowed;
}

bool RecoveryPolicy::finish(ExecutionContext& ctx, const nlohmann::json& step)
{
	const auto& policy = step.at("recovery");
	if (!ctx.sleepMs(policy.value("delayMs", 0))) return false;
	if (policy.at("mode") != "renavigate") return true;
	auto navigation = step;
	navigation["params"] = {{"page", policy.at("page")}};
	return navigateToPage(ctx, navigation).ok;
}
} // namespace ase
