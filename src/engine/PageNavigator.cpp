#include "PageNavigator.hpp"

#include <queue>
#include <stdexcept>
#include <unordered_map>

#include "ase/TaskEngine.hpp"
#include "ScreenDecision.hpp"

namespace ase
{
namespace
{
using Json = nlohmann::json;

// Reverse BFS computes the minimum number of clicks from every reachable page.
// For equal distances follow the author's link order.
std::unordered_map<std::string, int> distancesTo(const Json& pages, const std::string& destination)
{
	std::unordered_map<std::string, std::vector<std::string>> incoming;
	for (const auto& [id, page] : pages.items())
		if (page.contains("links"))
			for (const auto& link : page.at("links"))
				incoming[link.at("to").get<std::string>()].push_back(id);

	std::unordered_map<std::string, int> distance{{destination, 0}};
	std::queue<std::string> queue;
	queue.push(destination);
	while (!queue.empty())
	{
		const auto id = queue.front();
		queue.pop();
		for (const auto& prev : incoming[id])
			if (distance.emplace(prev, distance.at(id) + 1).second) queue.push(prev);
	}
	return distance;
}
} // namespace

void validatePages(ExecutionContext& ctx)
{
	const auto& pages = ctx.pages();
	if (!pages.is_object()) throw std::invalid_argument("Expected pages object");
	const auto validate = [&](const Json& spec, bool identity) {
		if (!spec.is_object()) throw std::invalid_argument("Expected page recognizer");
		const auto type = spec.value("type", std::string{});
		if (!ctx.engine().findRecognizer(type) || (identity && type == "direct") ||
			(!identity && spec.value("invert", false)))
			throw std::invalid_argument("Invalid page recognizer: " + type);
	};
	for (const auto& [id, page] : pages.items())
	{
		if (id.empty() || !page.is_object()) throw std::invalid_argument("Invalid page: " + id);
		validate(page.at("when"), true);
		if (!page.contains("links")) continue;
		if (!page.at("links").is_array()) throw std::invalid_argument("Expected links array on " + id);
		for (const auto& link : page.at("links"))
		{
			const auto to = link.at("to").get<std::string>();
			if (!pages.contains(to) || id == to) throw std::invalid_argument("Invalid page link: " + id + " -> " + to);
			validate(link.at("target"), false);
		}
	}
}

ActionResult navigateToPage(ExecutionContext& ctx, const Json& step)
{
	using namespace std::chrono;
	const auto& pages = ctx.pages();
	const auto& params = step.at("params");
	const auto destination = params.at("page").get<std::string>();
	if (!pages.contains(destination)) throw std::invalid_argument("Unknown page: " + destination);
	const auto distance = distancesTo(pages, destination);
	const int maxHops = params.value("maxHops", 12);
	const int interval = step.value("intervalMs", ctx.defaults().value("intervalMs", 250));
	const int timeout = step.value("timeoutMs", ctx.defaults().value("timeoutMs", 10000));
	const auto deadline = steady_clock::now() + milliseconds(timeout);
	std::string previous;
	std::string expected;
	for (int hops = 0; hops <= maxHops; ++hops)
	{
		const auto remaining = ceil<milliseconds>(deadline - steady_clock::now()).count();
		if (timeout > 0 && remaining <= 0) return ActionResult::timeout();
		std::string next;
		const auto decision = waitForScreen(ctx, timeout > 0 ? static_cast<int>(remaining) : 0, interval,
			[&](ScreenRound& round) -> std::optional<ScreenChoice> {
				// Never click again while the screen still shows the page we just left.
				if (!previous.empty() && round.match(pages.at(previous).at("when"))) return std::nullopt;
				if (!round.current()) return std::nullopt;
				const auto identify = [&](const std::string& id) -> std::optional<ScreenChoice> {
					if (auto match = round.match(pages.at(id).at("when")))
						return ScreenChoice{id, *match, round.epoch()};
					return std::nullopt;
				};
				auto current = identify(expected.empty() ? destination : expected);
				if (!current)
				{
					// Initial discovery or unexpected landing. Reject ambiguous fallback pages.
					for (const auto& [id, page] : pages.items())
					{
						if (!round.current()) return std::nullopt;
						if (auto candidate = identify(id))
						{
							if (current) throw std::runtime_error("Ambiguous pages: " + current->id + ", " + id);
							current = candidate;
						}
					}
				}
				if (!current || current->id == destination) return current;
				if (hops == maxHops) throw std::runtime_error("Navigation exceeded maxHops");
				if (!distance.count(current->id))
					throw std::runtime_error("No route from " + current->id + " to " + destination);
				for (const auto& link : pages.at(current->id).at("links"))
				{
					const auto to = link.at("to").get<std::string>();
					if (!distance.count(to) || distance.at(to) + 1 != distance.at(current->id)) continue;
					if (auto target = round.match(link.at("target")))
					{
						next = to;
						return ScreenChoice{current->id, *target, round.epoch()};
					}
				}
				return std::nullopt;
			});
		if (!decision) return ctx.shouldStop() ? ActionResult::failed() : ActionResult::timeout();
		ctx.bindMatch(decision->match, decision->epoch);
		if (decision->id == destination)
		{
			ctx.logInfo("Reached page " + destination);
			return ActionResult::succeeded();
		}
		if (timeout > 0 && steady_clock::now() >= deadline) return ActionResult::timeout();
		ctx.logInfo("Navigation " + decision->id + " -> " + next);
		ctx.clickTarget(decision->match, step);
		previous = decision->id;
		expected = next;
	}
	return ActionResult::failed();
}
} // namespace ase
