#pragma once

#include <mutex>
#include <string>

#include "ase/IController.hpp"

namespace ase
{

class AdbController : public IController
{
public:
	AdbController(
		std::string adbPath,
		std::string deviceSerial,
		bool persistentShell = true,
		bool humanize = true);
	~AdbController() override;

	AdbController(const AdbController&) = delete;
	AdbController& operator=(const AdbController&) = delete;

	std::string backendName() const override { return "adb"; }
	bool isConnected() const override;

	cv::Mat captureScreen() override;
	void click(int x, int y) override;
	void doubleClick(int x, int y) override;
	void longClick(int x, int y, int durationMs = 1000) override;
	void swipe(int x1, int y1, int x2, int y2, int durationMs = 300) override;
	void drag(int x1, int y1, int x2, int y2, int durationMs = 500) override;
	void keyPress(const std::string& key) override;
	void inputText(const std::string& text) override;
	cv::Size screenSize() override;

private:
	std::string buildCommand(const std::string& args) const;
	std::string runTextCommand(const std::string& args) const;

	bool openShellLocked();
	void closeShellLocked();
	bool isShellAliveLocked();
	bool writeShellLineLocked(const std::string& line);
	// Returns true if dispatched via persistent shell, false if executed via runTextCommand fallback.
	bool sendShellCommand(const std::string& shellCmd);

	std::string m_adbPath;
	std::string m_deviceSerial;
	bool m_persistentShell = true;
	bool m_humanize = true;

	mutable std::mutex m_sizeMutex;
	cv::Size m_cachedSize{ 0, 0 };

	std::mutex m_shellMutex;
#ifdef _WIN32
	void* m_shellWriteHandle = nullptr;
	void* m_shellProcessHandle = nullptr;
#else
	int m_shellWriteFd = -1;
	long long m_shellPid = -1;
#endif
};

} // namespace ase
