#include "ase/TaskEngine.hpp"

#include <fstream>
#include <vector>

#include "ase/TaskControl.hpp"

namespace ase
{

namespace
{
std::vector<std::string> parseNextList(const nlohmann::json& node)
{
	std::vector<std::string> list;
	if (node.is_string())
	{
		list.push_back(node.get<std::string>());
	}
	else if (node.is_array())
	{
		for (const auto& item : node)
		{
			if (item.is_string())
			{
				list.push_back(item.get<std::string>());
			}
		}
	}
	return list;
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

nlohmann::json TaskEngine::resolveVars(const nlohmann::json& node, const nlohmann::json& vars)
{
	if (!vars.is_object() || vars.empty())
	{
		return node;
	}

	if (node.is_string())
	{
		const auto s = node.get<std::string>();
		constexpr const char* kPrefix = "$vars.";
		if (s.rfind(kPrefix, 0) == 0)
		{
			const std::string varName = s.substr(6);
			if (vars.contains(varName))
			{
				return resolveVars(vars[varName], vars);
			}
		}
		return node;
	}

	if (node.is_array())
	{
		nlohmann::json out = nlohmann::json::array();
		for (const auto& elem : node)
		{
			out.push_back(resolveVars(elem, vars));
		}
		return out;
	}

	if (node.is_object())
	{
		nlohmann::json out = nlohmann::json::object();
		for (auto it = node.begin(); it != node.end(); ++it)
		{
			out[it.key()] = resolveVars(it.value(), vars);
		}
		return out;
	}

	return node;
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

	const nlohmann::json prevDefaults = m_context->defaults();
	if (taskRoot.contains("defaults") && taskRoot["defaults"].is_object())
	{
		m_context->defaults() = taskRoot["defaults"];
	}
	const int prevDepth = m_context->state().value("_depth", 0);
	m_context->state()["_depth"] = depth;

	const nlohmann::json vars = taskRoot.contains("vars") && taskRoot["vars"].is_object()
		? taskRoot["vars"]
		: nlohmann::json::object();
	const nlohmann::json steps = resolveVars(taskRoot["steps"], vars);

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
		m_context->defaults() = prevDefaults;
		m_context->state()["_depth"] = prevDepth;
		return false;
	}

	const int maxIterations = taskRoot.value("maxIterations", kDefaultMaxIterations);
	std::size_t candidateIdx = 0;
	int iterations = 0;
	bool completed = false;

	while (iterations++ < maxIterations)
	{
		if (TaskControl::shouldStop(m_instanceKey))
		{
			m_context->logInfo("Task '" + taskName + "' stopped by request");
			break;
		}

		if (candidateSteps.empty())
		{
			m_context->logInfo("Task '" + taskName + "' completed");
			completed = true;
			break;
		}

		if (candidateIdx >= candidateSteps.size())
		{
			candidateIdx = 0;
			if (!m_context->sleepMs(250))
			{
				break;
			}
		}

		const std::string stepId = candidateSteps[candidateIdx];
		if (!steps.contains(stepId) || !steps[stepId].is_object())
		{
			m_context->logError("Step not found: " + stepId);
			++candidateIdx;
			continue;
		}

		const nlohmann::json& step = steps[stepId];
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
			++candidateIdx;
			continue;
		}

		ActionResult result = ActionResult::failed();
		try
		{
			result = handler(*m_context, step);
		}
		catch (const std::exception& ex)
		{
			m_context->logError("Action '" + actionName + "' threw exception: " + ex.what());
			result = ActionResult::failed();
		}

		if (TaskControl::shouldStop(m_instanceKey))
		{
			m_context->logInfo("Task '" + taskName + "' stopped by request");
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
			if (step.contains("onFailure"))
			{
				candidateSteps = parseNextList(step["onFailure"]);
				candidateIdx = 0;
			}
			else
			{
				++candidateIdx;
			}
		}
	}

	if (iterations > maxIterations)
	{
		m_context->logError("Task '" + taskName + "' exceeded maxIterations (" + std::to_string(maxIterations) + ")");
	}

	m_context->defaults() = prevDefaults;
	m_context->state()["_depth"] = prevDepth;
	return completed;
}

} // namespace ase
