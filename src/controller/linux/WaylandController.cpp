#ifdef __linux__

#include "WaylandController.hpp"

#include <algorithm>
#include <atomic>
#include <cctype>
#include <cerrno>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <sstream>
#include <thread>
#include <vector>

#include <fcntl.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

#include <opencv2/imgcodecs.hpp>

#include "ase/Logger.hpp"
#include "ase/Random.hpp"

namespace ase
{

namespace
{
bool commandExists(const std::string& binary)
{
	if (binary.empty()) return false;
	if (binary.find('/') != std::string::npos)
	{
		return ::access(binary.c_str(), X_OK) == 0;
	}
	const char* pathEnv = std::getenv("PATH");
	if (!pathEnv) return false;

	std::string pathStr(pathEnv);
	std::size_t start = 0;
	while (start <= pathStr.size())
	{
		const std::size_t sep = pathStr.find(':', start);
		const std::string dir = (sep == std::string::npos)
			? pathStr.substr(start)
			: pathStr.substr(start, sep - start);
		if (!dir.empty())
		{
			const std::string full = dir + "/" + binary;
			if (::access(full.c_str(), X_OK) == 0)
			{
				return true;
			}
		}
		if (sep == std::string::npos) break;
		start = sep + 1;
	}
	return false;
}

bool runProcess(const std::vector<std::string>& args)
{
	if (args.empty()) return false;
	const pid_t pid = ::fork();
	if (pid < 0) return false;

	if (pid == 0)
	{
		const int devNull = ::open("/dev/null", O_RDWR);
		if (devNull >= 0)
		{
			::dup2(devNull, STDIN_FILENO);
			::dup2(devNull, STDOUT_FILENO);
			::dup2(devNull, STDERR_FILENO);
			if (devNull > STDERR_FILENO)
			{
				::close(devNull);
			}
		}

		std::vector<std::string> storage = args;
		std::vector<char*> argv;
		argv.reserve(storage.size() + 1);
		for (auto& s : storage)
		{
			argv.push_back(s.data());
		}
		argv.push_back(nullptr);

		::execvp(argv[0], argv.data());
		::_exit(127);
	}

	int status = 0;
	while (::waitpid(pid, &status, 0) < 0)
	{
		if (errno != EINTR) return false;
	}
	return WIFEXITED(status) && WEXITSTATUS(status) == 0;
}

std::string toLowerTrim(const std::string& s)
{
	std::size_t start = 0;
	while (start < s.size() && std::isspace(static_cast<unsigned char>(s[start])))
	{
		++start;
	}
	std::size_t end = s.size();
	while (end > start && std::isspace(static_cast<unsigned char>(s[end - 1])))
	{
		--end;
	}
	std::string out;
	out.reserve(end - start);
	for (std::size_t i = start; i < end; ++i)
	{
		out.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(s[i]))));
	}
	return out;
}

// Standard Linux input-event-codes.h keycodes for ydotool
int resolveEvdevKeycode(const std::string& rawKey)
{
	const std::string key = toLowerTrim(rawKey);
	if (key.empty()) return -1;

	const bool allDigits = std::all_of(key.begin(), key.end(), [](unsigned char c) {
		return std::isdigit(c) != 0;
	});
	if (allDigits && key.size() > 1)
	{
		const int code = std::atoi(key.c_str());
		return code > 0 ? code : -1;
	}

	if (key == "esc" || key == "escape") return 1;
	if (key == "backspace" || key == "back") return 14;
	if (key == "tab") return 15;
	if (key == "enter" || key == "return") return 28;
	if (key == "ctrl" || key == "control" || key == "lctrl") return 29;
	if (key == "shift" || key == "lshift") return 42;
	if (key == "alt" || key == "lalt") return 56;
	if (key == "space") return 57;
	if (key == "f1") return 59;
	if (key == "f2") return 60;
	if (key == "f3") return 61;
	if (key == "f4") return 62;
	if (key == "f5") return 63;
	if (key == "f6") return 64;
	if (key == "f7") return 65;
	if (key == "f8") return 66;
	if (key == "f9") return 67;
	if (key == "f10") return 68;
	if (key == "f11") return 87;
	if (key == "f12") return 88;
	if (key == "home") return 102;
	if (key == "up") return 103;
	if (key == "pageup" || key == "page_up" || key == "pgup") return 104;
	if (key == "left") return 105;
	if (key == "right") return 106;
	if (key == "end") return 107;
	if (key == "down") return 108;
	if (key == "pagedown" || key == "page_down" || key == "pgdn") return 109;
	if (key == "insert" || key == "ins") return 110;
	if (key == "delete" || key == "del") return 111;

	if (key.size() == 1)
	{
		switch (key[0])
		{
		case '1': return 2;
		case '2': return 3;
		case '3': return 4;
		case '4': return 5;
		case '5': return 6;
		case '6': return 7;
		case '7': return 8;
		case '8': return 9;
		case '9': return 10;
		case '0': return 11;
		case 'q': return 16;
		case 'w': return 17;
		case 'e': return 18;
		case 'r': return 19;
		case 't': return 20;
		case 'y': return 21;
		case 'u': return 22;
		case 'i': return 23;
		case 'o': return 24;
		case 'p': return 25;
		case 'a': return 30;
		case 's': return 31;
		case 'd': return 32;
		case 'f': return 33;
		case 'g': return 34;
		case 'h': return 35;
		case 'j': return 36;
		case 'k': return 37;
		case 'l': return 38;
		case 'z': return 44;
		case 'x': return 45;
		case 'c': return 46;
		case 'v': return 47;
		case 'b': return 48;
		case 'n': return 49;
		case 'm': return 50;
		default: break;
		}
	}

	return -1;
}
} // namespace

WaylandController::WaylandController(const InstanceConfig& config)
	: m_config(config)
	, m_hasGrim(commandExists("grim"))
	, m_hasGnomeScreenshot(commandExists("gnome-screenshot"))
	, m_hasYdotool(commandExists("ydotool"))
{
}

bool WaylandController::isConnected() const
{
	const char* waylandDisplay = std::getenv("WAYLAND_DISPLAY");
	return waylandDisplay != nullptr && waylandDisplay[0] != '\0';
}

bool WaylandController::ensureYdotoolAvailable() const
{
	if (m_hasYdotool) return true;
	if (!m_warnedNoYdotool.exchange(true))
	{
		Logger::warn(
			"wayland",
			"ydotool is not installed; Wayland mouse/keyboard input is disabled. "
			"Install ydotool and ensure ydotoold is running to enable input injection.");
	}
	return false;
}

void WaylandController::runYdotool(const std::vector<std::string>& args) const
{
	if (!ensureYdotoolAvailable()) throw std::runtime_error("ydotool unavailable");
	if (!m_config.windowTitle.empty() || m_config.windowHandle || !m_config.targetWindowClass.empty())
		throw std::runtime_error("Wayland global input cannot target a specific window");
	std::vector<std::string> cmd;
	cmd.reserve(args.size() + 1);
	cmd.push_back("ydotool");
	cmd.insert(cmd.end(), args.begin(), args.end());
	if (!runProcess(cmd)) throw std::runtime_error("ydotool command failed");
}

cv::Mat WaylandController::captureScreen()
{
	if (!isConnected()) return {};

	cv::Mat img;
	if (m_hasGrim)
	{
		FILE* pipe = popen("grim -t png - 2>/dev/null", "r");
		if (pipe)
		{
			std::vector<unsigned char> pngData;
			pngData.reserve(512 * 1024);
			unsigned char buf[16384];
			std::size_t n = 0;
			while ((n = std::fread(buf, 1, sizeof(buf), pipe)) > 0)
			{
				pngData.insert(pngData.end(), buf, buf + n);
			}
			pclose(pipe);

			if (pngData.size() >= 8)
			{
				img = cv::imdecode(pngData, cv::IMREAD_COLOR);
			}
		}
	}

	if (img.empty() && m_hasGnomeScreenshot)
	{
		static std::atomic<std::uint64_t> counter{ 0 };
		const std::string tmpPath = "/tmp/ase_wayland_" + std::to_string(::getpid()) + "_"
			+ std::to_string(++counter) + ".png";
		if (runProcess({ "gnome-screenshot", "-f", tmpPath }))
		{
			img = cv::imread(tmpPath, cv::IMREAD_COLOR);
		}
		std::error_code ec;
		std::filesystem::remove(tmpPath, ec);
	}

	if (img.empty() && !m_hasGrim && !m_hasGnomeScreenshot)
	{
		if (!m_warnedNoCapture.exchange(true))
		{
			Logger::warn(
				"wayland",
				"Neither 'grim' nor 'gnome-screenshot' was found in PATH; Wayland screen capture unavailable.");
		}
		return {};
	}

	if (!img.empty())
	{
		std::lock_guard<std::mutex> lock(m_sizeMutex);
		m_cachedSize = img.size();
	}
	return img;
}

void WaylandController::click(int x, int y)
{
	const int cx = x + (m_config.humanizeInput ? Random::gaussianOffset(1.5, 4) : 0);
	const int cy = y + (m_config.humanizeInput ? Random::gaussianOffset(1.5, 4) : 0);

	runYdotool({ "mousemove", "--absolute", "-x", std::to_string(cx), "-y", std::to_string(cy) });
	runYdotool({ "click", "0xC0" });
	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? Random::rangeInt(50, 140) : 40));
}

void WaylandController::doubleClick(int x, int y)
{
	click(x, y);
	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? Random::rangeInt(80, 180) : 100));
	click(x, y);
}

void WaylandController::longClick(int x, int y, int durationMs)
{
	const int cx = x + (m_config.humanizeInput ? Random::gaussianOffset(1.5, 4) : 0);
	const int cy = y + (m_config.humanizeInput ? Random::gaussianOffset(1.5, 4) : 0);
	const int dur = std::max(100, durationMs + (m_config.humanizeInput ? Random::rangeInt(-80, 80) : 0));

	runYdotool({ "mousemove", "--absolute", "-x", std::to_string(cx), "-y", std::to_string(cy) });
	runYdotool({ "click", "0x40" });
	std::this_thread::sleep_for(std::chrono::milliseconds(dur));
	runYdotool({ "click", "0x80" });
	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? Random::rangeInt(50, 140) : 40));
}

void WaylandController::swipe(int x1, int y1, int x2, int y2, int durationMs)
{

	constexpr int steps = 16;
	std::vector<cv::Point> path;
	if (m_config.humanizeInput)
	{
		path = Random::humanizedSwipePath(x1, y1, x2, y2, steps);
	}
	else
	{
		path.reserve(static_cast<std::size_t>(steps + 1));
		for (int i = 0; i <= steps; ++i)
		{
			const double t = static_cast<double>(i) / static_cast<double>(steps);
			path.emplace_back(
				static_cast<int>(x1 + (x2 - x1) * t),
				static_cast<int>(y1 + (y2 - y1) * t));
		}
	}

	const int stepDelay = std::max(8, durationMs / steps);
	runYdotool({ "mousemove", "--absolute", "-x", std::to_string(path.front().x), "-y", std::to_string(path.front().y) });
	runYdotool({ "click", "0x40" });
	try
	{
		for (std::size_t i = 1; i < path.size(); ++i)
		{
			std::this_thread::sleep_for(std::chrono::milliseconds(stepDelay));
			runYdotool({ "mousemove", "--absolute", "-x", std::to_string(path[i].x), "-y", std::to_string(path[i].y) });
		}
	}
	catch (...)
	{
		runYdotool({ "click", "0x80" });
		throw;
	}
	runYdotool({ "click", "0x80" });
	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? Random::rangeInt(50, 140) : 40));
}

void WaylandController::drag(int x1, int y1, int x2, int y2, int durationMs)
{
	swipe(x1, y1, x2, y2, durationMs);
}

void WaylandController::keyPress(const std::string& key)
{
	if (toLowerTrim(key) == "ctrl+a")
	{
		runYdotool({ "key", "29:1", "30:1", "30:0", "29:0" });
		return;
	}
	const int code = resolveEvdevKeycode(key);
	if (code < 0)
	{
		throw std::invalid_argument("Unsupported Wayland key: " + key);
	}
	const std::string codeStr = std::to_string(code);
	runYdotool({ "key", codeStr + ":1", codeStr + ":0" });
	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? Random::rangeInt(30, 90) : 30));
}

void WaylandController::inputText(const std::string& text)
{
	if (text.empty()) return;
	runYdotool({ "type", "--", text });
	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? Random::rangeInt(40, 110) : 40));
}

cv::Size WaylandController::screenSize()
{
	{
		std::lock_guard<std::mutex> lock(m_sizeMutex);
		if (m_cachedSize.width > 0 && m_cachedSize.height > 0)
		{
			return m_cachedSize;
		}
	}
	cv::Mat frame = captureScreen();
	return frame.empty() ? cv::Size(0, 0) : frame.size();
}

} // namespace ase

#endif // __linux__
