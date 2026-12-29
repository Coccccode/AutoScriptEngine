#pragma once

#include <cstdint>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

#include "ase/IOcrEngine.hpp"

namespace ase
{

struct OcrClientOptions
{
	std::string host = "127.0.0.1";
	int port = 8888;
	std::string executablePath; // Optional: path to PaddleOCR-json binary
	std::string configName = "config_chinese.txt";
	bool autoStart = true;
	int socketTimeoutMs = 10000;
	std::string backend = "auto";
};

class PaddleOcrClient : public IOcrEngine
{
public:
	explicit PaddleOcrClient(OcrClientOptions options);
	~PaddleOcrClient() override;

	PaddleOcrClient(const PaddleOcrClient&) = delete;
	PaddleOcrClient& operator=(const PaddleOcrClient&) = delete;

	bool ensureReady() override;
	bool isReady() const override;
	std::vector<OcrResult> recognize(const cv::Mat& image, const std::string& configName = "") override;

	void stopManagedProcess();

private:
	bool canConnect() const;
	bool launchProcess();
	std::string sendTcpRequest(const std::string& jsonBody) const;
	static std::string encodeMatToBase64Png(const cv::Mat& image);
	static std::string base64Encode(const unsigned char* data, std::size_t len);
	static std::vector<OcrResult> parseResponse(const std::string& jsonStr);

	OcrClientOptions m_options;
	mutable std::mutex m_mutex;

	struct ProcessHandle;
	std::unique_ptr<ProcessHandle> m_process;
};

// Shared pool so multiple instances reuse the same OCR daemon instead of port conflicts.
class OcrServicePool
{
public:
	static std::shared_ptr<IOcrEngine> acquire(const OcrClientOptions& options);
	static void shutdownAll();
};

} // namespace ase
