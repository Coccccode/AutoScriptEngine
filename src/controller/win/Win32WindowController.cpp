#ifdef _WIN32

#include "Win32WindowController.hpp"
#include "WindowsGraphicsCapture.hpp"

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <mutex>
#include <thread>
#include <unordered_map>

#include <opencv2/imgproc.hpp>

#include "ase/Logger.hpp"
#include "ase/Random.hpp"

namespace ase
{

namespace
{
struct StealthWindowState
{
	LONG_PTR origExStyle = 0;
	bool hadLayered = false;
	COLORREF origColorKey = 0;
	BYTE origAlpha = 255;
	DWORD origFlags = LWA_ALPHA;
};

std::mutex& stealthMutex()
{
	static std::mutex mtx;
	return mtx;
}

std::unordered_map<std::uint64_t, StealthWindowState>& stealthStates()
{
	static std::unordered_map<std::uint64_t, StealthWindowState> states;
	return states;
}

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

std::string toLowerTrim(const std::string& s)
{
	std::size_t start = 0;
	while (start < s.size() && std::isspace(static_cast<unsigned char>(s[start])))
	{
		++start;
	}
	std::size_t end = s.size();
	while (end > start && std::isspace(static_cast<unsigned char>(s[end - 1])))
	{
		--end;
	}
	std::string out;
	out.reserve(end - start);
	for (std::size_t i = start; i < end; ++i)
	{
		out.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(s[i]))));
	}
	return out;
}

WORD resolveWin32VirtualKey(const std::string& rawKey)
{
	const std::string key = toLowerTrim(rawKey);
	if (key.empty()) return 0;

	if (key == "enter" || key == "return") return VK_RETURN;
	if (key == "esc" || key == "escape") return VK_ESCAPE;
	if (key == "tab") return VK_TAB;
	if (key == "space") return VK_SPACE;
	if (key == "backspace" || key == "back") return VK_BACK;
	if (key == "delete" || key == "del") return VK_DELETE;
	if (key == "insert" || key == "ins") return VK_INSERT;
	if (key == "home") return VK_HOME;
	if (key == "end") return VK_END;
	if (key == "pageup" || key == "page_up" || key == "pgup") return VK_PRIOR;
	if (key == "pagedown" || key == "page_down" || key == "pgdn") return VK_NEXT;
	if (key == "up") return VK_UP;
	if (key == "down") return VK_DOWN;
	if (key == "left") return VK_LEFT;
	if (key == "right") return VK_RIGHT;
	if (key == "shift") return VK_SHIFT;
	if (key == "ctrl" || key == "control") return VK_CONTROL;
	if (key == "alt") return VK_MENU;

	if (key.size() >= 2 && key[0] == 'f')
	{
		const std::string numPart = key.substr(1);
		const bool allDigits = std::all_of(numPart.begin(), numPart.end(), [](unsigned char c) {
			return std::isdigit(c) != 0;
		});
		if (allDigits)
		{
			const int fn = std::atoi(numPart.c_str());
			if (fn >= 1 && fn <= 24)
			{
				return static_cast<WORD>(VK_F1 + (fn - 1));
			}
		}
	}

	if (key.size() == 1)
	{
		const unsigned char ch = static_cast<unsigned char>(key[0]);
		if (ch >= 'a' && ch <= 'z')
		{
			return static_cast<WORD>('A' + (ch - 'a'));
		}
		if (ch >= '0' && ch <= '9')
		{
			return static_cast<WORD>(ch);
		}
	}

	const bool allDigits = std::all_of(key.begin(), key.end(), [](unsigned char c) {
		return std::isdigit(c) != 0;
	});
	if (allDigits)
	{
		const int code = std::atoi(key.c_str());
		if (code >= 1 && code <= 254)
		{
			return static_cast<WORD>(code);
		}
	}

	return 0;
}

bool isExtendedVirtualKey(WORD vk)
{
	switch (vk)
	{
	case VK_INSERT:
	case VK_DELETE:
	case VK_HOME:
	case VK_END:
	case VK_PRIOR:
	case VK_NEXT:
	case VK_LEFT:
	case VK_UP:
	case VK_RIGHT:
	case VK_DOWN:
		return true;
	default:
		return false;
	}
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

Win32WindowController::~Win32WindowController()
{
	if (m_stealthEnabled && m_topHwnd)
	{
		setStealthBackground(false);
	}
}

bool Win32WindowController::setWindowStealthBackground(std::uint64_t hwndVal, bool enable)
{
	if (hwndVal == 0) return false;
	HWND hwnd = reinterpret_cast<HWND>(static_cast<uintptr_t>(hwndVal));
	if (!IsWindow(hwnd)) return false;

	std::lock_guard<std::mutex> lock(stealthMutex());
	auto& states = stealthStates();

	if (enable)
	{
		if (IsIconic(hwnd))
		{
			ShowWindow(hwnd, SW_SHOWNOACTIVATE);
		}

		auto it = states.find(hwndVal);
		if (it == states.end())
		{
			StealthWindowState state{};
			state.origExStyle = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
			state.hadLayered = (state.origExStyle & WS_EX_LAYERED) != 0;
			if (state.hadLayered)
			{
				COLORREF crKey = 0;
				BYTE alpha = 255;
				DWORD flags = 0;
				if (GetLayeredWindowAttributes(hwnd, &crKey, &alpha, &flags))
				{
					state.origColorKey = crKey;
					state.origAlpha = alpha;
					state.origFlags = flags;
				}
			}
			states.emplace(hwndVal, state);
		}

		const LONG_PTR currentEx = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
		if ((currentEx & WS_EX_LAYERED) == 0)
		{
			SetWindowLongPtrW(hwnd, GWL_EXSTYLE, currentEx | WS_EX_LAYERED);
		}
		SetLayeredWindowAttributes(hwnd, 0, 1, LWA_ALPHA);
		SetWindowPos(
			hwnd,
			HWND_BOTTOM,
			0,
			0,
			0,
			0,
			SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED);
		return true;
	}

	auto it = states.find(hwndVal);
	if (it != states.end())
	{
		const StealthWindowState state = it->second;
		states.erase(it);

		if (state.hadLayered)
		{
			SetWindowLongPtrW(hwnd, GWL_EXSTYLE, state.origExStyle);
			SetLayeredWindowAttributes(hwnd, state.origColorKey, state.origAlpha, state.origFlags);
		}
		else
		{
			SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA);
			SetWindowLongPtrW(hwnd, GWL_EXSTYLE, state.origExStyle);
		}
	}
	else
	{
		const LONG_PTR currentEx = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
		if ((currentEx & WS_EX_LAYERED) != 0)
		{
			SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA);
			SetWindowLongPtrW(hwnd, GWL_EXSTYLE, currentEx & ~static_cast<LONG_PTR>(WS_EX_LAYERED));
		}
	}

	SetWindowPos(
		hwnd,
		nullptr,
		0,
		0,
		0,
		0,
		SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED);
	return true;
}

bool Win32WindowController::setStealthBackground(bool enable)
{
	if (!m_topHwnd)
	{
		resolveWindows();
		if (!m_topHwnd) return false;
	}
	const std::uint64_t hwndVal = static_cast<std::uint64_t>(reinterpret_cast<uintptr_t>(m_topHwnd));
	const bool ok = setWindowStealthBackground(hwndVal, enable);
	if (ok)
	{
		m_stealthEnabled = enable;
	}
	return ok;
}

void Win32WindowController::resolveWindows()
{
	m_topHwnd = nullptr;
	m_targetHwnd = nullptr;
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
		m_targetHwnd = IsWindow(candidate) && m_topHwnd &&
			(candidate == m_topHwnd || IsChild(m_topHwnd, candidate)) ? candidate : nullptr;
	}
	else if (m_topHwnd && !m_config.targetWindowClass.empty())
	{
		m_targetHwnd = findDescendant(m_topHwnd, utf8ToWide(m_config.targetWindowClass));
	}
}

void Win32WindowController::dispatchWindowMessage(UINT msg, WPARAM wParam, LPARAM lParam) const
{
	if (m_config.inputMode == "post_message")
	{
		if (!PostMessageW(m_targetHwnd, msg, wParam, lParam))
			throw std::runtime_error("PostMessage failed");
	}
	else
	{
		if (!SendMessageTimeoutW(m_targetHwnd, msg, wParam, lParam, SMTO_ABORTIFHUNG | SMTO_ERRORONEXIT, 2000, nullptr))
			throw std::runtime_error("Window message failed or timed out");
	}
}

void Win32WindowController::sendMouseInputAtClient(int x, int y, DWORD mouseFlags) const
{
	POINT pt{ x, y };
	if (!ClientToScreen(m_targetHwnd, &pt))
	{
		throw std::runtime_error("Cannot resolve window coordinates");
	}

	int vLeft = GetSystemMetrics(SM_XVIRTUALSCREEN);
	int vTop = GetSystemMetrics(SM_YVIRTUALSCREEN);
	int vWidth = GetSystemMetrics(SM_CXVIRTUALSCREEN);
	int vHeight = GetSystemMetrics(SM_CYVIRTUALSCREEN);
	if (vWidth <= 1 || vHeight <= 1)
	{
		vLeft = 0;
		vTop = 0;
		vWidth = std::max(2, GetSystemMetrics(SM_CXSCREEN));
		vHeight = std::max(2, GetSystemMetrics(SM_CYSCREEN));
	}

	const LONG absX = static_cast<LONG>(std::lround(
		(static_cast<double>(pt.x - vLeft) * 65535.0) / static_cast<double>(vWidth - 1)));
	const LONG absY = static_cast<LONG>(std::lround(
		(static_cast<double>(pt.y - vTop) * 65535.0) / static_cast<double>(vHeight - 1)));

	INPUT input{};
	input.type = INPUT_MOUSE;
	input.mi.dx = absX;
	input.mi.dy = absY;
	input.mi.dwFlags = MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK | MOUSEEVENTF_MOVE | mouseFlags;
	if (SendInput(1, &input, sizeof(INPUT)) != 1) throw std::runtime_error("SendInput failed");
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

	// Auto-restore minimized window without stealing foreground focus so DWM resumes rendering
	if (m_topHwnd && IsIconic(m_topHwnd))
	{
		ShowWindow(m_topHwnd, SW_SHOWNOACTIVATE);
		SetWindowPos(m_topHwnd, HWND_BOTTOM, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
		std::this_thread::sleep_for(std::chrono::milliseconds(30));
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

std::optional<cv::Point> Win32WindowController::pointerOrigin(std::optional<cv::Point> previous)
{
	if (m_config.inputMode != "send_input") return previous;
	POINT point{};
	if (!GetCursorPos(&point) || !ScreenToClient(m_targetHwnd, &point)) return std::nullopt;
	return cv::Point(point.x, point.y);
}

void Win32WindowController::movePointer(cv::Point p)
{
	if (!isConnected()) throw std::runtime_error("Window disconnected");
	if (m_config.inputMode == "send_input") sendMouseInputAtClient(p.x, p.y, 0);
	else dispatchWindowMessage(WM_MOUSEMOVE, 0, MAKELPARAM(p.x, p.y));
}

void Win32WindowController::click(int x, int y)
{
	if (!isConnected()) throw std::runtime_error("Window disconnected");
	const int cx = x;
	const int cy = y;
	const int holdMs = m_config.humanizeInput ? m_config.humanization.holdMs.sample() : 30;

	if (m_config.inputMode == "send_input")
	{
		sendMouseInputAtClient(cx, cy, MOUSEEVENTF_LEFTDOWN);
		std::this_thread::sleep_for(std::chrono::milliseconds(holdMs));
		sendMouseInputAtClient(cx, cy, MOUSEEVENTF_LEFTUP);
	}
	else
	{
		dispatchWindowMessage(WM_ACTIVATE, MAKEWPARAM(WA_ACTIVE, 0), 0);
		dispatchWindowMessage(WM_LBUTTONDOWN, MK_LBUTTON, MAKELPARAM(cx, cy));
		std::this_thread::sleep_for(std::chrono::milliseconds(holdMs));
		dispatchWindowMessage(WM_LBUTTONUP, 0, MAKELPARAM(cx, cy));
	}
	if (!m_config.humanizeInput) std::this_thread::sleep_for(std::chrono::milliseconds(40));
}

void Win32WindowController::doubleClick(int x, int y)
{
	click(x, y);
	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? m_config.humanization.doubleGapMs.sample() : 100));
	click(x, y);
}

void Win32WindowController::longClick(int x, int y, int durationMs)
{
	if (!isConnected()) throw std::runtime_error("Window disconnected");
	const int cx = x;
	const int cy = y;
	const int dur = std::max(100, durationMs);

	if (m_config.inputMode == "send_input")
	{
		sendMouseInputAtClient(cx, cy, MOUSEEVENTF_LEFTDOWN);
		std::this_thread::sleep_for(std::chrono::milliseconds(dur));
		sendMouseInputAtClient(cx, cy, MOUSEEVENTF_LEFTUP);
	}
	else
	{
		dispatchWindowMessage(WM_ACTIVATE, MAKEWPARAM(WA_ACTIVE, 0), 0);
		dispatchWindowMessage(WM_LBUTTONDOWN, MK_LBUTTON, MAKELPARAM(cx, cy));
		std::this_thread::sleep_for(std::chrono::milliseconds(dur));
		dispatchWindowMessage(WM_LBUTTONUP, 0, MAKELPARAM(cx, cy));
	}
	if (!m_config.humanizeInput) std::this_thread::sleep_for(std::chrono::milliseconds(40));
}

void Win32WindowController::swipe(int x1, int y1, int x2, int y2, int durationMs)
{
	if (!isConnected()) throw std::runtime_error("Window disconnected");
	const int steps = std::clamp(durationMs / 10, 4, 48);
	const auto plan = planSwipe({x1, y1}, {x2, y2}, screenSize(), steps,
		m_config.humanizeInput ? &m_config.humanization : nullptr);
	const auto& path = plan.path;

	if (m_config.inputMode == "send_input")
	{
		sendMouseInputAtClient(path.front().x, path.front().y, MOUSEEVENTF_LEFTDOWN);
		const auto start = std::chrono::steady_clock::now();
		for (std::size_t i = 1; i < path.size(); ++i)
		{
			std::this_thread::sleep_until(start + plan.offset(i, std::max(steps, durationMs)));
			sendMouseInputAtClient(path[i].x, path[i].y, 0);
		}
		sendMouseInputAtClient(path.back().x, path.back().y, MOUSEEVENTF_LEFTUP);
	}
	else
	{
		dispatchWindowMessage(WM_ACTIVATE, MAKEWPARAM(WA_ACTIVE, 0), 0);
		dispatchWindowMessage(WM_LBUTTONDOWN, MK_LBUTTON, MAKELPARAM(path.front().x, path.front().y));
		const auto start = std::chrono::steady_clock::now();
		for (std::size_t i = 1; i < path.size(); ++i)
		{
			std::this_thread::sleep_until(start + plan.offset(i, std::max(steps, durationMs)));
			dispatchWindowMessage(WM_MOUSEMOVE, MK_LBUTTON, MAKELPARAM(path[i].x, path[i].y));
		}
		dispatchWindowMessage(WM_LBUTTONUP, 0, MAKELPARAM(path.back().x, path.back().y));
	}
	if (!m_config.humanizeInput) std::this_thread::sleep_for(std::chrono::milliseconds(40));
}

void Win32WindowController::drag(int x1, int y1, int x2, int y2, int durationMs)
{
	swipe(x1, y1, x2, y2, durationMs);
}

void Win32WindowController::keyPress(const std::string& key)
{
	if (!isConnected()) throw std::runtime_error("Window disconnected");
	if (toLowerTrim(key) == "ctrl+a")
	{
		if (m_config.inputMode != "send_input")
		{
			dispatchWindowMessage(EM_SETSEL, 0, -1);
			return;
		}
		INPUT keys[4]{};
		for (auto& k : keys) k.type = INPUT_KEYBOARD;
		keys[0].ki.wVk = keys[3].ki.wVk = VK_CONTROL;
		keys[1].ki.wVk = keys[2].ki.wVk = 'A';
		keys[2].ki.dwFlags = keys[3].ki.dwFlags = KEYEVENTF_KEYUP;
		if (SendInput(4, keys, sizeof(INPUT)) != 4) throw std::runtime_error("Select all failed");
		return;
	}
	const WORD vk = resolveWin32VirtualKey(key);
	if (vk == 0)
	{
		throw std::invalid_argument("Unsupported Win32 key: " + key);
	}

	const int holdMs = m_config.humanizeInput ? Random::rangeInt(25, 65) : 25;
	if (m_config.inputMode == "send_input")
	{
		INPUT down{};
		down.type = INPUT_KEYBOARD;
		down.ki.wVk = vk;
		if (SendInput(1, &down, sizeof(INPUT)) != 1) throw std::runtime_error("SendInput failed");

		std::this_thread::sleep_for(std::chrono::milliseconds(holdMs));

		INPUT up{};
		up.type = INPUT_KEYBOARD;
		up.ki.wVk = vk;
		up.ki.dwFlags = KEYEVENTF_KEYUP;
		if (SendInput(1, &up, sizeof(INPUT)) != 1) throw std::runtime_error("SendInput failed");
	}
	else
	{
		const UINT scan = MapVirtualKeyW(vk, MAPVK_VK_TO_VSC);
		const UINT extBit = isExtendedVirtualKey(vk) ? (1u << 24) : 0u;
		const LPARAM downLp = static_cast<LPARAM>(1u | (scan << 16) | extBit);
		const LPARAM upLp = static_cast<LPARAM>(1u | (scan << 16) | extBit | (1u << 30) | (1u << 31));

		dispatchWindowMessage(WM_ACTIVATE, MAKEWPARAM(WA_ACTIVE, 0), 0);
		dispatchWindowMessage(WM_KEYDOWN, static_cast<WPARAM>(vk), downLp);
		std::this_thread::sleep_for(std::chrono::milliseconds(holdMs));
		dispatchWindowMessage(WM_KEYUP, static_cast<WPARAM>(vk), upLp);
	}
	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? Random::rangeInt(30, 90) : 30));
}

void Win32WindowController::inputText(const std::string& text)
{
	if (text.empty()) return;
	if (!isConnected()) throw std::runtime_error("Window disconnected");
	const std::wstring wide = utf8ToWide(text);
	if (wide.empty()) throw std::runtime_error("Invalid text encoding");

	if (m_config.inputMode == "send_input")
	{
		for (wchar_t ch : wide)
		{
			INPUT inputs[2]{};
			inputs[0].type = INPUT_KEYBOARD;
			inputs[0].ki.wVk = 0;
			inputs[0].ki.wScan = static_cast<WORD>(ch);
			inputs[0].ki.dwFlags = KEYEVENTF_UNICODE;

			inputs[1].type = INPUT_KEYBOARD;
			inputs[1].ki.wVk = 0;
			inputs[1].ki.wScan = static_cast<WORD>(ch);
			inputs[1].ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP;

			if (SendInput(2, inputs, sizeof(INPUT)) != 2) throw std::runtime_error("SendInput failed");
			std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? m_config.humanization.typingMs.sample() : 5));
		}
	}
	else
	{
		dispatchWindowMessage(WM_ACTIVATE, MAKEWPARAM(WA_ACTIVE, 0), 0);
		for (wchar_t ch : wide)
		{
			dispatchWindowMessage(WM_CHAR, static_cast<WPARAM>(ch), 1);
			std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? m_config.humanization.typingMs.sample() : 5));
		}
	}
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
