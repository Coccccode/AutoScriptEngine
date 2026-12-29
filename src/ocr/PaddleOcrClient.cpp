#include "ase/PaddleOcrClient.hpp"

#include <chrono>
#include <cstring>
#include <filesystem>
#include <thread>
#include <unordered_map>

#include <nlohmann/json.hpp>
#include <opencv2/imgcodecs.hpp>

#include "ase/Logger.hpp"
#include "ase/NativeOcr.hpp"

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <signal.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#endif

namespace ase
{

namespace
{
constexpr const char* kBase64Chars =
	"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

#ifdef _WIN32
class WinsockGuard
{
public:
	WinsockGuard()
	{
		WSADATA data{};
		m_ok = (WSAStartup(MAKEWORD(2, 2), &data) == 0);
	}
	~WinsockGuard()
	{
		if (m_ok)
		{
			WSACleanup();
		}
	}
	bool ok() const { return m_ok; }

private:
	bool m_ok = false;
};

bool ensureWinsock()
{
	static WinsockGuard guard;
	return guard.ok();
}

using SocketFd = SOCKET;
constexpr SocketFd kInvalidSocket = INVALID_SOCKET;
void closeSocket(SocketFd s) { closesocket(s); }
#else
bool ensureWinsock() { return true; }
using SocketFd = int;
constexpr SocketFd kInvalidSocket = -1;
void closeSocket(SocketFd s) { close(s); }
#endif

std::filesystem::path resolveOcrExecutable(const std::string& configured)
{
	if (!configured.empty() && std::filesystem::exists(configured))
	{
		return std::filesystem::absolute(configured);
	}

	const std::vector<std::filesystem::path> candidates = {
#ifdef _WIN32
		"vendor/PaddleOCR-json_v.1.3.1/PaddleOCR-json.exe",
		"vendor/PaddleOCR-json/PaddleOCR-json.exe",
		"PaddleOCR-json_v.1.3.1/PaddleOCR-json.exe",
#else
		"vendor/PaddleOCR-json/PaddleOCR-json",
		"vendor/PaddleOCR-json_v.1.3.1/PaddleOCR-json",
		"/usr/local/bin/PaddleOCR-json",
#endif
	};

	for (const auto& candidate : candidates)
	{
		std::error_code ec;
		if (std::filesystem::exists(candidate, ec))
		{
			return std::filesystem::absolute(candidate, ec);
		}
	}
	return {};
}
} // namespace

struct PaddleOcrClient::ProcessHandle
{
#ifdef _WIN32
	HANDLE handle = nullptr;
#else
	pid_t pid = -1;
#endif

	bool isAlive()
	{
#ifdef _WIN32
		if (!handle) return false;
		DWORD code = 0;
		return GetExitCodeProcess(handle, &code) && code == STILL_ACTIVE;
#else
		if (pid <= 0) return false;
		int status = 0;
		pid_t res = waitpid(pid, &status, WNOHANG);
		if (res == pid || (res < 0 && errno == ECHILD)) pid = -1;
		return res == 0;
#endif
	}

	void terminate()
	{
#ifdef _WIN32
		if (handle)
		{
			TerminateProcess(handle, 0);
			CloseHandle(handle);
			handle = nullptr;
		}
#else
		if (pid > 0)
		{
			kill(pid, SIGTERM);
			int status = 0;
			waitpid(pid, &status, 0);
			pid = -1;
		}
#endif
	}

	~ProcessHandle()
	{
		terminate();
	}
};

PaddleOcrClient::PaddleOcrClient(OcrClientOptions options)
	: m_options(std::move(options))
	, m_process(std::make_unique<ProcessHandle>())
{
}

PaddleOcrClient::~PaddleOcrClient()
{
	stopManagedProcess();
}

void PaddleOcrClient::stopManagedProcess()
{
	std::lock_guard<std::mutex> lock(m_mutex);
	if (m_process)
	{
		m_process->terminate();
	}
}

bool PaddleOcrClient::isReady() const
{
	return canConnect();
}

bool PaddleOcrClient::ensureReady()
{
	std::lock_guard<std::mutex> lock(m_mutex);
	if (canConnect())
	{
		return true;
	}
	if (!m_options.autoStart)
	{
		Logger::warn("ocr", "OCR server not reachable at " + m_options.host + ":" + std::to_string(m_options.port));
		return false;
	}
	return launchProcess();
}

bool PaddleOcrClient::launchProcess()
{
	const auto exePath = resolveOcrExecutable(m_options.executablePath);
	const std::filesystem::path pyServerScript = std::filesystem::exists("tools/ocr_server.py")
		? std::filesystem::absolute("tools/ocr_server.py")
		: std::filesystem::path{};

	if (exePath.empty() && pyServerScript.empty())
	{
		Logger::error("ocr", "No OCR backend found (neither vendor/PaddleOCR-json nor tools/ocr_server.py).");
		return false;
	}

	const bool usePythonServer = exePath.empty();
	const auto workDir = usePythonServer ? pyServerScript.parent_path().parent_path() : exePath.parent_path();
	m_process->terminate();

#ifdef _WIN32
	std::string cmdLine;
	if (usePythonServer)
	{
		std::string pyExe = "python";
		if (std::filesystem::exists(".venv/Scripts/python.exe"))
		{
			pyExe = std::filesystem::absolute(".venv/Scripts/python.exe").string();
		}
		cmdLine = "\"" + pyExe + "\" \"" + pyServerScript.string() + "\" --host " + m_options.host + " --port " + std::to_string(m_options.port);
	}
	else
	{
		cmdLine = "\"" + exePath.string() + "\" -port=" + std::to_string(m_options.port);
		if (!m_options.configName.empty())
		{
			cmdLine += " --config_path=models/" + m_options.configName;
		}
	}

	STARTUPINFOA si{};
	PROCESS_INFORMATION pi{};
	si.cb = sizeof(si);
	std::vector<char> cmdBuf(cmdLine.begin(), cmdLine.end());
	cmdBuf.push_back('\0');

	// Pass workDir via lpCurrentDirectory instead of mutating process-global CWD!
	if (!CreateProcessA(
		nullptr,
		cmdBuf.data(),
		nullptr,
		nullptr,
		FALSE,
		CREATE_NO_WINDOW,
		nullptr,
		workDir.string().c_str(),
		&si,
		&pi))
	{
		Logger::error("ocr", "CreateProcessA failed for OCR server, error=" + std::to_string(GetLastError()));
		return false;
	}
	CloseHandle(pi.hThread);
	m_process->handle = pi.hProcess;
#else
	pid_t pid = fork();
	if (pid < 0)
	{
		Logger::error("ocr", "fork() failed while launching OCR server");
		return false;
	}
	if (pid == 0)
	{
		if (chdir(workDir.c_str()) != 0)
		{
			_exit(127);
		}
		if (usePythonServer)
		{
			std::string pyExe = "python3";
			if (std::filesystem::exists(workDir / ".venv/bin/python"))
			{
				pyExe = (workDir / ".venv/bin/python").string();
			}
			std::string scriptStr = pyServerScript.string();
			std::string hostFlag = "--host";
			std::string hostVal = m_options.host;
			std::string portFlag = "--port";
			std::string portVal = std::to_string(m_options.port);
			char* argv[] = {
				pyExe.data(),
				scriptStr.data(),
				hostFlag.data(),
				hostVal.data(),
				portFlag.data(),
				portVal.data(),
				nullptr
			};
			execvp(pyExe.c_str(), argv);
			_exit(127);
		}
		std::string portArg = "-port=" + std::to_string(m_options.port);
		std::string cfgArg = "--config_path=models/" + m_options.configName;
		std::vector<char*> argv;
		std::string exeStr = exePath.string();
		argv.push_back(exeStr.data());
		argv.push_back(portArg.data());
		if (!m_options.configName.empty())
		{
			argv.push_back(cfgArg.data());
		}
		argv.push_back(nullptr);
		execv(exePath.c_str(), argv.data());
		_exit(127);
	}
	m_process->pid = pid;
#endif

	for (int retry = 0; retry < 75; ++retry)
	{
		if (!m_process->isAlive())
		{
			Logger::error("ocr", "OCR server process exited prematurely during startup");
			return false;
		}
		if (canConnect())
		{
			Logger::info("ocr", std::string(usePythonServer ? "RapidOCR server" : "PaddleOCR-json")
				+ " started on " + m_options.host + ":" + std::to_string(m_options.port));
			return true;
		}
		std::this_thread::sleep_for(std::chrono::milliseconds(200));
	}

	Logger::error("ocr", "Timed out waiting for OCR server on port " + std::to_string(m_options.port));
	return false;
}

bool PaddleOcrClient::canConnect() const
{
	if (!ensureWinsock()) return false;

	SocketFd sock = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
	if (sock == kInvalidSocket) return false;

#ifdef _WIN32
	DWORD timeout = 1000;
	setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char*>(&timeout), sizeof(timeout));
	setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, reinterpret_cast<const char*>(&timeout), sizeof(timeout));
#else
	timeval tv{ 1, 0 };
	setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
	setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
#endif

	sockaddr_in addr{};
	addr.sin_family = AF_INET;
	addr.sin_port = htons(static_cast<uint16_t>(m_options.port));
	if (inet_pton(AF_INET, m_options.host.c_str(), &addr.sin_addr) != 1)
	{
		closeSocket(sock);
		return false;
	}

	const bool ok = (connect(sock, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) == 0);
	closeSocket(sock);
	return ok;
}

std::string PaddleOcrClient::sendTcpRequest(const std::string& jsonBody) const
{
	if (!ensureWinsock()) return {};

	SocketFd sock = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
	if (sock == kInvalidSocket) return {};

#ifdef _WIN32
	DWORD timeout = static_cast<DWORD>(m_options.socketTimeoutMs);
	setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char*>(&timeout), sizeof(timeout));
	setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, reinterpret_cast<const char*>(&timeout), sizeof(timeout));
#else
	timeval tv{};
	tv.tv_sec = m_options.socketTimeoutMs / 1000;
	tv.tv_usec = (m_options.socketTimeoutMs % 1000) * 1000;
	setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
	setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
#endif

	sockaddr_in addr{};
	addr.sin_family = AF_INET;
	addr.sin_port = htons(static_cast<uint16_t>(m_options.port));
	if (inet_pton(AF_INET, m_options.host.c_str(), &addr.sin_addr) != 1)
	{
		closeSocket(sock);
		return {};
	}

	if (connect(sock, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) != 0)
	{
		closeSocket(sock);
		return {};
	}

	std::string payload = jsonBody;
	if (payload.empty() || payload.back() != '\n')
	{
		payload.push_back('\n');
	}

#ifdef MSG_NOSIGNAL
	constexpr int sendFlags = MSG_NOSIGNAL;
#else
	constexpr int sendFlags = 0;
#endif
	const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(m_options.socketTimeoutMs);
	std::size_t totalSent = 0;
	while (totalSent < payload.size())
	{
		const auto sent = send(
			sock,
			payload.data() + totalSent,
			static_cast<int>(payload.size() - totalSent),
			sendFlags);
		if (sent <= 0 || std::chrono::steady_clock::now() > deadline)
		{
			closeSocket(sock);
			return {};
		}
		totalSent += static_cast<std::size_t>(sent);
	}

	std::string response;
	char buf[8192];
	int depth = 0;
	bool started = false;
	bool inStr = false;
	bool escaped = false;

	while (true)
	{
		const auto received = recv(sock, buf, sizeof(buf), 0);
		if (received <= 0)
		{
			break;
		}
		if (response.size() + received > 8 * 1024 * 1024 || std::chrono::steady_clock::now() > deadline)
		{
			closeSocket(sock);
			return {};
		}
		response.append(buf, static_cast<std::size_t>(received));

		for (int i = 0; i < received; ++i)
		{
			const char ch = buf[i];
			if (escaped)
			{
				escaped = false;
				continue;
			}
			if (ch == '\\' && inStr)
			{
				escaped = true;
				continue;
			}
			if (ch == '"')
			{
				inStr = !inStr;
				continue;
			}
			if (inStr) continue;

			if (ch == '{')
			{
				started = true;
				++depth;
			}
			else if (ch == '}' && started)
			{
				--depth;
			}
		}

		if (started && depth <= 0)
		{
			break;
		}
	}

	closeSocket(sock);
	return response;
}

std::string PaddleOcrClient::base64Encode(const unsigned char* data, std::size_t len)
{
	std::string result;
	result.reserve(((len + 2) / 3) * 4);
	for (std::size_t i = 0; i < len; i += 3)
	{
		unsigned long n = static_cast<unsigned long>(data[i]) << 16;
		if (i + 1 < len) n |= static_cast<unsigned long>(data[i + 1]) << 8;
		if (i + 2 < len) n |= static_cast<unsigned long>(data[i + 2]);

		result.push_back(kBase64Chars[(n >> 18) & 0x3F]);
		result.push_back(kBase64Chars[(n >> 12) & 0x3F]);
		result.push_back((i + 1 < len) ? kBase64Chars[(n >> 6) & 0x3F] : '=');
		result.push_back((i + 2 < len) ? kBase64Chars[n & 0x3F] : '=');
	}
	return result;
}

std::string PaddleOcrClient::encodeMatToBase64Png(const cv::Mat& image)
{
	if (image.empty())
	{
		return {};
	}
	std::vector<unsigned char> buf;
	std::vector<int> params = { cv::IMWRITE_PNG_COMPRESSION, 1 };
	if (!cv::imencode(".png", image, buf, params))
	{
		return {};
	}
	return base64Encode(buf.data(), buf.size());
}

std::vector<OcrResult> PaddleOcrClient::parseResponse(const std::string& jsonStr)
{
	std::vector<OcrResult> results;
	const auto root = nlohmann::json::parse(jsonStr);
	const int code = root.value("code", 100);
	if (code == 101) return results; // Valid image, no text.
	if (code != 100 || !root.contains("data") || !root["data"].is_array())
		throw std::runtime_error("Invalid OCR response, code " + std::to_string(code));

	for (const auto& item : root["data"])
	{
		if (!item.is_object() || !item.contains("text") || !item.contains("score"))
			throw std::runtime_error("Malformed OCR result");

		OcrResult r;
		r.text = item.value("text", std::string{});
		r.score = item.value("score", 0.0);

		if (item.contains("box") && item["box"].is_array())
		{
			const auto& box = item["box"];
			if (box.size() >= 4 && box[0].is_array() && box[2].is_array() &&
				box[0].size() >= 2 && box[2].size() >= 2)
			{
				const int x1 = box[0][0].get<int>();
				const int y1 = box[0][1].get<int>();
				const int x2 = box[2][0].get<int>();
				const int y2 = box[2][1].get<int>();
				r.bounds = cv::Rect(x1, y1, std::max(0, x2 - x1), std::max(0, y2 - y1));
			}
			else if (box.size() >= 4 && box[0].is_number())
			{
				const int x1 = box[0].get<int>();
				const int y1 = box[1].get<int>();
				const int x2 = box[2].get<int>();
				const int y2 = box[3].get<int>();
				r.bounds = cv::Rect(x1, y1, std::max(0, x2 - x1), std::max(0, y2 - y1));
			}
		}
		else
		{
			r.bounds = cv::Rect(
				item.value("x", 0),
				item.value("y", 0),
				item.value("width", 0),
				item.value("height", 0));
		}
		if (r.bounds.empty()) throw std::runtime_error("Invalid OCR bounds");
		results.push_back(std::move(r));
	}

	return results;
}

std::vector<OcrResult> PaddleOcrClient::recognize(const cv::Mat& image, const std::string& configName)
{
	if (image.empty()) throw std::runtime_error("Empty OCR image");
	if (!ensureReady()) throw std::runtime_error("OCR server unavailable");

	const std::string b64 = encodeMatToBase64Png(image);
	if (b64.empty()) throw std::runtime_error("OCR image encoding failed");

	nlohmann::json req;
	req["image_base64"] = b64;
	if (!configName.empty())
	{
		req["config_path"] = "models/" + configName;
	}

	const std::string resp = sendTcpRequest(req.dump());
	if (resp.empty()) throw std::runtime_error("OCR connection failed or timed out");
	return parseResponse(resp);
}

namespace
{
std::mutex g_poolMutex;
std::unordered_map<std::string, std::shared_ptr<PaddleOcrClient>> g_pool;
} // namespace

std::shared_ptr<IOcrEngine> OcrServicePool::acquire(const OcrClientOptions& options)
{
	if (options.backend != "auto" && options.backend != "native" && options.backend != "tcp")
		throw std::invalid_argument("Unknown OCR backend: " + options.backend);
	const bool defaults = options.host == "127.0.0.1" && options.port == 8888 &&
		options.executablePath.empty() && options.configName == "config_chinese.txt";
	if (options.backend == "native" || (options.backend == "auto" && defaults && nativeOcrAvailable()))
		return nativeOcrEngine();
	std::lock_guard<std::mutex> lock(g_poolMutex);
	const std::string key = nlohmann::json::array({options.host, options.port, options.configName,
		options.executablePath, options.autoStart, options.socketTimeoutMs}).dump();
	auto it = g_pool.find(key);
	if (it != g_pool.end())
	{
		return it->second;
	}
	auto client = std::make_shared<PaddleOcrClient>(options);
	g_pool[key] = client;
	return client;
}

void OcrServicePool::shutdownAll()
{
	std::lock_guard<std::mutex> lock(g_poolMutex);
	for (auto& [_, client] : g_pool)
	{
		if (client)
		{
			client->stopManagedProcess();
		}
	}
	g_pool.clear();
}

} // namespace ase
