#pragma once

#ifdef _WIN32

#include <cstdint>
#include <memory>
#include <string>
#include <vector>
#include <windows.h>

#include "ase/ControllerFactory.hpp"
#include "ase/IController.hpp"
#include "ase/Types.hpp"

namespace ase
{

class WindowsGraphicsCapture;

class Win32WindowController : public IController
{
public:
	explicit Win32WindowController(const InstanceConfig& config);
	~Win32WindowController() override;

	std::string backendName() const override;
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

	// Enables/disables stealth background rendering (WS_EX_LAYERED alpha=1 + HWND_BOTTOM)
	// so DWM/WGC continues compositing while the window stays visually hidden behind other windows.
	bool setStealthBackground(bool enable);
	bool isStealthBackground() const { return m_stealthEnabled; }

	static bool setWindowStealthBackground(std::uint64_t hwnd, bool enable);
	static std::vector<WindowInfo> listWindows(const std::string& targetChildClass = "");

private:
	void resolveWindows();
	void dispatchWindowMessage(UINT msg, WPARAM wParam, LPARAM lParam) const;
	void sendMouseInputAtClient(int x, int y, DWORD mouseFlags) const;
	cv::Mat captureByGdi(HWND target) const;
	cv::Mat cropToChild(const cv::Mat& topImage) const;

	InstanceConfig m_config;
	HWND m_topHwnd = nullptr;
	HWND m_targetHwnd = nullptr;
	bool m_useWgc = true;
	bool m_stealthEnabled = false;
	std::unique_ptr<WindowsGraphicsCapture> m_wgc;
};

} // namespace ase

#endif // _WIN32
