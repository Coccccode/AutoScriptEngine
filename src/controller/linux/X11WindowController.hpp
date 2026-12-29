#pragma once

#if defined(__linux__) && defined(ASE_HAS_X11)

#include <mutex>
#include <string>
#include <vector>

#include "ase/ControllerFactory.hpp"
#include "ase/IController.hpp"
#include "ase/Types.hpp"

typedef struct _XDisplay Display;
typedef unsigned long Window;

namespace ase
{

class X11WindowController : public IController
{
public:
	explicit X11WindowController(const InstanceConfig& config);
	~X11WindowController() override;

	X11WindowController(const X11WindowController&) = delete;
	X11WindowController& operator=(const X11WindowController&) = delete;

	std::string backendName() const override { return "x11"; }
	bool isConnected() const override;

	cv::Mat captureScreen() override;
	std::optional<cv::Point> pointerOrigin(std::optional<cv::Point> previous) override;
	void movePointer(cv::Point p) override;
	void click(int x, int y) override;
	void doubleClick(int x, int y) override;
	void longClick(int x, int y, int durationMs = 1000) override;
	void swipe(int x1, int y1, int x2, int y2, int durationMs = 300) override;
	void drag(int x1, int y1, int x2, int y2, int durationMs = 500) override;
	void keyPress(const std::string& key) override;
	void inputText(const std::string& text) override;
	cv::Size screenSize() override;

	static std::vector<WindowInfo> listWindows();

private:
	bool resolveWindowLocked();
	bool clientToRootLocked(int x, int y, int& rootX, int& rootY) const;
	bool useBackgroundSendEventLocked() const;
	void sendButtonEventLocked(int x, int y, int rx, int ry, bool press) const;
	void sendMotionEventLocked(int x, int y, int rx, int ry, unsigned int stateMask) const;
	void sendKeyEventLocked(unsigned int keycode, unsigned int stateMask, bool press) const;

	InstanceConfig m_config;
	mutable std::mutex m_mutex;
	Display* m_display = nullptr;
	Window m_window = 0;
	bool m_compositeRedirected = false;
};

} // namespace ase

#endif // __linux__ && ASE_HAS_X11
