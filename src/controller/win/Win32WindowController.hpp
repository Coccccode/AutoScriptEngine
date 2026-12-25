#pragma once

#ifdef _WIN32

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
	void click(int x, int y) override;
	void doubleClick(int x, int y) override;
	void longClick(int x, int y, int durationMs = 1000) override;
	void swipe(int x1, int y1, int x2, int y2, int durationMs = 300) override;
	void drag(int x1, int y1, int x2, int y2, int durationMs = 500) override;
	cv::Size screenSize() override;

	static std::vector<WindowInfo> listWindows(const std::string& targetChildClass = "");

private:
	void resolveWindows();
	cv::Mat captureByGdi(HWND target) const;
	cv::Mat cropToChild(const cv::Mat& topImage) const;

	InstanceConfig m_config;
	HWND m_topHwnd = nullptr;
	HWND m_targetHwnd = nullptr;
	bool m_useWgc = true;
	std::unique_ptr<WindowsGraphicsCapture> m_wgc;
};

} // namespace ase

#endif // _WIN32
