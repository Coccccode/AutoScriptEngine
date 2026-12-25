#pragma once

#ifdef _WIN32

#include <memory>
#include <windows.h>

#include <opencv2/core.hpp>

namespace ase
{

class WindowsGraphicsCapture
{
public:
	WindowsGraphicsCapture();
	~WindowsGraphicsCapture();

	WindowsGraphicsCapture(const WindowsGraphicsCapture&) = delete;
	WindowsGraphicsCapture& operator=(const WindowsGraphicsCapture&) = delete;

	bool isAvailable() const;
	cv::Mat capture(HWND hwnd);

private:
	struct Impl;
	std::unique_ptr<Impl> m_impl;
};

} // namespace ase

#endif // _WIN32
