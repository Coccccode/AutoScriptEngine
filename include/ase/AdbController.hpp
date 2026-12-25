#pragma once

#include <mutex>
#include <string>

#include "ase/IController.hpp"

namespace ase
{

class AdbController : public IController
{
public:
	AdbController(std::string adbPath, std::string deviceSerial);

	std::string backendName() const override { return "adb"; }
	bool isConnected() const override;

	cv::Mat captureScreen() override;
	void click(int x, int y) override;
	void doubleClick(int x, int y) override;
	void longClick(int x, int y, int durationMs = 1000) override;
	void swipe(int x1, int y1, int x2, int y2, int durationMs = 300) override;
	void drag(int x1, int y1, int x2, int y2, int durationMs = 500) override;
	cv::Size screenSize() override;

private:
	std::string buildCommand(const std::string& args) const;
	std::string runTextCommand(const std::string& args) const;

	std::string m_adbPath;
	std::string m_deviceSerial;
	mutable std::mutex m_sizeMutex;
	cv::Size m_cachedSize{ 0, 0 };
};

} // namespace ase
