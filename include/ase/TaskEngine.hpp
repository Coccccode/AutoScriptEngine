#pragma once

#include <chrono>
#include <filesystem>
#include <memory>
#include <optional>
#include <string>
#include <vector>

#include <nlohmann/json.hpp>

#include "ase/ActionRegistry.hpp"
#include "ase/ExecutionContext.hpp"
#include "ase/IController.hpp"
#include "ase/IOcrEngine.hpp"
#include "ase/Types.hpp"
#include "ase/Vision.hpp"

namespace ase
{

class ScreenRound;

class TaskEngine
{
public:
	TaskEngine(
		std::shared_ptr<IController> controller,
		InstanceConfig config = {},
		std::string instanceKey = "default",
		std::shared_ptr<IOcrEngine> ocrEngine = nullptr,
		ActionRegistry* localRegistry = nullptr, bool localOnly = false);

	// Load and execute a v2 workflow JSON file
	bool runTaskFile(
		const std::filesystem::path& filePath,
		const std::string& entryOverride = "",
		int depth = 0);

	// Execute a workflow JSON object directly (ideal for dynamic tasks & unit tests)
	bool runTaskJson(
		const nlohmann::json& taskRoot,
		const std::string& entryOverride = "",
		int depth = 0);

	// Resolves "$vars" and runs a single step's recognizer once against a fresh capture
	nlohmann::json testStep(
		const nlohmann::json& stepJson,
		const nlohmann::json& vars = nlohmann::json::object());

	// Global programmatic watchdogs / interceptors
	void addWatchdog(const nlohmann::json& watchdogSpec);
	void clearWatchdogs();
	void setWatchdogIntervalSteps(int intervalSteps);

	// Resolves "$vars.<key>" references in step definitions
	static nlohmann::json resolveVars(const nlohmann::json& node, const nlohmann::json& vars);

	ActionHandler findAction(const std::string& name) const;
	RecognizerHandler findRecognizer(const std::string& name) const;

	ExecutionContext& context() { return *m_context; }
	const ExecutionContext& context() const { return *m_context; }

	VisionEngine& vision() { return m_vision; }
	IController& controller() { return *m_controller; }

private:
	struct ActiveWatchdog
	{
		std::string name;
		nlohmann::json spec;
		int cooldownMs = 2000;
		int pollMs = 0;
		std::chrono::steady_clock::time_point nextPoll{};
		int priority = 0;
		int triggers = 0;
		int maxTriggers = 0;
		std::chrono::steady_clock::time_point lastTriggered{};
	};

	enum class WatchdogOutcome { NoneMatched, Recovered, Redirect, Stop };
	WatchdogOutcome runWatchdogs(
		const std::string& taskName,
		const std::string& currentStepId,
		std::vector<ActiveWatchdog>& watchdogs,
		std::vector<std::string>& redirect, ScreenRound* round = nullptr);

	static constexpr int kMaxNestingDepth = 16;
	static constexpr int kDefaultMaxIterations = 2000;

	std::shared_ptr<IController> m_controller;
	std::shared_ptr<IOcrEngine> m_ocr;
	VisionEngine m_vision;
	InstanceConfig m_config;
	std::string m_instanceKey;
	ActionRegistry* m_localRegistry = nullptr;
	bool m_localOnly = false;
	std::unique_ptr<ExecutionContext> m_context;
	std::vector<nlohmann::json> m_globalWatchdogs;
	int m_watchdogIntervalSteps = 5;
};

} // namespace ase
