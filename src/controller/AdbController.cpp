#include "ase/AdbController.hpp"

#include <array>
#include <chrono>
#include <cstdio>
#include <sstream>
#include <thread>
#include <vector>

#include <opencv2/imgcodecs.hpp>

#include "ase/Logger.hpp"
#include "ase/Random.hpp"

namespace ase
{

namespace
{
#ifdef _WIN32
FILE* openPipe(const char* cmd, const char* mode) { return _popen(cmd, mode); }
int closePipe(FILE* p) { return _pclose(p); }
constexpr const char* kReadBinaryMode = "rb";
constexpr const char* kReadTextMode = "r";
#else
FILE* openPipe(const char* cmd, const char* mode) { return popen(cmd, mode); }
int closePipe(FILE* p) { return pclose(p); }
constexpr const char* kReadBinaryMode = "r";
constexpr const char* kReadTextMode = "r";
#endif

std::string quoteArg(const std::string& s)
{
	if (s.empty()) return "\"\"";
	if (s.find_first_of(" \t\"'") == std::string::npos) return s;
	std::string out = "\"";
	for (char c : s)
	{
		if (c == '"') out += "\\\"";
		else out.push_back(c);
	}
	out.push_back('"');
	return out;
}
} // namespace

AdbController::AdbController(std::string adbPath, std::string deviceSerial)
	: m_adbPath(adbPath.empty() ? "adb" : std::move(adbPath))
	, m_deviceSerial(std::move(deviceSerial))
{
}

std::string AdbController::buildCommand(const std::string& args) const
{
	std::string cmd = quoteArg(m_adbPath);
	if (!m_deviceSerial.empty())
	{
		cmd += " -s " + quoteArg(m_deviceSerial);
	}
	cmd += " " + args;
	return cmd;
}

std::string AdbController::runTextCommand(const std::string& args) const
{
	const std::string cmd = buildCommand(args) + " 2>&1";
	FILE* pipe = openPipe(cmd.c_str(), kReadTextMode);
	if (!pipe)
	{
		Logger::error("adb", "Failed to spawn ADB command: " + cmd);
		return {};
	}

	std::array<char, 4096> buf{};
	std::string output;
	while (std::fgets(buf.data(), static_cast<int>(buf.size()), pipe) != nullptr)
	{
		output += buf.data();
	}

	const int rc = closePipe(pipe);
	if (rc != 0)
	{
		Logger::warn("adb", "ADB command exited with code " + std::to_string(rc) + ": " + output);
	}
	return output;
}

bool AdbController::isConnected() const
{
	const std::string out = runTextCommand("get-state");
	return out.find("device") != std::string::npos;
}

cv::Mat AdbController::captureScreen()
{
	const std::string cmd = buildCommand("exec-out screencap -p");
	FILE* pipe = openPipe(cmd.c_str(), kReadBinaryMode);
	if (!pipe)
	{
		Logger::error("adb", "Failed to start ADB screencap");
		return {};
	}

	std::vector<unsigned char> pngData;
	pngData.reserve(512 * 1024);
	unsigned char buf[16384];
	std::size_t n = 0;
	while ((n = std::fread(buf, 1, sizeof(buf), pipe)) > 0)
	{
		pngData.insert(pngData.end(), buf, buf + n);
	}
	closePipe(pipe);

	if (pngData.size() < 8)
	{
		return {};
	}

	cv::Mat img = cv::imdecode(pngData, cv::IMREAD_COLOR);
	if (!img.empty())
	{
		std::lock_guard<std::mutex> lock(m_sizeMutex);
		m_cachedSize = img.size();
	}
	return img;
}

void AdbController::click(int x, int y)
{
	const int cx = x + Random::rangeInt(-3, 3);
	const int cy = y + Random::rangeInt(-3, 3);
	runTextCommand("shell input tap " + std::to_string(cx) + " " + std::to_string(cy));
	std::this_thread::sleep_for(std::chrono::milliseconds(Random::rangeInt(50, 150)));
}

void AdbController::doubleClick(int x, int y)
{
	click(x, y);
	std::this_thread::sleep_for(std::chrono::milliseconds(Random::rangeInt(80, 180)));
	click(x, y);
}

void AdbController::longClick(int x, int y, int durationMs)
{
	const int cx = x + Random::rangeInt(-3, 3);
	const int cy = y + Random::rangeInt(-3, 3);
	const int dur = std::max(100, durationMs + Random::rangeInt(-80, 80));
	std::ostringstream oss;
	oss << "shell input swipe " << cx << " " << cy << " " << cx << " " << cy << " " << dur;
	runTextCommand(oss.str());
	std::this_thread::sleep_for(std::chrono::milliseconds(Random::rangeInt(50, 150)));
}

void AdbController::swipe(int x1, int y1, int x2, int y2, int durationMs)
{
	const int dur = std::max(50, durationMs + Random::rangeInt(-50, 50));
	std::ostringstream oss;
	oss << "shell input swipe " << x1 << " " << y1 << " " << x2 << " " << y2 << " " << dur;
	runTextCommand(oss.str());
	std::this_thread::sleep_for(std::chrono::milliseconds(Random::rangeInt(100, 250)));
}

void AdbController::drag(int x1, int y1, int x2, int y2, int durationMs)
{
	swipe(x1, y1, x2, y2, durationMs);
}

cv::Size AdbController::screenSize()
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
