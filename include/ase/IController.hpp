#pragma once

#include <string>
#include <stdexcept>

#include <opencv2/core.hpp>

namespace ase
{

class IController
{
public:
	virtual ~IController() = default;

	virtual std::string backendName() const = 0;
	virtual bool isConnected() const = 0;

	virtual cv::Mat captureScreen() = 0;
	// Input methods must throw on disconnect, unsupported input or dispatch failure.
	virtual void click(int x, int y) = 0;
	virtual void doubleClick(int x, int y) = 0;
	virtual void longClick(int x, int y, int durationMs = 1000) = 0;
	virtual void swipe(int x1, int y1, int x2, int y2, int durationMs = 300) = 0;
	virtual void drag(int x1, int y1, int x2, int y2, int durationMs = 500) = 0;

	// Keyboard & text input (cross-platform: ADB keyevent/text, Win32 VK, Linux XTest/ydotool)
	virtual void keyPress(const std::string& /*key*/) { throw std::runtime_error("Keyboard unsupported"); }
	virtual void inputText(const std::string& /*text*/) { throw std::runtime_error("Text input unsupported"); }

	virtual cv::Size screenSize() = 0;
	int screenWidth() { return screenSize().width; }
	int screenHeight() { return screenSize().height; }
};

} // namespace ase
