#if defined(__linux__) && defined(ASE_HAS_X11)

#include "X11WindowController.hpp"

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cstring>
#include <thread>

#include <X11/Xatom.h>
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <X11/extensions/XTest.h>
#include <X11/keysym.h>

#include "ase/Logger.hpp"
#include "ase/Random.hpp"

namespace ase
{

namespace
{
std::string getWindowTitle(Display* dpy, Window win)
{
	Atom netWmName = XInternAtom(dpy, "_NET_WM_NAME", False);
	Atom utf8Type = XInternAtom(dpy, "UTF8_STRING", False);
	Atom actualType = None;
	int actualFormat = 0;
	unsigned long nitems = 0;
	unsigned long bytesAfter = 0;
	unsigned char* prop = nullptr;

	if (XGetWindowProperty(dpy, win, netWmName, 0, 1024, False, utf8Type,
			&actualType, &actualFormat, &nitems, &bytesAfter, &prop) == Success && prop)
	{
		std::string title(reinterpret_cast<char*>(prop), nitems);
		XFree(prop);
		if (!title.empty()) return title;
	}

	char* wmName = nullptr;
	if (XFetchName(dpy, win, &wmName) && wmName)
	{
		std::string title(wmName);
		XFree(wmName);
		return title;
	}
	return {};
}

std::string getWindowClass(Display* dpy, Window win)
{
	XClassHint hint{};
	if (XGetClassHint(dpy, win, &hint))
	{
		std::string cls = hint.res_class ? hint.res_class : (hint.res_name ? hint.res_name : "");
		if (hint.res_name) XFree(hint.res_name);
		if (hint.res_class) XFree(hint.res_class);
		return cls;
	}
	return {};
}

std::vector<Window> queryClientWindows(Display* dpy)
{
	std::vector<Window> result;
	Window root = DefaultRootWindow(dpy);
	Atom clientList = XInternAtom(dpy, "_NET_CLIENT_LIST", False);
	Atom actualType = None;
	int actualFormat = 0;
	unsigned long nitems = 0;
	unsigned long bytesAfter = 0;
	unsigned char* data = nullptr;

	if (XGetWindowProperty(dpy, root, clientList, 0, 4096, False, XA_WINDOW,
			&actualType, &actualFormat, &nitems, &bytesAfter, &data) == Success && data)
	{
		auto* windows = reinterpret_cast<Window*>(data);
		result.assign(windows, windows + nitems);
		XFree(data);
		return result;
	}

	// Fallback: walk direct children of root window
	Window rootRet = 0;
	Window parentRet = 0;
	Window* children = nullptr;
	unsigned int nchildren = 0;
	if (XQueryTree(dpy, root, &rootRet, &parentRet, &children, &nchildren) && children)
	{
		result.assign(children, children + nchildren);
		XFree(children);
	}
	return result;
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

std::string mapX11KeysymName(const std::string& rawKey)
{
	const std::string key = toLowerTrim(rawKey);
	if (key.empty()) return {};

	if (key == "enter" || key == "return") return "Return";
	if (key == "esc" || key == "escape") return "Escape";
	if (key == "backspace" || key == "back") return "BackSpace";
	if (key == "tab") return "Tab";
	if (key == "space") return "space";
	if (key == "delete" || key == "del") return "Delete";
	if (key == "insert" || key == "ins") return "Insert";
	if (key == "home") return "Home";
	if (key == "end") return "End";
	if (key == "pageup" || key == "page_up" || key == "pgup") return "Page_Up";
	if (key == "pagedown" || key == "page_down" || key == "pgdn") return "Page_Down";
	if (key == "up") return "Up";
	if (key == "down") return "Down";
	if (key == "left") return "Left";
	if (key == "right") return "Right";
	if (key == "shift") return "Shift_L";
	if (key == "ctrl" || key == "control") return "Control_L";
	if (key == "alt") return "Alt_L";

	if (key.size() >= 2 && key[0] == 'f')
	{
		const std::string numPart = key.substr(1);
		const bool allDigits = std::all_of(numPart.begin(), numPart.end(), [](unsigned char c) {
			return std::isdigit(c) != 0;
		});
		if (allDigits)
		{
			return "F" + numPart;
		}
	}

	return rawKey;
}

bool asciiCharNeedsShift(char c)
{
	if (c >= 'A' && c <= 'Z') return true;
	static constexpr const char* kShiftedChars = "~!@#$%^&*()_+{}|:\"<>?";
	return std::strchr(kShiftedChars, c) != nullptr;
}
} // namespace

X11WindowController::X11WindowController(const InstanceConfig& config)
	: m_config(config)
{
	m_display = XOpenDisplay(nullptr);
	if (!m_display)
	{
		Logger::warn("x11", "Cannot open X11 display (DISPLAY may be unset or running headless/Wayland).");
		return;
	}
	resolveWindowLocked();
}

X11WindowController::~X11WindowController()
{
	std::lock_guard<std::mutex> lock(m_mutex);
	if (m_display)
	{
		XCloseDisplay(m_display);
		m_display = nullptr;
	}
}

bool X11WindowController::resolveWindowLocked()
{
	if (!m_display) return false;

	if (m_config.windowHandle != 0)
	{
		m_window = static_cast<Window>(m_config.windowHandle);
		return true;
	}

	if (m_config.windowTitle.empty() && m_config.targetWindowClass.empty())
	{
		m_window = DefaultRootWindow(m_display);
		return true;
	}

	const auto windows = queryClientWindows(m_display);
	for (Window w : windows)
	{
		const std::string title = getWindowTitle(m_display, w);
		const std::string cls = getWindowClass(m_display, w);
		const bool titleMatch = !m_config.windowTitle.empty() && title.find(m_config.windowTitle) != std::string::npos;
		const bool classMatch = !m_config.targetWindowClass.empty() && cls == m_config.targetWindowClass;
		if (titleMatch || classMatch)
		{
			m_window = w;
			return true;
		}
	}
	return false;
}

bool X11WindowController::isConnected() const
{
	std::lock_guard<std::mutex> lock(m_mutex);
	if (!m_display || m_window == 0) return false;
	XWindowAttributes attrs{};
	return XGetWindowAttributes(m_display, m_window, &attrs) != 0 && attrs.map_state == IsViewable;
}

bool X11WindowController::clientToRootLocked(int x, int y, int& rootX, int& rootY) const
{
	if (!m_display || m_window == 0) return false;
	Window child = 0;
	return XTranslateCoordinates(m_display, m_window, DefaultRootWindow(m_display), x, y, &rootX, &rootY, &child) != 0;
}

cv::Mat X11WindowController::captureScreen()
{
	std::lock_guard<std::mutex> lock(m_mutex);
	if (!m_display) return {};
	if (m_window == 0 && !resolveWindowLocked()) return {};

	XWindowAttributes attrs{};
	if (!XGetWindowAttributes(m_display, m_window, &attrs) || attrs.width <= 0 || attrs.height <= 0)
	{
		return {};
	}

	XImage* img = XGetImage(
		m_display,
		m_window,
		0,
		0,
		static_cast<unsigned int>(attrs.width),
		static_cast<unsigned int>(attrs.height),
		AllPlanes,
		ZPixmap);
	if (!img)
	{
		return {};
	}

	cv::Mat bgr(attrs.height, attrs.width, CV_8UC3);
	const int bpp = img->bits_per_pixel;
	if (bpp == 32)
	{
		for (int y = 0; y < attrs.height; ++y)
		{
			const unsigned char* src = reinterpret_cast<const unsigned char*>(img->data) + y * img->bytes_per_line;
			unsigned char* dst = bgr.ptr<unsigned char>(y);
			for (int x = 0; x < attrs.width; ++x)
			{
				dst[x * 3 + 0] = src[x * 4 + 0]; // B
				dst[x * 3 + 1] = src[x * 4 + 1]; // G
				dst[x * 3 + 2] = src[x * 4 + 2]; // R
			}
		}
	}
	else
	{
		for (int y = 0; y < attrs.height; ++y)
		{
			unsigned char* dst = bgr.ptr<unsigned char>(y);
			for (int x = 0; x < attrs.width; ++x)
			{
				unsigned long px = XGetPixel(img, x, y);
				dst[x * 3 + 0] = static_cast<unsigned char>(px & img->blue_mask);
				dst[x * 3 + 1] = static_cast<unsigned char>((px & img->green_mask) >> 8);
				dst[x * 3 + 2] = static_cast<unsigned char>((px & img->red_mask) >> 16);
			}
		}
	}

	XDestroyImage(img);
	return bgr;
}

void X11WindowController::click(int x, int y)
{
	int rx = 0, ry = 0;
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		const int cx = x + (m_config.humanizeInput ? Random::gaussianOffset(1.5, 4) : 0);
		const int cy = y + (m_config.humanizeInput ? Random::gaussianOffset(1.5, 4) : 0);
		if (!clientToRootLocked(cx, cy, rx, ry)) return;
		XTestFakeMotionEvent(m_display, -1, rx, ry, CurrentTime);
		XTestFakeButtonEvent(m_display, 1, True, CurrentTime);
		XFlush(m_display);
	}
	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? Random::rangeInt(30, 80) : 30));
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!m_display) return;
		XTestFakeButtonEvent(m_display, 1, False, CurrentTime);
		XFlush(m_display);
	}
	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? Random::rangeInt(50, 140) : 40));
}

void X11WindowController::doubleClick(int x, int y)
{
	click(x, y);
	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? Random::rangeInt(80, 180) : 100));
	click(x, y);
}

void X11WindowController::longClick(int x, int y, int durationMs)
{
	int rx = 0, ry = 0;
	const int dur = std::max(100, durationMs + (m_config.humanizeInput ? Random::rangeInt(-80, 80) : 0));
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		const int cx = x + (m_config.humanizeInput ? Random::gaussianOffset(1.5, 4) : 0);
		const int cy = y + (m_config.humanizeInput ? Random::gaussianOffset(1.5, 4) : 0);
		if (!clientToRootLocked(cx, cy, rx, ry)) return;
		XTestFakeMotionEvent(m_display, -1, rx, ry, CurrentTime);
		XTestFakeButtonEvent(m_display, 1, True, CurrentTime);
		XFlush(m_display);
	}
	std::this_thread::sleep_for(std::chrono::milliseconds(dur));
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!m_display) return;
		XTestFakeButtonEvent(m_display, 1, False, CurrentTime);
		XFlush(m_display);
	}
	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? Random::rangeInt(50, 140) : 40));
}

void X11WindowController::swipe(int x1, int y1, int x2, int y2, int durationMs)
{
	int rx1 = 0, ry1 = 0, rx2 = 0, ry2 = 0;
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!clientToRootLocked(x1, y1, rx1, ry1) || !clientToRootLocked(x2, y2, rx2, ry2))
		{
			return;
		}
	}

	constexpr int steps = 24;
	const int stepDelay = std::max(8, durationMs / steps);
	std::vector<cv::Point> path;
	if (m_config.humanizeInput)
	{
		path = Random::humanizedSwipePath(rx1, ry1, rx2, ry2, steps);
	}
	else
	{
		path.reserve(static_cast<std::size_t>(steps + 1));
		for (int i = 0; i <= steps; ++i)
		{
			const double t = static_cast<double>(i) / static_cast<double>(steps);
			path.emplace_back(
				static_cast<int>(rx1 + (rx2 - rx1) * t),
				static_cast<int>(ry1 + (ry2 - ry1) * t));
		}
	}

	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!m_display) return;
		XTestFakeMotionEvent(m_display, -1, path.front().x, path.front().y, CurrentTime);
		XTestFakeButtonEvent(m_display, 1, True, CurrentTime);
		XFlush(m_display);
	}

	for (std::size_t i = 1; i < path.size(); ++i)
	{
		std::this_thread::sleep_for(std::chrono::milliseconds(stepDelay));
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!m_display) return;
		XTestFakeMotionEvent(m_display, -1, path[i].x, path[i].y, CurrentTime);
		XFlush(m_display);
	}

	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!m_display) return;
		XTestFakeButtonEvent(m_display, 1, False, CurrentTime);
		XFlush(m_display);
	}
	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? Random::rangeInt(50, 140) : 40));
}

void X11WindowController::drag(int x1, int y1, int x2, int y2, int durationMs)
{
	swipe(x1, y1, x2, y2, durationMs);
}

void X11WindowController::keyPress(const std::string& key)
{
	const std::string symName = mapX11KeysymName(key);
	if (symName.empty()) return;

	const KeySym sym = XStringToKeysym(symName.c_str());
	if (sym == NoSymbol)
	{
		Logger::warn("x11", "Unknown X11 keysym for key: '" + key + "'");
		return;
	}

	KeyCode kc = 0;
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!m_display) return;
		kc = XKeysymToKeycode(m_display, sym);
		if (kc == 0)
		{
			Logger::warn("x11", "No X11 keycode mapped for key: '" + key + "'");
			return;
		}
		XTestFakeKeyEvent(m_display, kc, True, CurrentTime);
		XFlush(m_display);
	}

	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? Random::rangeInt(25, 65) : 20));

	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!m_display) return;
		XTestFakeKeyEvent(m_display, kc, False, CurrentTime);
		XFlush(m_display);
	}
	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? Random::rangeInt(30, 90) : 30));
}

void X11WindowController::inputText(const std::string& text)
{
	if (text.empty()) return;

	KeyCode shiftKc = 0;
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!m_display) return;
		shiftKc = XKeysymToKeycode(m_display, XK_Shift_L);
	}

	for (char c : text)
	{
		const unsigned char uc = static_cast<unsigned char>(c);
		KeySym sym = NoSymbol;
		bool needShift = false;

		if (c == '\n')
		{
			sym = XK_Return;
		}
		else if (c == '\t')
		{
			sym = XK_Tab;
		}
		else if (uc >= 0x20 && uc <= 0x7E)
		{
			sym = static_cast<KeySym>(uc);
			needShift = asciiCharNeedsShift(c);
		}
		else
		{
			continue;
		}

		{
			std::lock_guard<std::mutex> lock(m_mutex);
			if (!m_display) return;
			const KeyCode kc = XKeysymToKeycode(m_display, sym);
			if (kc == 0) continue;

			if (needShift && shiftKc != 0)
			{
				XTestFakeKeyEvent(m_display, shiftKc, True, CurrentTime);
			}
			XTestFakeKeyEvent(m_display, kc, True, CurrentTime);
			XTestFakeKeyEvent(m_display, kc, False, CurrentTime);
			if (needShift && shiftKc != 0)
			{
				XTestFakeKeyEvent(m_display, shiftKc, False, CurrentTime);
			}
			XFlush(m_display);
		}

		std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? Random::rangeInt(12, 35) : 8));
	}
}

cv::Size X11WindowController::screenSize()
{
	std::lock_guard<std::mutex> lock(m_mutex);
	if (!m_display) return { 0, 0 };
	if (m_window == 0 && !resolveWindowLocked()) return { 0, 0 };
	XWindowAttributes attrs{};
	if (XGetWindowAttributes(m_display, m_window, &attrs) && attrs.width > 0 && attrs.height > 0)
	{
		return { attrs.width, attrs.height };
	}
	return { 0, 0 };
}

std::vector<WindowInfo> X11WindowController::listWindows()
{
	std::vector<WindowInfo> rows;
	Display* dpy = XOpenDisplay(nullptr);
	if (!dpy) return rows;

	for (Window w : queryClientWindows(dpy))
	{
		XWindowAttributes attrs{};
		if (!XGetWindowAttributes(dpy, w, &attrs) || attrs.map_state != IsViewable)
		{
			continue;
		}
		const std::string title = getWindowTitle(dpy, w);
		if (title.empty()) continue;

		WindowInfo info;
		info.handle = static_cast<std::uint64_t>(w);
		info.targetHandle = info.handle;
		info.title = title;
		info.className = getWindowClass(dpy, w);
		rows.push_back(std::move(info));
	}

	XCloseDisplay(dpy);
	return rows;
}

} // namespace ase

#endif // __linux__ && ASE_HAS_X11
