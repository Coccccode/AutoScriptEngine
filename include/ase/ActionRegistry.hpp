#pragma once

#include <functional>
#include <mutex>
#include <optional>
#include <string>
#include <unordered_map>
#include <vector>

#include <nlohmann/json.hpp>
#include <opencv2/core.hpp>

#include "ase/Types.hpp"

namespace ase
{

class ExecutionContext;

struct ActionResult
{
	bool ok = true;
	std::optional<std::vector<std::string>> nextOverride;
	bool timedOut = false;

	static ActionResult timeout() { return ActionResult{ false, std::nullopt, true }; }

	static ActionResult succeeded() { return ActionResult{ true, std::nullopt }; }
	static ActionResult failed() { return ActionResult{ false, std::nullopt }; }
	static ActionResult jumpTo(std::vector<std::string> nextSteps)
	{
		return ActionResult{ true, std::move(nextSteps) };
	}
};

using ActionHandler = std::function<ActionResult(ExecutionContext&, const nlohmann::json& step)>;
using RecognizerHandler = std::function<std::optional<MatchResult>(
	ExecutionContext&,
	const nlohmann::json& recognizerSpec,
	const cv::Mat& frame)>;

class ActionRegistry
{
public:
	static ActionRegistry& global();

	void registerAction(const std::string& name, ActionHandler handler);
	void unregisterAction(const std::string& name);
	ActionHandler findAction(const std::string& name) const;
	std::vector<std::string> listActions() const;

	void registerRecognizer(const std::string& name, RecognizerHandler handler);
	void unregisterRecognizer(const std::string& name);
	RecognizerHandler findRecognizer(const std::string& name) const;
	std::vector<std::string> listRecognizers() const;

private:
	mutable std::mutex m_mutex;
	std::unordered_map<std::string, ActionHandler> m_actions;
	std::unordered_map<std::string, RecognizerHandler> m_recognizers;
};

} // namespace ase
