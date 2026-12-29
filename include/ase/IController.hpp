#pragma once

#include <optional>
#include <string>
#include <stdexcept>

#include <opencv2/core.hpp>

namespace ase
{

enum class ClickKind { Single, Double, Long };

class IController
{
public:
	virtual ~IController() = default;

	virtual std::string backendName() const = 0;
	virtual bool isConnected() const = 0;

	virtual cv::Mat captureScreen() = 0;
	// Input methods must throw on disconnect, unsupported input or dispatch failure.
	// Touch-only devices and replay have no hover events. Background windows use
	// their own last input position, never the desktop pointer.
	virtual std::optional<cv::Point> pointerOrigin(std::optional<cv::Point>) { return std::nullopt; }
	virtual void movePointer(cv::Point) { throw std::runtime_error("Pointer motion unsupported"); }
	virtual void click(int x, int y) = 0;
	virtual void doubleClick(int x, int y) = 0;
	virtual void longClick(int x, int y, int durationMs = 1000) = 0;
	// Empty area means a free point. Mock and replay devices use exact coordinates.
	virtual void clickAt(cv::Point p, cv::Rect /*area*/, ClickKind kind, int durationMs)
	{
		if (kind == ClickKind::Double) doubleClick(p.x, p.y);
		else if (kind == ClickKind::Long) longClick(p.x, p.y, durationMs);
		else click(p.x, p.y);
	}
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
