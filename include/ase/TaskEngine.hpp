#pragma once

#include <filesystem>
#include <memory>
#include <optional>
#include <string>

#include <nlohmann/json.hpp>

#include "ase/ActionRegistry.hpp"
#include "ase/ExecutionContext.hpp"
#include "ase/IController.hpp"
#include "ase/IOcrEngine.hpp"
#include "ase/Types.hpp"
#include "ase/Vision.hpp"

namespace ase
{

class TaskEngine
{
public:
	TaskEngine(
		std::shared_ptr<IController> controller,
		InstanceConfig config = {},
		std::string instanceKey = "default",
		std::shared_ptr<IOcrEngine> ocrEngine = nullptr,
		ActionRegistry* localRegistry = nullptr);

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

	// Resolves "$vars.<key>" references in step definitions
	static nlohmann::json resolveVars(const nlohmann::json& node, const nlohmann::json& vars);

	ActionHandler findAction(const std::string& name) const;
	RecognizerHandler findRecognizer(const std::string& name) const;

	ExecutionContext& context() { return *m_context; }
	const ExecutionContext& context() const { return *m_context; }

	VisionEngine& vision() { return m_vision; }
	IController& controller() { return *m_controller; }

private:
	static constexpr int kMaxNestingDepth = 16;
	static constexpr int kDefaultMaxIterations = 2000;

	std::shared_ptr<IController> m_controller;
	std::shared_ptr<IOcrEngine> m_ocr;
	VisionEngine m_vision;
	InstanceConfig m_config;
	std::string m_instanceKey;
	ActionRegistry* m_localRegistry = nullptr;
	std::unique_ptr<ExecutionContext> m_context;
};

} // namespace ase
