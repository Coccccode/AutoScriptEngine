#include "ScreenDecision.hpp"

#include <algorithm>
#include <stdexcept>
#include <unordered_set>

#include "ase/TaskControl.hpp"

namespace ase
{
ScreenRound::ScreenRound(ExecutionContext& ctx, std::chrono::steady_clock::time_point deadline)
	: m_ctx(ctx), m_deadline(deadline), m_epoch(TaskControl::pauseEpoch(ctx.instanceKey())), m_frame(ctx.capture())
{
	if (m_frame.empty()) throw std::runtime_error("Empty frame during screen decision");
}

bool ScreenRound::current() const
{
	return std::chrono::steady_clock::now() < m_deadline && !m_ctx.shouldStop() && m_epoch == TaskControl::pauseEpoch(m_ctx.instanceKey());
}

std::optional<MatchResult> ScreenRound::match(const nlohmann::json& spec)
{
	if (!current()) return std::nullopt;
	const auto key = spec.dump();
	if (auto it = m_results.find(key); it != m_results.end()) return it->second;
	auto result = m_ctx.resolveRecognizer(spec, m_frame);
	m_results.emplace(key, result);
	return result;
}

std::optional<ScreenChoice> waitForScreen(ExecutionContext& ctx, int timeoutMs, int intervalMs,
	const ScreenProbe& probe, const std::function<bool(ScreenRound&)>& onMiss)
{
	using namespace std::chrono;
	const auto deadline = steady_clock::now() + milliseconds(timeoutMs);
	bool first = true;
	while (ctx.waitIfPaused())
	{
		if (!first && steady_clock::now() >= deadline) break;
		first = false;
		ctx.clearLastMatch();
		ScreenRound round(ctx, timeoutMs > 0 ? deadline : steady_clock::time_point::max());
		auto result = round.current() ? probe(round) : std::nullopt;
		if (!ctx.waitIfPaused()) break;
		if (!round.current()) continue;
		// A synchronous capture/OCR call may overrun the budget. Never act on a late result.
		if (timeoutMs > 0 && steady_clock::now() >= deadline) break;
		if (result) return result;
		if (onMiss && !onMiss(round)) break;
		const auto remaining = ceil<milliseconds>(deadline - steady_clock::now()).count();
		if (remaining <= 0 || !ctx.sleepMs(std::min<int>(std::max(10, intervalMs), static_cast<int>(remaining))))
			break;
	}
	ctx.clearLastMatch();
	return std::nullopt;
}

TransitionGroup::TransitionGroup(const nlohmann::json& steps, const std::vector<std::string>& targets,
	const std::vector<std::string>& exceptions)
{
	if (exceptions.empty() && std::none_of(targets.begin(), targets.end(), [&](const auto& id) {
		return steps.contains(id) && steps.at(id).contains("when");
	})) return;

	std::unordered_set<std::string> seen;
	const auto append = [&](const auto& list) {
		for (const auto& id : list)
		{
			if (!seen.insert(id).second) throw std::invalid_argument("Duplicate guarded target: " + id);
			if (!steps.contains(id) || !steps.at(id).contains("when"))
				throw std::invalid_argument("All guarded targets require 'when': " + id);
			if (steps.at(id).value("enabled", true)) ids.push_back(id);
		}
	};
	append(exceptions);
	exceptionCount = ids.size();
	append(targets);
	if (ids.empty()) throw std::invalid_argument("All guarded targets are disabled");
}

std::optional<ScreenChoice> TransitionGroup::select(ScreenRound& round, const nlohmann::json& steps) const
{
	for (std::size_t i = 0; i < ids.size() && round.current(); ++i)
	{
		if (auto match = round.match(steps.at(ids[i]).at("when")))
			return ScreenChoice{ids[i], *match, round.epoch(), i < exceptionCount};
	}
	return std::nullopt;
}
} // namespace ase
