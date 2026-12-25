#ifdef _WIN32

#include "Win32WindowController.hpp"
#include "WindowsGraphicsCapture.hpp"

#include <chrono>
#include <thread>

#include <opencv2/imgproc.hpp>

#include "ase/Random.hpp"

namespace ase
{

namespace
{
std::wstring utf8ToWide(const std::string& text)
{
	if (text.empty()) return {};
	int len = MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, nullptr, 0);
	if (len <= 0) return {};
	std::wstring wide(static_cast<std::size_t>(len - 1), L'\0');
	MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, wide.data(), len);
	return wide;
}

std::string wideToUtf8(const std::wstring& wide)
{
	if (wide.empty()) return {};
	int len = WideCharToMultiByte(CP_UTF8, 0, wide.c_str(), -1, nullptr, 0, nullptr, nullptr);
	if (len <= 0) return {};
	std::string out(static_cast<std::size_t>(len - 1), '\0');
	WideCharToMultiByte(CP_UTF8, 0, wide.c_str(), -1, out.data(), len, nullptr, nullptr);
	return out;
}

std::wstring getWindowTitleW(HWND hwnd)
{
	int len = GetWindowTextLengthW(hwnd);
	if (len <= 0) return {};
	std::wstring buf(static_cast<std::size_t>(len + 1), L'\0');
	GetWindowTextW(hwnd, buf.data(), len + 1);
	buf.resize(static_cast<std::size_t>(len));
	return buf;
}

std::wstring getWindowClassW(HWND hwnd)
{
	wchar_t buf[256] = { 0 };
	int len = GetClassNameW(hwnd, buf, 256);
	return len > 0 ? std::wstring(buf, static_cast<std::size_t>(len)) : std::wstring{};
}

HWND findDescendant(HWND parent, const std::wstring& target)
{
	if (!parent || target.empty()) return nullptr;
	HWND child = FindWindowExW(parent, nullptr, nullptr, nullptr);
	while (child != nullptr)
	{
		if (HWND nested = findDescendant(child, target))
		{
			return nested;
		}
		if (getWindowTitleW(child) == target || _wcsicmp(getWindowClassW(child).c_str(), target.c_str()) == 0)
		{
			return child;
		}
		child = FindWindowExW(parent, child, nullptr, nullptr);
	}
	return nullptr;
}

struct EnumSearch
{
	std::wstring title;
	HWND found = nullptr;
};

BOOL CALLBACK enumFindTitleProc(HWND hwnd, LPARAM lParam)
{
	auto* search = reinterpret_cast<EnumSearch*>(lParam);
	if (!IsWindowVisible(hwnd)) return TRUE;
	if (getWindowTitleW(hwnd) == search->title)
	{
		search->found = hwnd;
		return FALSE;
	}
	return TRUE;
}
} // namespace

Win32WindowController::Win32WindowController(const InstanceConfig& config)
	: m_config(config)
	, m_useWgc(config.captureBackend != "gdi")
{
	resolveWindows();
	if (m_useWgc)
	{
		m_wgc = std::make_unique<WindowsGraphicsCapture>();
		if (!m_wgc->isAvailable())
		{
			m_wgc.reset();
			m_useWgc = false;
		}
	}
}

Win32WindowController::~Win32WindowController() = default;

void Win32WindowController::resolveWindows()
{
	if (m_config.windowHandle != 0)
	{
		HWND candidate = reinterpret_cast<HWND>(static_cast<uintptr_t>(m_config.windowHandle));
		if (IsWindow(candidate))
		{
			m_topHwnd = candidate;
		}
	}

	if (!m_topHwnd && !m_config.windowTitle.empty())
	{
		EnumSearch search{ utf8ToWide(m_config.windowTitle), nullptr };
		EnumWindows(enumFindTitleProc, reinterpret_cast<LPARAM>(&search));
		m_topHwnd = search.found;
	}

	m_targetHwnd = m_topHwnd;
	if (m_config.targetWindowHandle != 0)
	{
		HWND candidate = reinterpret_cast<HWND>(static_cast<uintptr_t>(m_config.targetWindowHandle));
		if (IsWindow(candidate))
		{
			m_targetHwnd = candidate;
		}
	}
	else if (m_topHwnd && !m_config.targetWindowClass.empty())
	{
		if (HWND child = findDescendant(m_topHwnd, utf8ToWide(m_config.targetWindowClass)))
		{
			m_targetHwnd = child;
		}
	}
}

std::string Win32WindowController::backendName() const
{
	return m_useWgc ? "wgc" : "gdi";
}

bool Win32WindowController::isConnected() const
{
	return m_targetHwnd != nullptr && IsWindow(m_targetHwnd);
}

cv::Mat Win32WindowController::cropToChild(const cv::Mat& topImage) const
{
	if (topImage.empty() || !m_topHwnd || !m_targetHwnd || m_topHwnd == m_targetHwnd)
	{
		return topImage;
	}

	RECT topRect{};
	RECT childRect{};
	if (!GetWindowRect(m_topHwnd, &topRect) || !GetWindowRect(m_targetHwnd, &childRect))
	{
		return topImage;
	}

	const int topW = topRect.right - topRect.left;
	const int topH = topRect.bottom - topRect.top;
	if (topW <= 0 || topH <= 0) return topImage;

	const double scaleX = static_cast<double>(topImage.cols) / static_cast<double>(topW);
	const double scaleY = static_cast<double>(topImage.rows) / static_cast<double>(topH);

	const cv::Rect roi(
		static_cast<int>((childRect.left - topRect.left) * scaleX),
		static_cast<int>((childRect.top - topRect.top) * scaleY),
		static_cast<int>((childRect.right - childRect.left) * scaleX),
		static_cast<int>((childRect.bottom - childRect.top) * scaleY));
	const cv::Rect clipped = roi & cv::Rect(0, 0, topImage.cols, topImage.rows);
	if (clipped.width <= 0 || clipped.height <= 0)
	{
		return topImage;
	}
	return topImage(clipped).clone();
}

cv::Mat Win32WindowController::captureByGdi(HWND target) const
{
	if (!target || !IsWindow(target)) return {};

	RECT rc{};
	if (!GetWindowRect(target, &rc)) return {};
	const int w = rc.right - rc.left;
	const int h = rc.bottom - rc.top;
	if (w <= 0 || h <= 0) return {};

	HDC hdcWindow = GetDC(target);
	HDC hdcMem = CreateCompatibleDC(hdcWindow);
	HBITMAP hBmp = CreateCompatibleBitmap(hdcWindow, w, h);
	HGDIOBJ hOld = SelectObject(hdcMem, hBmp);

	BOOL ok = PrintWindow(target, hdcMem, PW_RENDERFULLCONTENT);
	if (!ok)
	{
		HDC hdcScreen = GetDC(nullptr);
		BitBlt(hdcMem, 0, 0, w, h, hdcScreen, rc.left, rc.top, SRCCOPY | CAPTUREBLT);
		ReleaseDC(nullptr, hdcScreen);
	}

	cv::Mat bgra(h, w, CV_8UC4);
	BITMAPINFOHEADER bi{};
	bi.biSize = sizeof(bi);
	bi.biWidth = w;
	bi.biHeight = -h;
	bi.biPlanes = 1;
	bi.biBitCount = 32;
	bi.biCompression = BI_RGB;
	GetDIBits(hdcMem, hBmp, 0, static_cast<UINT>(h), bgra.data, reinterpret_cast<BITMAPINFO*>(&bi), DIB_RGB_COLORS);

	SelectObject(hdcMem, hOld);
	DeleteObject(hBmp);
	DeleteDC(hdcMem);
	ReleaseDC(target, hdcWindow);

	cv::Mat bgr;
	cv::cvtColor(bgra, bgr, cv::COLOR_BGRA2BGR);
	return bgr;
}

cv::Mat Win32WindowController::captureScreen()
{
	if (!isConnected())
	{
		resolveWindows();
		if (!isConnected()) return {};
	}

	if (m_useWgc && m_wgc)
	{
		cv::Mat frame = m_wgc->capture(m_topHwnd);
		if (!frame.empty())
		{
			return cropToChild(frame);
		}
		if (m_targetHwnd != m_topHwnd)
		{
			frame = m_wgc->capture(m_targetHwnd);
			if (!frame.empty())
			{
				return frame;
			}
		}
	}

	return captureByGdi(m_targetHwnd);
}

void Win32WindowController::click(int x, int y)
{
	if (!isConnected()) return;
	const int cx = x + Random::rangeInt(-4, 4);
	const int cy = y + Random::rangeInt(-4, 4);

	SendMessageW(m_targetHwnd, WM_LBUTTONDOWN, MK_LBUTTON, MAKELPARAM(cx, cy));
	std::this_thread::sleep_for(std::chrono::milliseconds(Random::rangeInt(30, 80)));
	SendMessageW(m_targetHwnd, WM_LBUTTONUP, 0, MAKELPARAM(cx, cy));
	std::this_thread::sleep_for(std::chrono::milliseconds(Random::rangeInt(50, 140)));
}

void Win32WindowController::doubleClick(int x, int y)
{
	click(x, y);
	std::this_thread::sleep_for(std::chrono::milliseconds(Random::rangeInt(80, 180)));
	click(x, y);
}

void Win32WindowController::longClick(int x, int y, int durationMs)
{
	if (!isConnected()) return;
	const int cx = x + Random::rangeInt(-4, 4);
	const int cy = y + Random::rangeInt(-4, 4);
	const int dur = std::max(100, durationMs + Random::rangeInt(-80, 80));

	SendMessageW(m_targetHwnd, WM_LBUTTONDOWN, MK_LBUTTON, MAKELPARAM(cx, cy));
	std::this_thread::sleep_for(std::chrono::milliseconds(dur));
	SendMessageW(m_targetHwnd, WM_LBUTTONUP, 0, MAKELPARAM(cx, cy));
	std::this_thread::sleep_for(std::chrono::milliseconds(Random::rangeInt(50, 140)));
}

void Win32WindowController::swipe(int x1, int y1, int x2, int y2, int durationMs)
{
	if (!isConnected()) return;
	constexpr int steps = 24;
	const int stepDelay = std::max(8, durationMs / steps);
	const double dx = static_cast<double>(x2 - x1) / steps;
	const double dy = static_cast<double>(y2 - y1) / steps;

	SendMessageW(m_targetHwnd, WM_LBUTTONDOWN, MK_LBUTTON, MAKELPARAM(x1, y1));
	std::this_thread::sleep_for(std::chrono::milliseconds(stepDelay));
	for (int i = 1; i <= steps; ++i)
	{
		const int cx = static_cast<int>(x1 + dx * i);
		const int cy = static_cast<int>(y1 + dy * i);
		SendMessageW(m_targetHwnd, WM_MOUSEMOVE, MK_LBUTTON, MAKELPARAM(cx, cy));
		std::this_thread::sleep_for(std::chrono::milliseconds(stepDelay));
	}
	SendMessageW(m_targetHwnd, WM_LBUTTONUP, 0, MAKELPARAM(x2, y2));
	std::this_thread::sleep_for(std::chrono::milliseconds(Random::rangeInt(50, 140)));
}

void Win32WindowController::drag(int x1, int y1, int x2, int y2, int durationMs)
{
	swipe(x1, y1, x2, y2, durationMs);
}

cv::Size Win32WindowController::screenSize()
{
	if (!isConnected()) return { 0, 0 };
	RECT rc{};
	if (GetClientRect(m_targetHwnd, &rc) && rc.right > rc.left && rc.bottom > rc.top)
	{
		return { rc.right - rc.left, rc.bottom - rc.top };
	}
	cv::Mat frame = captureScreen();
	return frame.empty() ? cv::Size(0, 0) : frame.size();
}

std::vector<WindowInfo> Win32WindowController::listWindows(const std::string& targetChildClass)
{
	struct CollectCtx
	{
		std::wstring childFilter;
		std::vector<WindowInfo> rows;
	};
	CollectCtx ctx{ utf8ToWide(targetChildClass), {} };

	auto cb = [](HWND hwnd, LPARAM lParam) -> BOOL {
		auto* c = reinterpret_cast<CollectCtx*>(lParam);
		if (!IsWindowVisible(hwnd)) return TRUE;
		const std::wstring title = getWindowTitleW(hwnd);
		if (title.empty()) return TRUE;

		HWND target = hwnd;
		std::wstring targetCls;
		if (!c->childFilter.empty())
		{
			target = findDescendant(hwnd, c->childFilter);
			if (!target) return TRUE;
			targetCls = getWindowClassW(target);
		}

		WindowInfo info;
		info.handle = static_cast<std::uint64_t>(reinterpret_cast<uintptr_t>(hwnd));
		info.targetHandle = static_cast<std::uint64_t>(reinterpret_cast<uintptr_t>(target));
		info.title = wideToUtf8(title);
		info.className = wideToUtf8(getWindowClassW(hwnd));
		info.targetClass = wideToUtf8(targetCls);
		c->rows.push_back(std::move(info));
		return TRUE;
	};

	EnumWindows(cb, reinterpret_cast<LPARAM>(&ctx));
	return ctx.rows;
}

} // namespace ase

#endif // _WIN32
