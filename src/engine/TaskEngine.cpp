#include "ase/TaskEngine.hpp"

#include <algorithm>
#include <chrono>
#include <fstream>
#include <stdexcept>
#include <unordered_set>
#include <vector>

#include "ase/TaskControl.hpp"

namespace ase
{

namespace
{
std::vector<std::string> parseNextList(const nlohmann::json& node)
{
	std::vector<std::string> list;
	const auto append = [&](const nlohmann::json& value) {
		if (!value.is_string() || value.get_ref<const std::string&>().empty())
			throw std::invalid_argument("Transition requires a non-empty step ID");
		list.push_back(value.get<std::string>());
	};
	if (node.is_array())
	{
		for (const auto& item : node) append(item);
	}
	else
	{
		append(node);
	}
	return list;
}

int elapsedSinceMs(const std::chrono::steady_clock::time_point& start)
{
	return static_cast<int>(std::chrono::duration_cast<std::chrono::milliseconds>(
		std::chrono::steady_clock::now() - start).count());
}
} // namespace

TaskEngine::TaskEngine(
	std::shared_ptr<IController> controller,
	InstanceConfig config,
	std::string instanceKey,
	std::shared_ptr<IOcrEngine> ocrEngine,
	ActionRegistry* localRegistry)
	: m_controller(std::move(controller))
	, m_ocr(std::move(ocrEngine))
	, m_config(std::move(config))
	, m_instanceKey(instanceKey.empty() ? "default" : std::move(instanceKey))
	, m_localRegistry(localRegistry)
{
	m_context = std::make_unique<ExecutionContext>(
		*this,
		*m_controller,
		m_vision,
		m_ocr.get(),
		m_config,
		m_instanceKey);
}

void TaskEngine::addWatchdog(const nlohmann::json& watchdogSpec)
{
	if (watchdogSpec.is_object())
	{
		m_globalWatchdogs.push_back(watchdogSpec);
	}
}

void TaskEngine::clearWatchdogs()
{
	m_globalWatchdogs.clear();
}

void TaskEngine::setWatchdogIntervalSteps(int intervalSteps)
{
	m_watchdogIntervalSteps = std::max(0, intervalSteps);
}

ActionHandler TaskEngine::findAction(const std::string& name) const
{
	if (m_localRegistry)
	{
		if (auto h = m_localRegistry->findAction(name))
		{
			return h;
		}
	}
	return ActionRegistry::global().findAction(name);
}

RecognizerHandler TaskEngine::findRecognizer(const std::string& name) const
{
	if (m_localRegistry)
	{
		if (auto h = m_localRegistry->findRecognizer(name))
		{
			return h;
		}
	}
	return ActionRegistry::global().findRecognizer(name);
}

namespace
{
nlohmann::json expandVars(const nlohmann::json& node, const nlohmann::json& vars,
	std::unordered_set<std::string>& active)
{
	if (node.is_string())
	{
		const auto s = node.get<std::string>();
		constexpr const char* kPrefix = "$vars.";
		if (s.rfind(kPrefix, 0) == 0)
		{
			const std::string varName = s.substr(6);
			if (!vars.contains(varName)) throw std::invalid_argument("Undefined variable: " + varName);
			if (!active.insert(varName).second) throw std::invalid_argument("Variable cycle: " + varName);
			auto value = expandVars(vars.at(varName), vars, active);
			active.erase(varName);
			return value;
		}
		return node;
	}

	if (node.is_array())
	{
		nlohmann::json out = nlohmann::json::array();
		for (const auto& elem : node)
		{
			out.push_back(expandVars(elem, vars, active));
		}
		return out;
	}

	if (node.is_object())
	{
		nlohmann::json out = nlohmann::json::object();
		for (auto it = node.begin(); it != node.end(); ++it)
		{
			out[it.key()] = expandVars(it.value(), vars, active);
		}
		return out;
	}

	return node;
}
} // namespace

nlohmann::json TaskEngine::resolveVars(const nlohmann::json& node, const nlohmann::json& vars)
{
	std::unordered_set<std::string> active;
	return expandVars(node, vars, active);
}

TaskEngine::WatchdogOutcome TaskEngine::runWatchdogs(
	const std::string& taskName,
	const std::string& currentStepId,
	std::vector<ActiveWatchdog>& watchdogs,
	std::vector<std::string>& redirect)
{
	if (watchdogs.empty() || TaskControl::shouldStop(m_instanceKey))
	{
		return WatchdogOutcome::NoneMatched;
	}

	const auto now = std::chrono::steady_clock::now();
	const auto eligible = [now](const ActiveWatchdog& wd) {
		if (!wd.spec.contains("recognizer") || !wd.spec["recognizer"].is_object()) return false;
		if (wd.maxTriggers && wd.triggers >= wd.maxTriggers) return false;
		return !wd.triggers || now - wd.lastTriggered >= std::chrono::milliseconds(wd.cooldownMs);
	};
	if (std::none_of(watchdogs.begin(), watchdogs.end(), eligible))
		return WatchdogOutcome::NoneMatched;

	const auto epoch = TaskControl::pauseEpoch(m_instanceKey);
	cv::Mat frame = m_context->capture();
	if (frame.empty())
	{
		return WatchdogOutcome::NoneMatched;
	}

	for (auto& wd : watchdogs)
	{
		if (TaskControl::shouldStop(m_instanceKey))
		{
			return WatchdogOutcome::NoneMatched;
		}
		if (!eligible(wd)) continue;

		std::optional<MatchResult> match;
		try
		{
			match = m_context->resolveRecognizer(wd.spec["recognizer"], frame);
		}
		catch (const std::exception& ex)
		{
			m_context->logError("Watchdog " + wd.name + ": " + ex.what());
			continue;
		}
		if (!match.has_value())
		{
			continue;
		}

		if (!m_context->waitIfPaused() || epoch != TaskControl::pauseEpoch(m_instanceKey)) return WatchdogOutcome::NoneMatched;
		wd.lastTriggered = std::chrono::steady_clock::now();
		++wd.triggers;

		const std::string actionName = wd.spec.value("action", std::string("click"));
		const std::string wdLabel = wd.name.empty() ? "watchdog" : wd.name;
		m_context->logInfo("Watchdog '" + wdLabel + "' triggered on step '" + currentStepId + "' -> " + actionName);

		StepEvent ev;
		ev.type = "watchdog_triggered";
		ev.instanceKey = m_instanceKey;
		ev.taskName = taskName;
		ev.stepId = wdLabel;
		ev.action = actionName;
		ev.ok = false;
		ev.score = match->score;
		ev.bounds = match->bounds;
		ev.message = "Triggered during step '" + currentStepId + "'";

		auto handler = findAction(actionName);
		if (handler)
		{
			nlohmann::json execSpec = wd.spec;
			execSpec["timeoutMs"] = 0;
			if (actionName == "click" || actionName == "doubleClick" || actionName == "longClick")
			{
				execSpec["recognizer"] = {
					{ "type", "direct" },
					{ "unit", "px" },
					{ "x", match->center.x },
					{ "y", match->center.y }
				};
			}
			else if (actionName == "keyPress" || actionName == "inputText" ||
				actionName == "swipe" || actionName == "drag" || actionName == "noop")
			{
				execSpec.erase("recognizer");
			}

			try
			{
				ev.ok = handler(*m_context, execSpec).ok;
			}
			catch (const std::exception& ex)
			{
				m_context->logError("Watchdog '" + wdLabel + "' action '" + actionName + "' threw exception: " + ex.what());
			}
		}
		else
		{
			m_context->logError("Unknown watchdog action '" + actionName + "' in watchdog '" + wdLabel + "'");
		}

		if (!ev.ok) ev.message = "Watchdog action failed";
		m_context->emitEvent(ev);
		if (m_context->state().value("_stopWorkflow", false)) return WatchdogOutcome::Stop;
		if (!ev.ok) return WatchdogOutcome::NoneMatched;
		if (wd.spec.contains("next"))
		{
			redirect = parseNextList(wd.spec["next"]);
			return WatchdogOutcome::Redirect;
		}
		return WatchdogOutcome::Recovered;
	}

	return WatchdogOutcome::NoneMatched;
}

nlohmann::json TaskEngine::testStep(const nlohmann::json& stepJson, const nlohmann::json& vars)
{
	nlohmann::json out = {
		{ "matched", false },
		{ "score", 0.0 },
		{ "x", 0 },
		{ "y", 0 },
		{ "bounds", { { "x", 0 }, { "y", 0 }, { "w", 0 }, { "h", 0 } } },
		{ "label", "" },
		{ "ocr", nlohmann::json::array() }
	};

	if (!m_controller || !stepJson.is_object())
	{
		return out;
	}

	const nlohmann::json resolved = resolveVars(stepJson, vars);
	nlohmann::json recSpec;
	if (resolved.contains("recognizer") && resolved["recognizer"].is_object())
	{
		recSpec = resolved["recognizer"];
	}
	else if (resolved.contains("type") && resolved["type"].is_string())
	{
		recSpec = resolved;
	}
	else
	{
		return out;
	}

	const std::string recType = recSpec.value("type", std::string("template"));
	cv::Mat frame;
	if (recType != "direct")
	{
		frame = m_context->capture();
		if (frame.empty())
		{
			return out;
		}
	}

	m_context->state().erase("_lastOcrResults");
	auto match = m_context->resolveRecognizer(recSpec, frame);
	if (match.has_value())
	{
		out["matched"] = true;
		out["score"] = match->score;
		out["x"] = match->center.x;
		out["y"] = match->center.y;
		out["bounds"] = {
			{ "x", match->bounds.x },
			{ "y", match->bounds.y },
			{ "w", match->bounds.width },
			{ "h", match->bounds.height }
		};
		out["label"] = match->label;
	}

	if (m_context->state().contains("_lastOcrResults") && m_context->state()["_lastOcrResults"].is_array())
	{
		out["ocr"] = m_context->state()["_lastOcrResults"];
	}

	return out;
}

bool TaskEngine::runTaskFile(const std::filesystem::path& filePath, const std::string& entryOverride, int depth)
{
	std::ifstream file(filePath, std::ios::binary);
	if (!file.is_open())
	{
		m_context->logError("Failed to open task file: " + filePath.string());
		return false;
	}

	nlohmann::json root;
	try
	{
		root = nlohmann::json::parse(file);
	}
	catch (const std::exception& ex)
	{
		m_context->logError("Failed to parse task JSON '" + filePath.string() + "': " + ex.what());
		return false;
	}

	return runTaskJson(root, entryOverride, depth);
}

bool TaskEngine::runTaskJson(const nlohmann::json& taskRoot, const std::string& entryOverride, int depth)
try
{
	if (depth > kMaxNestingDepth)
	{
		m_context->logError("Task nesting depth exceeded limit (" + std::to_string(kMaxNestingDepth) + ")");
		return false;
	}
	if (!m_controller)
	{
		m_context->logError("Controller is null");
		return false;
	}
	if (!taskRoot.is_object() || !taskRoot.contains("steps") || !taskRoot["steps"].is_object())
	{
		m_context->logError("Invalid task JSON: missing 'steps' object (expected schemaVersion 2)");
		return false;
	}

	const std::string taskName = taskRoot.value("name", std::string("unnamed_task"));
	const std::string description = taskRoot.value("description", std::string{});
	if (!description.empty())
	{
		m_context->logInfo("[" + taskName + "] " + description);
	}
	else
	{
		m_context->logInfo("Starting task: " + taskName);
	}

	struct RestoreContext
	{
		ExecutionContext& ctx;
		nlohmann::json defaults;
		int depth;
		nlohmann::json currentStep;
		~RestoreContext()
		{
			ctx.defaults() = std::move(defaults);
			ctx.state()["_depth"] = depth;
			if (currentStep.is_null()) ctx.state().erase("_currentStepId");
			else ctx.state()["_currentStepId"] = std::move(currentStep);
		}
	} restore{ *m_context, m_context->defaults(), m_context->state().value("_depth", 0),
		m_context->state().value("_currentStepId", nlohmann::json(nullptr)) };
	m_context->state()["_depth"] = depth;
	m_context->state().erase("_stopWorkflow");
	m_context->state().erase("_stopSuccess");
	m_context->state().erase("_stopMessage");

	const nlohmann::json vars = taskRoot.contains("vars") && taskRoot["vars"].is_object()
		? taskRoot["vars"]
		: nlohmann::json::object();
	if (taskRoot.contains("defaults") && taskRoot["defaults"].is_object())
	{
		m_context->defaults() = resolveVars(taskRoot["defaults"], vars);
	}
	const nlohmann::json steps = resolveVars(taskRoot["steps"], vars);
	// Reject malformed control flow before dispatching any action.
	for (const auto& step : steps)
	{
		if (!step.is_object()) throw std::invalid_argument("Invalid step object");
		for (const auto* field : {"next", "onFailure", "onTimeout", "onTrue", "onFalse", "body"})
		{
			if (step.contains(field)) parseNextList(step.at(field));
		}
	}

	std::vector<std::string> candidateSteps;
	if (!entryOverride.empty())
	{
		candidateSteps.push_back(entryOverride);
	}
	else if (taskRoot.contains("entry"))
	{
		candidateSteps = parseNextList(taskRoot["entry"]);
	}

	if (candidateSteps.empty())
	{
		m_context->logError("Task '" + taskName + "' has no entry step");
		return false;
	}

	// Build active watchdogs from programmatic registrations + task JSON
	std::vector<ActiveWatchdog> activeWatchdogs;
	const auto appendWatchdog = [&](const nlohmann::json& rawSpec) {
		if (!rawSpec.is_object()) return;
		nlohmann::json resolved = resolveVars(rawSpec, vars);
		if (!resolved.value("enabled", true)) return;
		ActiveWatchdog wd;
		wd.name = resolved.value("name", std::string("watchdog_") + std::to_string(activeWatchdogs.size()));
		wd.cooldownMs = std::max(0, resolved.value("cooldownMs", 2000));
		wd.maxTriggers = std::max(0, resolved.value("maxTriggers", 0));
		wd.priority = resolved.value("priority", 0);
		if (resolved.contains("next")) parseNextList(resolved["next"]);
		wd.spec = std::move(resolved);
		activeWatchdogs.push_back(std::move(wd));
	};

	for (const auto& wd : m_globalWatchdogs)
	{
		appendWatchdog(wd);
	}
	if (taskRoot.contains("watchdogs") && taskRoot["watchdogs"].is_array())
	{
		for (const auto& wd : taskRoot["watchdogs"])
		{
			appendWatchdog(wd);
		}
	}

	// Higher priority watchdogs are scanned first
	std::stable_sort(activeWatchdogs.begin(), activeWatchdogs.end(),
		[](const ActiveWatchdog& a, const ActiveWatchdog& b) {
			return a.priority > b.priority;
		});

	const int watchdogIntervalSteps = taskRoot.value("watchdogIntervalSteps",
		m_context->defaults().value("watchdogIntervalSteps", m_watchdogIntervalSteps));
	const int maxIterations = taskRoot.value("maxIterations", kDefaultMaxIterations);

	const auto taskStart = std::chrono::steady_clock::now();
	{
		StepEvent ev;
		ev.type = "task_started";
		ev.instanceKey = m_instanceKey;
		ev.taskName = taskName;
		ev.ok = true;
		ev.message = description;
		m_context->emitEvent(ev);
	}

	std::size_t candidateIdx = 0;
	int iterations = 0;
	bool completed = false;
	bool workflowStopped = false;
	std::string finishMessage = "stopped";

	while (true)
	{
		if (!m_context->waitIfPaused())
		{
			m_context->logInfo("Task '" + taskName + "' stopped by request");
			finishMessage = "stopped";
			break;
		}

		if (candidateSteps.empty())
		{
			m_context->logInfo("Task '" + taskName + "' completed");
			completed = true;
			finishMessage = "completed";
			break;
		}

		if (candidateIdx >= candidateSteps.size())
		{
			finishMessage = "All candidate steps failed";
			m_context->logError(finishMessage);
			break;
		}
		if (iterations >= maxIterations)
		{
			finishMessage = "maxIterations exceeded";
			m_context->logError("Task '" + taskName + "' exceeded maxIterations (" + std::to_string(maxIterations) + ")");
			break;
		}
		++iterations;

		const std::string stepId = candidateSteps[candidateIdx];

		if (!steps.contains(stepId) || !steps[stepId].is_object())
		{
			m_context->logError("Step not found: " + stepId);
			++candidateIdx;
			continue;
		}

		const nlohmann::json& step = steps[stepId];
		if (!step.value("enabled", true))
		{
			m_context->logDebug("Skipping disabled step: " + stepId);
			if (step.contains("next"))
			{
				candidateSteps = parseNextList(step["next"]);
			}
			else
			{
				candidateSteps.clear();
			}
			candidateIdx = 0;
			continue;
		}

		const std::string stepDesc = step.value("description", std::string{});
		const std::string actionName = step.value("action", std::string("noop"));
		if (!stepDesc.empty())
		{
			m_context->logInfo("[" + stepId + "] " + stepDesc);
		}
		else
		{
			m_context->logDebug("Executing step: " + stepId + " (" + actionName + ")");
		}

		auto handler = findAction(actionName);
		if (!handler)
		{
			m_context->logError("Unknown action '" + actionName + "' in step '" + stepId + "'");
			handler = [](ExecutionContext&, const nlohmann::json&) { return ActionResult::failed(); };
		}

		m_context->state()["_currentStepId"] = stepId;

		const auto& defaults = m_context->defaults();
		const int maxRetries = std::clamp(step.value("retries", defaults.value("retries", 0)), 0, 1000);
		const int maxDelay = std::max(0, step.value("maxRetryDelayMs", defaults.value("maxRetryDelayMs", 60000)));
		int retryDelayMs = std::clamp(step.value("retryDelayMs", defaults.value("retryDelayMs", 0)), 0, maxDelay);
		const double backoff = std::max(1.0, step.value("retryBackoff", defaults.value("retryBackoff", 1.0)));

		ActionResult result = ActionResult::failed();
		bool watchdogRecovered = false;
		WatchdogOutcome outcome = WatchdogOutcome::NoneMatched;
		std::vector<std::string> redirect;
		const auto checkWatchdogs = [&] {
			outcome = runWatchdogs(taskName, stepId, activeWatchdogs, redirect);
			return outcome == WatchdogOutcome::Redirect || outcome == WatchdogOutcome::Stop;
		};
		bool stopRequested = false;
		int finalAttempt = 0;
		int lastElapsedMs = 0;

		for (int attempt = 1; attempt <= 1 + maxRetries + int(watchdogRecovered); ++attempt)
		{
			if (!m_context->waitIfPaused())
			{
				stopRequested = true;
				break;
			}

			if (TaskControl::checkpoint(m_instanceKey, stepId, depth))
			{
				StepEvent paused;
				paused.type = "step_paused";
				paused.instanceKey = m_instanceKey;
				paused.taskName = taskName;
				paused.stepId = stepId;
				paused.action = actionName;
				paused.attempt = attempt;
				paused.variables = nlohmann::json::object();
				for (const auto& [key, value] : m_context->state().items())
				{
					if (!key.empty() && key.front() != '_') paused.variables[key] = value;
				}
				m_context->emitEvent(paused);
				if (!m_context->waitIfPaused())
				{
					stopRequested = true;
					break;
				}
			}
			// Periodic checks must never consume the entire iteration or starve the step.
			if (attempt == 1 && watchdogIntervalSteps > 0 && iterations > 1 &&
				(iterations - 1) % watchdogIntervalSteps == 0)
			{
				if (checkWatchdogs() || !m_context->waitIfPaused()) break;
			}
			if (!m_context->waitIfPaused()) break;
			finalAttempt = attempt;
			m_context->clearLastMatch();

			{
				StepEvent startEv;
				startEv.type = "step_started";
				startEv.instanceKey = m_instanceKey;
				startEv.taskName = taskName;
				startEv.stepId = stepId;
				startEv.action = actionName;
				startEv.ok = true;
				startEv.attempt = attempt;
				m_context->emitEvent(startEv);
			}

			const auto stepStart = std::chrono::steady_clock::now();
			result = ActionResult::failed();
			try
			{
				result = handler(*m_context, step);
			}
			catch (const std::exception& ex)
			{
				m_context->logError("Action '" + actionName + "' threw exception: " + ex.what());
				result = ActionResult::failed();
			}
			lastElapsedMs = elapsedSinceMs(stepStart);

			if (m_context->state().value("_stopWorkflow", false))
			{
				const bool stopOk = m_context->state().value("_stopSuccess", true);
				const std::string stopMsg = m_context->state().value("_stopMessage", std::string{});
				m_context->state().erase("_stopWorkflow");
				m_context->state().erase("_stopSuccess");
				m_context->state().erase("_stopMessage");

				StepEvent ev;
				ev.type = stopOk ? "step_matched" : "step_failed";
				ev.instanceKey = m_instanceKey;
				ev.taskName = taskName;
				ev.stepId = stepId;
				ev.action = actionName;
				ev.ok = stopOk;
				ev.elapsedMs = lastElapsedMs;
				ev.attempt = attempt;
				ev.message = stopMsg;
				m_context->emitEvent(ev);

				completed = stopOk;
				finishMessage = stopMsg.empty()
					? (stopOk ? "stopped (success)" : "stopped (failure)")
					: stopMsg;
				workflowStopped = true;
				break;
			}

			if (TaskControl::shouldStop(m_instanceKey))
			{
				stopRequested = true;
				break;
			}

			if (result.ok)
			{
				StepEvent okEv;
				okEv.type = "step_matched";
				okEv.instanceKey = m_instanceKey;
				okEv.taskName = taskName;
				okEv.stepId = stepId;
				okEv.action = actionName;
				okEv.ok = true;
				okEv.elapsedMs = lastElapsedMs;
				okEv.attempt = attempt;
				if (const auto& lm = m_context->lastMatch(); lm.has_value())
				{
					okEv.score = lm->score;
					okEv.bounds = lm->bounds;
				}
				m_context->emitEvent(okEv);
				break;
			}

			// Step failed: scan watchdogs immediately before retrying or failing over
			if (!watchdogRecovered && checkWatchdogs()) break;
			if (!watchdogRecovered && outcome == WatchdogOutcome::Recovered)
			{
				// Allow one recovery attempt per step visit, independent of normal retries.
				watchdogRecovered = true;
				continue;
			}

			if (attempt <= maxRetries + int(watchdogRecovered))
			{
				StepEvent retry;
				retry.type = "step_retry";
				retry.instanceKey = m_instanceKey;
				retry.taskName = taskName;
				retry.stepId = stepId;
				retry.action = actionName;
				retry.attempt = attempt + 1;
				retry.elapsedMs = lastElapsedMs;
				retry.message = std::to_string(retryDelayMs) + " ms";
				m_context->emitEvent(retry);
				if (retryDelayMs > 0 && !m_context->sleepMs(retryDelayMs))
				{
					stopRequested = true;
					break;
				}
				retryDelayMs = static_cast<int>(std::min<double>(maxDelay, retryDelayMs * backoff));
			}
		}

		if (outcome == WatchdogOutcome::Stop)
		{
			auto& state = m_context->state();
			completed = state.value("_stopSuccess", true);
			finishMessage = state.value("_stopMessage", std::string("Watchdog stopped workflow"));
			state.erase("_stopWorkflow");
			state.erase("_stopSuccess");
			state.erase("_stopMessage");
			break;
		}
		if (outcome == WatchdogOutcome::Redirect)
		{
			candidateSteps = std::move(redirect);
			candidateIdx = 0;
			continue;
		}

		if (workflowStopped)
		{
			break;
		}

		if (stopRequested || TaskControl::shouldStop(m_instanceKey))
		{
			m_context->logInfo("Task '" + taskName + "' stopped by request");
			finishMessage = "stopped";
			break;
		}

		if (result.ok)
		{
			if (result.nextOverride.has_value())
			{
				candidateSteps = std::move(*result.nextOverride);
			}
			else if (step.contains("next"))
			{
				candidateSteps = parseNextList(step["next"]);
			}
			else
			{
				candidateSteps.clear();
			}
			candidateIdx = 0;
		}
		else
		{
			{
				StepEvent failEv;
				failEv.type = "step_failed";
				failEv.instanceKey = m_instanceKey;
				failEv.taskName = taskName;
				failEv.stepId = stepId;
				failEv.action = actionName;
				failEv.ok = false;
				failEv.elapsedMs = lastElapsedMs;
				failEv.attempt = finalAttempt;
				failEv.message = result.timedOut ? "Recognition timed out" : "Step failed";
				m_context->emitEvent(failEv);
			}

			if (m_config.saveFailureSnapshots)
			{
				const nlohmann::json recSpec = (step.contains("recognizer") && step["recognizer"].is_object())
					? step["recognizer"]
					: nlohmann::json::object();
				cv::Mat diagFrame = m_context->lastCapture();
				if (diagFrame.empty())
				{
					diagFrame = m_context->capture();
				}
				m_context->saveFailureDiagnostic(diagFrame, stepId, recSpec);
			}

			if (result.timedOut && step.contains("onTimeout"))
			{
				candidateSteps = parseNextList(step["onTimeout"]);
				if (candidateSteps.empty()) { finishMessage = "Recognition timed out"; break; }
				candidateIdx = 0;
			}
			else if (step.contains("onFailure"))
			{
				candidateSteps = parseNextList(step["onFailure"]);
				if (candidateSteps.empty()) { finishMessage = "Step failed"; break; }
				candidateIdx = 0;
			}
			else
			{
				++candidateIdx;
			}
		}
	}

	{
		StepEvent finEv;
		finEv.type = "task_finished";
		finEv.instanceKey = m_instanceKey;
		finEv.taskName = taskName;
		finEv.ok = completed;
		finEv.elapsedMs = elapsedSinceMs(taskStart);
		finEv.message = finishMessage;
		m_context->emitEvent(finEv);
	}

	return completed;
}
catch (const std::exception& ex)
{
	m_context->logError(std::string("Task error: ") + ex.what());
	return false;
}

} // namespace ase
