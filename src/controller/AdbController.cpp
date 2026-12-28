#include "ase/AdbController.hpp"

#include <algorithm>
#include <array>
#include <cctype>
#include <chrono>
#include <cstdio>
#include <sstream>
#include <thread>
#include <vector>

#ifdef _WIN32
#include <windows.h>
#else
#include <cerrno>
#include <csignal>
#include <fcntl.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#endif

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

void ensureSigpipeIgnored()
{
	static std::once_flag flag;
	std::call_once(flag, []() {
		std::signal(SIGPIPE, SIG_IGN);
	});
}

std::string singleQuotePosix(const std::string& s)
{
	std::string out = "'";
	for (char c : s)
	{
		if (c == '\'')
		{
			out += "'\\''";
		}
		else
		{
			out.push_back(c);
		}
	}
	out.push_back('\'');
	return out;
}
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

std::string resolveAndroidKeycode(const std::string& rawKey)
{
	const std::string key = toLowerTrim(rawKey);
	if (key.empty()) return {};

	// Pure numeric Android keycode (e.g. "66", "4")
	const bool allDigits = std::all_of(key.begin(), key.end(), [](unsigned char c) {
		return std::isdigit(c) != 0;
	});
	if (allDigits)
	{
		return key;
	}

	if (key == "enter" || key == "return") return "KEYCODE_ENTER";
	if (key == "esc" || key == "escape") return "KEYCODE_ESCAPE";
	if (key == "back") return "KEYCODE_BACK";
	if (key == "home") return "KEYCODE_HOME";
	if (key == "menu") return "KEYCODE_MENU";
	if (key == "recent" || key == "recents" || key == "app_switch") return "KEYCODE_APP_SWITCH";
	if (key == "power") return "KEYCODE_POWER";
	if (key == "volume_up" || key == "vol_up") return "KEYCODE_VOLUME_UP";
	if (key == "volume_down" || key == "vol_down") return "KEYCODE_VOLUME_DOWN";
	if (key == "tab") return "KEYCODE_TAB";
	if (key == "space") return "KEYCODE_SPACE";
	if (key == "backspace" || key == "del") return "KEYCODE_DEL";
	if (key == "delete" || key == "forward_del") return "KEYCODE_FORWARD_DEL";
	if (key == "up") return "KEYCODE_DPAD_UP";
	if (key == "down") return "KEYCODE_DPAD_DOWN";
	if (key == "left") return "KEYCODE_DPAD_LEFT";
	if (key == "right") return "KEYCODE_DPAD_RIGHT";
	if (key == "center" || key == "dpad_center") return "KEYCODE_DPAD_CENTER";
	if (key == "page_up" || key == "pageup" || key == "pgup") return "KEYCODE_PAGE_UP";
	if (key == "page_down" || key == "pagedown" || key == "pgdn") return "KEYCODE_PAGE_DOWN";

	if (key.size() == 1)
	{
		const unsigned char ch = static_cast<unsigned char>(key[0]);
		if (ch >= 'a' && ch <= 'z')
		{
			return std::string("KEYCODE_") + static_cast<char>(std::toupper(ch));
		}
		if (ch >= '0' && ch <= '9')
		{
			return std::string("KEYCODE_") + static_cast<char>(ch);
		}
	}

	if (key.rfind("keycode_", 0) == 0)
	{
		std::string upper;
		upper.reserve(key.size());
		for (char c : key)
		{
			const unsigned char uc = static_cast<unsigned char>(c);
			if (std::isalnum(uc) || c == '_')
			{
				upper.push_back(static_cast<char>(std::toupper(uc)));
			}
			else
			{
				return {};
			}
		}
		return upper;
	}

	return {};
}

std::string escapeAdbInputText(const std::string& text)
{
	std::string out;
	out.reserve(text.size() * 2);
	for (char c : text)
	{
		const unsigned char uc = static_cast<unsigned char>(c);
		if (c == ' ')
		{
			out += "%s";
		}
		else if (uc < 0x20 || uc == 0x7F)
		{
			// Skip raw control characters
			continue;
		}
		else
		{
			switch (c)
			{
			case '\\':
			case '"':
			case '\'':
			case '`':
			case '$':
			case '&':
			case '|':
			case ';':
			case '(':
			case ')':
			case '<':
			case '>':
			case '*':
			case '?':
			case '[':
			case ']':
			case '{':
			case '}':
			case '~':
			case '#':
			case '!':
			case '^':
				out.push_back('\\');
				out.push_back(c);
				break;
			default:
				out.push_back(c);
				break;
			}
		}
	}
	return out;
}
} // namespace

AdbController::AdbController(
	std::string adbPath,
	std::string deviceSerial,
	bool persistentShell,
	bool humanize)
	: m_adbPath(adbPath.empty() ? "adb" : std::move(adbPath))
	, m_deviceSerial(std::move(deviceSerial))
	, m_persistentShell(persistentShell)
	, m_humanize(humanize)
{
}

AdbController::~AdbController()
{
	std::lock_guard<std::mutex> lock(m_shellMutex);
	closeShellLocked();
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
		throw std::runtime_error("Failed to spawn ADB command");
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
		throw std::runtime_error("ADB command failed: " + output);
	}
	return output;
}

bool AdbController::openShellLocked()
{
#ifdef _WIN32
	if (m_shellWriteHandle != nullptr && isShellAliveLocked())
	{
		return true;
	}
	closeShellLocked();

	SECURITY_ATTRIBUTES sa{};
	sa.nLength = sizeof(sa);
	sa.bInheritHandle = TRUE;
	sa.lpSecurityDescriptor = nullptr;

	HANDLE readPipe = nullptr;
	HANDLE writePipe = nullptr;
	if (!CreatePipe(&readPipe, &writePipe, &sa, 0))
	{
		Logger::warn("adb", "Failed to create persistent ADB shell pipe on Windows.");
		return false;
	}

	if (!SetHandleInformation(writePipe, HANDLE_FLAG_INHERIT, 0))
	{
		CloseHandle(readPipe);
		CloseHandle(writePipe);
		return false;
	}

	HANDLE hNull = CreateFileA(
		"NUL",
		GENERIC_WRITE,
		FILE_SHARE_READ | FILE_SHARE_WRITE,
		&sa,
		OPEN_EXISTING,
		FILE_ATTRIBUTE_NORMAL,
		nullptr);

	STARTUPINFOA si{};
	si.cb = sizeof(si);
	si.dwFlags = STARTF_USESTDHANDLES;
	si.hStdInput = readPipe;
	si.hStdOutput = (hNull != INVALID_HANDLE_VALUE) ? hNull : GetStdHandle(STD_OUTPUT_HANDLE);
	si.hStdError = (hNull != INVALID_HANDLE_VALUE) ? hNull : GetStdHandle(STD_ERROR_HANDLE);

	PROCESS_INFORMATION pi{};
	const std::string cmdStr = buildCommand("shell");
	std::vector<char> cmdBuf(cmdStr.begin(), cmdStr.end());
	cmdBuf.push_back('\0');

	const BOOL ok = CreateProcessA(
		nullptr,
		cmdBuf.data(),
		nullptr,
		nullptr,
		TRUE,
		CREATE_NO_WINDOW,
		nullptr,
		nullptr,
		&si,
		&pi);

	CloseHandle(readPipe);
	if (hNull != INVALID_HANDLE_VALUE)
	{
		CloseHandle(hNull);
	}

	if (!ok)
	{
		CloseHandle(writePipe);
		Logger::warn("adb", "Failed to launch persistent ADB shell process.");
		return false;
	}

	CloseHandle(pi.hThread);
	m_shellWriteHandle = writePipe;
	m_shellProcessHandle = pi.hProcess;
	return true;
#else
	ensureSigpipeIgnored();

	if (m_shellWriteFd >= 0 && isShellAliveLocked())
	{
		return true;
	}
	closeShellLocked();

	int pipeFds[2] = { -1, -1 };
	if (::pipe(pipeFds) != 0)
	{
		Logger::warn("adb", "Failed to create persistent ADB shell pipe.");
		return false;
	}

	const pid_t pid = ::fork();
	if (pid < 0)
	{
		::close(pipeFds[0]);
		::close(pipeFds[1]);
		Logger::warn("adb", "Failed to fork persistent ADB shell process.");
		return false;
	}

	if (pid == 0)
	{
		// Child process
		::dup2(pipeFds[0], STDIN_FILENO);
		::close(pipeFds[0]);
		::close(pipeFds[1]);

		const int devNull = ::open("/dev/null", O_RDWR);
		if (devNull >= 0)
		{
			::dup2(devNull, STDOUT_FILENO);
			::dup2(devNull, STDERR_FILENO);
			if (devNull > STDERR_FILENO)
			{
				::close(devNull);
			}
		}

		std::vector<std::string> storage;
		storage.push_back(m_adbPath);
		if (!m_deviceSerial.empty())
		{
			storage.push_back("-s");
			storage.push_back(m_deviceSerial);
		}
		storage.push_back("shell");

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

	// Parent process
	::close(pipeFds[0]);
	m_shellWriteFd = pipeFds[1];
	m_shellPid = static_cast<long long>(pid);
	return true;
#endif
}

bool AdbController::isShellAliveLocked()
{
#ifdef _WIN32
	if (m_shellWriteHandle == nullptr || m_shellProcessHandle == nullptr)
	{
		return false;
	}
	const DWORD waitRes = WaitForSingleObject(static_cast<HANDLE>(m_shellProcessHandle), 0);
	return waitRes == WAIT_TIMEOUT;
#else
	if (m_shellWriteFd < 0 || m_shellPid <= 0)
	{
		return false;
	}
	int status = 0;
	const pid_t res = ::waitpid(static_cast<pid_t>(m_shellPid), &status, WNOHANG);
	if (res == 0)
	{
		return true;
	}
	// Child already exited or disappeared
	::close(m_shellWriteFd);
	m_shellWriteFd = -1;
	m_shellPid = -1;
	return false;
#endif
}

void AdbController::closeShellLocked()
{
#ifdef _WIN32
	if (m_shellWriteHandle != nullptr)
	{
		const char exitCmd[] = "exit\n";
		DWORD written = 0;
		WriteFile(static_cast<HANDLE>(m_shellWriteHandle), exitCmd, static_cast<DWORD>(sizeof(exitCmd) - 1), &written, nullptr);
		CloseHandle(static_cast<HANDLE>(m_shellWriteHandle));
		m_shellWriteHandle = nullptr;
	}
	if (m_shellProcessHandle != nullptr)
	{
		HANDLE proc = static_cast<HANDLE>(m_shellProcessHandle);
		if (WaitForSingleObject(proc, 200) == WAIT_TIMEOUT)
		{
			TerminateProcess(proc, 0);
			WaitForSingleObject(proc, 200);
		}
		CloseHandle(proc);
		m_shellProcessHandle = nullptr;
	}
#else
	if (m_shellWriteFd >= 0)
	{
		const char exitCmd[] = "exit\n";
		const ssize_t ignored = ::write(m_shellWriteFd, exitCmd, sizeof(exitCmd) - 1);
		(void)ignored;
		::close(m_shellWriteFd);
		m_shellWriteFd = -1;
	}
	if (m_shellPid > 0)
	{
		const pid_t pid = static_cast<pid_t>(m_shellPid);
		int status = 0;
		bool reaped = false;
		for (int i = 0; i < 10; ++i)
		{
			const pid_t res = ::waitpid(pid, &status, WNOHANG);
			if (res == pid || (res < 0 && errno == ECHILD))
			{
				reaped = true;
				break;
			}
			std::this_thread::sleep_for(std::chrono::milliseconds(10));
		}
		if (!reaped)
		{
			::kill(pid, SIGTERM);
			for (int i = 0; i < 10; ++i)
			{
				const pid_t res = ::waitpid(pid, &status, WNOHANG);
				if (res == pid || (res < 0 && errno == ECHILD))
				{
					reaped = true;
					break;
				}
				std::this_thread::sleep_for(std::chrono::milliseconds(10));
			}
		}
		if (!reaped)
		{
			::kill(pid, SIGKILL);
			::waitpid(pid, &status, 0);
		}
		m_shellPid = -1;
	}
#endif
}

bool AdbController::writeShellLineLocked(const std::string& line)
{
	const std::string payload = line + "\n";
#ifdef _WIN32
	if (m_shellWriteHandle == nullptr) return false;
	const char* ptr = payload.data();
	std::size_t remaining = payload.size();
	while (remaining > 0)
	{
		DWORD written = 0;
		if (!WriteFile(static_cast<HANDLE>(m_shellWriteHandle), ptr, static_cast<DWORD>(remaining), &written, nullptr) || written == 0)
		{
			return false;
		}
		ptr += written;
		remaining -= written;
	}
	return true;
#else
	if (m_shellWriteFd < 0) return false;
	const char* ptr = payload.data();
	std::size_t remaining = payload.size();
	while (remaining > 0)
	{
		const ssize_t n = ::write(m_shellWriteFd, ptr, remaining);
		if (n < 0)
		{
			if (errno == EINTR) continue;
			return false;
		}
		if (n == 0) return false;
		ptr += n;
		remaining -= static_cast<std::size_t>(n);
	}
	return true;
#endif
}

bool AdbController::sendShellCommand(const std::string& shellCmd)
{
	if (m_persistentShell)
	{
		std::lock_guard<std::mutex> lock(m_shellMutex);
		if (isShellAliveLocked() || openShellLocked())
		{
			if (writeShellLineLocked(shellCmd))
			{
				return true;
			}
			// Pipe broke: close, reopen once, and retry
			closeShellLocked();
			if (openShellLocked() && writeShellLineLocked(shellCmd))
			{
				return true;
			}
			closeShellLocked();
		}
		Logger::warn("adb", "Persistent ADB shell unavailable; falling back to one-shot ADB command.");
	}

#ifdef _WIN32
	runTextCommand("shell " + quoteArg(shellCmd));
#else
	runTextCommand("shell " + singleQuotePosix(shellCmd));
#endif
	return false;
}

bool AdbController::isConnected() const
{
	try
	{
		std::istringstream output(runTextCommand("get-state"));
		std::string line;
		while (std::getline(output, line))
			if (toLowerTrim(line) == "device") return true;
	}
	catch (const std::exception& ex) { Logger::warn("adb", ex.what()); }
	return false;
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
	const int cx = x + (m_humanize ? Random::gaussianOffset(1.5, 4) : 0);
	const int cy = y + (m_humanize ? Random::gaussianOffset(1.5, 4) : 0);
	sendShellCommand("input tap " + std::to_string(cx) + " " + std::to_string(cy));
	std::this_thread::sleep_for(std::chrono::milliseconds(m_humanize ? Random::rangeInt(50, 150) : 50));
}

void AdbController::doubleClick(int x, int y)
{
	click(x, y);
	std::this_thread::sleep_for(std::chrono::milliseconds(m_humanize ? Random::rangeInt(80, 180) : 100));
	click(x, y);
}

void AdbController::longClick(int x, int y, int durationMs)
{
	const int cx = x + (m_humanize ? Random::gaussianOffset(1.5, 4) : 0);
	const int cy = y + (m_humanize ? Random::gaussianOffset(1.5, 4) : 0);
	const int dur = std::max(100, durationMs + (m_humanize ? Random::rangeInt(-80, 80) : 0));
	std::ostringstream oss;
	oss << "input swipe " << cx << " " << cy << " " << cx << " " << cy << " " << dur;
	const bool viaPersistent = sendShellCommand(oss.str());
	const int extraDelay = m_humanize ? Random::rangeInt(50, 150) : 50;
	std::this_thread::sleep_for(std::chrono::milliseconds((viaPersistent ? dur : 0) + extraDelay));
}

void AdbController::swipe(int x1, int y1, int x2, int y2, int durationMs)
{
	const int dur = std::max(50, durationMs + (m_humanize ? Random::rangeInt(-50, 50) : 0));
	std::ostringstream oss;
	oss << "input swipe " << x1 << " " << y1 << " " << x2 << " " << y2 << " " << dur;
	const bool viaPersistent = sendShellCommand(oss.str());
	const int extraDelay = m_humanize ? Random::rangeInt(100, 250) : 80;
	std::this_thread::sleep_for(std::chrono::milliseconds((viaPersistent ? dur : 0) + extraDelay));
}

void AdbController::drag(int x1, int y1, int x2, int y2, int durationMs)
{
	swipe(x1, y1, x2, y2, durationMs);
}

void AdbController::keyPress(const std::string& key)
{
	if (toLowerTrim(key) == "ctrl+a")
	{
		runTextCommand("shell input keycombination KEYCODE_CTRL_LEFT KEYCODE_A");
		return;
	}
	const std::string code = resolveAndroidKeycode(key);
	if (code.empty())
	{
		throw std::invalid_argument("Unsupported ADB key: " + key);
	}
	sendShellCommand("input keyevent " + code);
	std::this_thread::sleep_for(std::chrono::milliseconds(m_humanize ? Random::rangeInt(40, 110) : 40));
}

void AdbController::inputText(const std::string& text)
{
	if (text.empty()) return;
	const std::string escaped = escapeAdbInputText(text);
	if (escaped.empty()) return;
	sendShellCommand("input text " + escaped);
	std::this_thread::sleep_for(std::chrono::milliseconds(m_humanize ? Random::rangeInt(50, 130) : 50));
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
