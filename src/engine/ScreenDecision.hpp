#pragma once

#include <chrono>
#include <functional>
#include <optional>
#include <string>
#include <unordered_map>
#include <vector>

#include "ase/ExecutionContext.hpp"

namespace ase
{
// A round owns exactly one frame. All references expire before the next poll or input.
class ScreenRound
{
public:
	ScreenRound(ExecutionContext& ctx, std::chrono::steady_clock::time_point deadline);
	std::optional<MatchResult> match(const nlohmann::json& spec);
	bool current() const;
	std::uint64_t epoch() const { return m_epoch; }

private:
	ExecutionContext& m_ctx;
	std::chrono::steady_clock::time_point m_deadline;
	std::uint64_t m_epoch;
	cv::Mat m_frame;
	std::unordered_map<std::string, std::optional<MatchResult>> m_results;
};

struct ScreenChoice
{
	std::string id;
	MatchResult match;
	std::uint64_t epoch;
	bool exception = false;
};

using ScreenProbe = std::function<std::optional<ScreenChoice>(ScreenRound&)>;
std::optional<ScreenChoice> waitForScreen(ExecutionContext& ctx, int timeoutMs, int intervalMs,
	const ScreenProbe& probe, const std::function<bool(ScreenRound&)>& onMiss = {});

struct TransitionGroup
{
	std::vector<std::string> ids;
	std::size_t exceptionCount = 0;

	// Empty for legacy, sequential transitions.
	TransitionGroup(const nlohmann::json& steps, const std::vector<std::string>& targets,
		const std::vector<std::string>& exceptions = {});
	std::optional<ScreenChoice> select(ScreenRound& round, const nlohmann::json& steps) const;
};

} // namespace ase
