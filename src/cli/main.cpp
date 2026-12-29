#include <csignal>
#include <filesystem>
#include <iostream>
#include <memory>
#include <string>

#include "ase/ActionRegistry.hpp"
#include "ase/NativeOcr.hpp"
#include <opencv2/imgproc.hpp>
#include "ase/CachedController.hpp"
#include "ase/ControllerFactory.hpp"
#include "ase/PaddleOcrClient.hpp"
#include "ase/TaskControl.hpp"
#include "ase/TaskEngine.hpp"
#include "ase/Types.hpp"

namespace
{
void handleSignal(int)
{
	ase::TaskControl::requestStopAll();
}

void printUsage(const char* argv0)
{
	std::cout
		<< "AutoScriptEngine CLI\n"
		<< "Usage:\n"
		<< "  " << argv0 << " --task <path/to/task.json> [--config <configs/config.json>] [--entry <step_id>]\n"
		<< "  " << argv0 << " --list-windows [target_child_class]\n"
		<< "  " << argv0 << " --trajectory-check\n"
		<< "  " << argv0 << " --ocr-check\n"
		<< "  " << argv0 << " --list-actions\n"
		<< "  " << argv0 << " --backends\n";
}
} // namespace

int main(int argc, char* argv[])
try
{
	std::signal(SIGINT, handleSignal);
#ifdef SIGTERM
	std::signal(SIGTERM, handleSignal);
#endif

	std::string taskPath;
	std::string configPath = ase::InstanceConfig::defaultPath();
	std::string entryOverride;

	for (int i = 1; i < argc; ++i)
	{
		const std::string arg = argv[i];
		if (arg == "-h" || arg == "--help")
		{
			printUsage(argv[0]);
			return 0;
		}
		if (arg == "--trajectory-check")
		{
			ase::Humanization profile;
			for (const auto* mode : {"onnx", "mousecrack"})
			{
				profile.trajectory = mode;
				const auto plan = ase::planSwipe({20, 40}, {300, 90}, {320, 120}, 30, &profile);
				std::cout << "Trajectory: " << plan.trajectory << ", points: " << plan.path.size() << "\n";
				if (plan.trajectory != mode || plan.path.size() != 31 || plan.path.front() != cv::Point(20, 40)
					|| plan.path.back() != cv::Point(300, 90) || plan.timeFractions.size() != 31
					|| plan.timeFractions.front() != 0 || plan.timeFractions.back() != 1) return 1;
				if (plan.trajectory == "mousecrack" && !(plan.predictedMs > 0)) return 1;
			}
			return 0;
		}
		if (arg == "--ocr-check")
		{
			cv::Mat image(140, 520, CV_8UC3, cv::Scalar::all(255));
			cv::putText(image, "HELLO 123", {20, 96}, cv::FONT_HERSHEY_SIMPLEX, 2.4,
				cv::Scalar::all(0), 5, cv::LINE_AA);
			std::string text;
			for (const auto& word : ase::nativeOcrEngine()->recognize(image, "")) text += word.text;
			std::cout << "Native OCR: " << text << "\n";
			return text.find("HELLO") != std::string::npos && text.find("123") != std::string::npos ? 0 : 1;
		}
		if (arg == "--backends")
		{
			for (const auto& b : ase::ControllerFactory::supportedBackends())
			{
				std::cout << b << "\n";
			}
			return 0;
		}
		if (arg == "--list-actions")
		{
			std::cout << "Actions:\n";
			for (const auto& a : ase::ActionRegistry::global().listActions())
			{
				std::cout << "  - " << a << "\n";
			}
			std::cout << "Recognizers:\n";
			for (const auto& r : ase::ActionRegistry::global().listRecognizers())
			{
				std::cout << "  - " << r << "\n";
			}
			return 0;
		}
		if (arg == "--list-windows")
		{
			std::string childFilter;
			if (i + 1 < argc && argv[i + 1][0] != '-')
			{
				childFilter = argv[++i];
			}
			for (const auto& w : ase::ControllerFactory::listWindows(childFilter))
			{
				std::cout << w.handle << "\t" << w.className << "\t" << w.title << "\n";
			}
			return 0;
		}
		if (arg == "--task" && i + 1 < argc)
		{
			taskPath = argv[++i];
		}
		else if (arg == "--config" && i + 1 < argc)
		{
			configPath = argv[++i];
		}
		else if (arg == "--entry" && i + 1 < argc)
		{
			entryOverride = argv[++i];
		}
		else if (taskPath.empty())
		{
			taskPath = arg;
		}
	}

	if (taskPath.empty())
	{
		printUsage(argv[0]);
		return 1;
	}

	std::filesystem::path resolvedTask(taskPath);
	if (!std::filesystem::exists(resolvedTask) && !resolvedTask.has_parent_path())
	{
		auto candidate = std::filesystem::path("tasks") / (taskPath + ".json");
		if (std::filesystem::exists(candidate))
		{
			resolvedTask = candidate;
		}
	}

	const ase::InstanceConfig cfg = ase::InstanceConfig::loadFromFile(configPath);
	std::shared_ptr<ase::CachedController> controller = ase::ControllerFactory::create(cfg, configPath);

	ase::OcrClientOptions ocrOpts;
	ocrOpts.backend = cfg.ocrBackend;
	ocrOpts.host = cfg.ocrHost;
	ocrOpts.socketTimeoutMs = cfg.ocrTimeoutMs;
	ocrOpts.port = cfg.ocrPort;
	ocrOpts.executablePath = cfg.ocrExecutable;
	ocrOpts.configName = cfg.ocrConfig;
	ocrOpts.autoStart = cfg.ocrAutoStart;
	auto ocr = ase::OcrServicePool::acquire(ocrOpts);

	ase::TaskControl::resetStop(configPath);
	ase::TaskEngine engine(controller, cfg, configPath, ocr);
	const bool ok = engine.runTaskFile(resolvedTask, entryOverride);
	ase::OcrServicePool::shutdownAll();
	return ok ? 0 : 1;
}
catch (const std::exception& ex)
{
	std::cerr << "Error: " << ex.what() << '\n';
	return 1;
}
