#if defined(__linux__) && defined(ASE_HAS_X11)

#include "X11WindowController.hpp"

#include <algorithm>
#include <atomic>
#include <cctype>
#include <chrono>
#include <cstring>
#include <thread>

#include <X11/Xatom.h>
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <X11/extensions/XTest.h>
#include <X11/keysym.h>

#ifdef ASE_HAS_XCOMPOSITE
#include <X11/extensions/Xcomposite.h>
#endif

#include "ase/Logger.hpp"
#include "ase/Random.hpp"

namespace ase
{

namespace
{
// XSetErrorHandler is process-wide. Serialize temporary handlers across instances.
std::mutex g_x11HandlerMutex;
std::atomic<bool> g_x11ErrorOccurred{ false };

int silentX11ErrorHandler(Display*, XErrorEvent*)
{
	g_x11ErrorOccurred.store(true);
	return 0;
}

class X11ErrorGuard
{
public:
	X11ErrorGuard()
	{
		g_x11ErrorOccurred.store(false);
		m_prev = XSetErrorHandler(silentX11ErrorHandler);
	}
	~X11ErrorGuard()
	{
		XSetErrorHandler(m_prev);
	}
	bool hadError() const { return g_x11ErrorOccurred.load(); }

private:
	std::unique_lock<std::mutex> lock{g_x11HandlerMutex};
	XErrorHandler m_prev = nullptr;
};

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
	m_compositeRedirected = false;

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
		if ((m_config.windowTitle.empty() || titleMatch) && (m_config.targetWindowClass.empty() || classMatch))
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
	X11ErrorGuard guard;
	XWindowAttributes attrs{};
	const Status ok = XGetWindowAttributes(m_display, m_window, &attrs);
	XSync(m_display, False);
	return !guard.hadError() && ok != 0 && attrs.map_state == IsViewable;
}

bool X11WindowController::clientToRootLocked(int x, int y, int& rootX, int& rootY) const
{
	if (!m_display || m_window == 0) return false;
	X11ErrorGuard guard;
	Window child = 0;
	return XTranslateCoordinates(m_display, m_window, DefaultRootWindow(m_display), x, y, &rootX, &rootY, &child) != 0 && !guard.hadError();
}

bool X11WindowController::useBackgroundSendEventLocked() const
{
	if (!m_display || !m_window) throw std::runtime_error("No X11 input target");
	X11ErrorGuard guard;
	XWindowAttributes attrs{};
	if (!XGetWindowAttributes(m_display, m_window, &attrs) || guard.hadError() || attrs.map_state != IsViewable)
		throw std::runtime_error("X11 input target is unavailable");
	const std::string mode = toLowerTrim(m_config.inputMode);
	if (m_window == DefaultRootWindow(m_display))
	{
		if (mode != "send_input" && mode != "xtest")
			throw std::runtime_error("Desktop-wide X11 input requires explicit send_input mode");
		return false;
	}
	// send_input / xtest => hardware foreground cursor input;
	// send_message / post_message / xsend_event => background XSendEvent without moving real cursor.
	return mode != "send_input" && mode != "xtest";
}

void X11WindowController::sendButtonEventLocked(int x, int y, int rx, int ry, bool press) const
{
	XEvent ev{};
	ev.xbutton.type = press ? ButtonPress : ButtonRelease;
	ev.xbutton.display = m_display;
	ev.xbutton.window = m_window;
	ev.xbutton.root = DefaultRootWindow(m_display);
	ev.xbutton.subwindow = None;
	ev.xbutton.time = CurrentTime;
	ev.xbutton.x = x;
	ev.xbutton.y = y;
	ev.xbutton.x_root = rx;
	ev.xbutton.y_root = ry;
	ev.xbutton.state = press ? 0 : Button1Mask;
	ev.xbutton.button = Button1;
	ev.xbutton.same_screen = True;

	const long mask = press ? ButtonPressMask : ButtonReleaseMask;
	X11ErrorGuard guard;
	const auto sent = XSendEvent(m_display, m_window, True, mask, &ev);
	XSync(m_display, False);
	if (!sent || guard.hadError()) throw std::runtime_error("X11 event delivery failed");
}

void X11WindowController::sendMotionEventLocked(int x, int y, int rx, int ry, unsigned int stateMask) const
{
	XEvent ev{};
	ev.xmotion.type = MotionNotify;
	ev.xmotion.display = m_display;
	ev.xmotion.window = m_window;
	ev.xmotion.root = DefaultRootWindow(m_display);
	ev.xmotion.subwindow = None;
	ev.xmotion.time = CurrentTime;
	ev.xmotion.x = x;
	ev.xmotion.y = y;
	ev.xmotion.x_root = rx;
	ev.xmotion.y_root = ry;
	ev.xmotion.state = stateMask;
	ev.xmotion.is_hint = NotifyNormal;
	ev.xmotion.same_screen = True;

	X11ErrorGuard guard;
	const auto sent = XSendEvent(m_display, m_window, True, PointerMotionMask | Button1MotionMask, &ev);
	XSync(m_display, False);
	if (!sent || guard.hadError()) throw std::runtime_error("X11 event delivery failed");
}

void X11WindowController::sendKeyEventLocked(unsigned int keycode, unsigned int stateMask, bool press) const
{
	XEvent ev{};
	ev.xkey.type = press ? KeyPress : KeyRelease;
	ev.xkey.display = m_display;
	ev.xkey.window = m_window;
	ev.xkey.root = DefaultRootWindow(m_display);
	ev.xkey.subwindow = None;
	ev.xkey.time = CurrentTime;
	ev.xkey.x = 1;
	ev.xkey.y = 1;
	ev.xkey.x_root = 1;
	ev.xkey.y_root = 1;
	ev.xkey.state = stateMask;
	ev.xkey.keycode = keycode;
	ev.xkey.same_screen = True;

	const long mask = press ? KeyPressMask : KeyReleaseMask;
	X11ErrorGuard guard;
	const auto sent = XSendEvent(m_display, m_window, True, mask, &ev);
	XSync(m_display, False);
	if (!sent || guard.hadError()) throw std::runtime_error("X11 event delivery failed");
}

cv::Mat X11WindowController::captureScreen()
{
	std::lock_guard<std::mutex> lock(m_mutex);
	if (!m_display) return {};
	if (m_window == 0 && !resolveWindowLocked()) return {};

	X11ErrorGuard guard;
	XWindowAttributes attrs{};
	if (!XGetWindowAttributes(m_display, m_window, &attrs) || attrs.width <= 0 || attrs.height <= 0)
	{
		return {};
	}

	XImage* img = nullptr;

#ifdef ASE_HAS_XCOMPOSITE
	// Prefer XComposite offscreen pixmap so covered/occluded windows still capture cleanly in background!
	if (m_window != DefaultRootWindow(m_display))
	{
		int evBase = 0, errBase = 0;
		if (XCompositeQueryExtension(m_display, &evBase, &errBase))
		{
			if (!m_compositeRedirected)
			{
				XCompositeRedirectWindow(m_display, m_window, CompositeRedirectAutomatic);
				m_compositeRedirected = true;
			}
			Pixmap pixmap = XCompositeNameWindowPixmap(m_display, m_window);
			XSync(m_display, False);
			if (!guard.hadError() && pixmap != None)
			{
				Window rootRet = 0;
				int px = 0, py = 0;
				unsigned int pw = 0, ph = 0, border = 0, depth = 0;
				if (XGetGeometry(m_display, pixmap, &rootRet, &px, &py, &pw, &ph, &border, &depth) &&
					pw > 0 && ph > 0)
				{
					img = XGetImage(m_display, pixmap, 0, 0, pw, ph, AllPlanes, ZPixmap);
					XSync(m_display, False);
					if (guard.hadError() && img)
					{
						XDestroyImage(img);
						img = nullptr;
					}
				}
				XFreePixmap(m_display, pixmap);
			}
		}
	}
#endif

	if (!img)
	{
		g_x11ErrorOccurred.store(false);
		img = XGetImage(
			m_display,
			m_window,
			0,
			0,
			static_cast<unsigned int>(attrs.width),
			static_cast<unsigned int>(attrs.height),
			AllPlanes,
			ZPixmap);
		XSync(m_display, False);
		if (guard.hadError() && img)
		{
			XDestroyImage(img);
			img = nullptr;
		}
	}

	if (!img)
	{
		return {};
	}

	const int w = img->width;
	const int h = img->height;
	cv::Mat bgr(h, w, CV_8UC3);
	const int bpp = img->bits_per_pixel;
	if (bpp == 32)
	{
		for (int y = 0; y < h; ++y)
		{
			const unsigned char* src = reinterpret_cast<const unsigned char*>(img->data) + y * img->bytes_per_line;
			unsigned char* dst = bgr.ptr<unsigned char>(y);
			for (int x = 0; x < w; ++x)
			{
				dst[x * 3 + 0] = src[x * 4 + 0]; // B
				dst[x * 3 + 1] = src[x * 4 + 1]; // G
				dst[x * 3 + 2] = src[x * 4 + 2]; // R
			}
		}
	}
	else
	{
		for (int y = 0; y < h; ++y)
		{
			unsigned char* dst = bgr.ptr<unsigned char>(y);
			for (int x = 0; x < w; ++x)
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

std::optional<cv::Point> X11WindowController::pointerOrigin(std::optional<cv::Point> previous)
{
	std::lock_guard<std::mutex> lock(m_mutex);
	if (useBackgroundSendEventLocked()) return previous;
	X11ErrorGuard guard;
	Window root{}, child{};
	int rx{}, ry{}, x{}, y{};
	unsigned mask{};
	if (!XQueryPointer(m_display, m_window, &root, &child, &rx, &ry, &x, &y, &mask) || guard.hadError())
		return std::nullopt;
	return cv::Point(x, y);
}

void X11WindowController::movePointer(cv::Point p)
{
	std::lock_guard<std::mutex> lock(m_mutex);
	int rx{}, ry{};
	if (!clientToRootLocked(p.x, p.y, rx, ry)) throw std::runtime_error("X11 target unavailable");
	if (useBackgroundSendEventLocked())
		sendMotionEventLocked(p.x, p.y, rx, ry, 0);
	else
	{
		if (!XTestFakeMotionEvent(m_display, -1, rx, ry, CurrentTime)) throw std::runtime_error("XTest input failed");
		XFlush(m_display);
	}
}

void X11WindowController::click(int x, int y)
{
	const int cx = x;
	const int cy = y;
	int rx = 0, ry = 0;
	bool bgMode = false;
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!clientToRootLocked(cx, cy, rx, ry)) throw std::runtime_error("X11 target unavailable");
		bgMode = useBackgroundSendEventLocked();
		if (bgMode)
		{
			sendMotionEventLocked(cx, cy, rx, ry, 0);
			sendButtonEventLocked(cx, cy, rx, ry, true);
		}
		else
		{
			if (!XTestFakeMotionEvent(m_display, -1, rx, ry, CurrentTime)) throw std::runtime_error("XTest input failed");
			if (!XTestFakeButtonEvent(m_display, 1, True, CurrentTime)) throw std::runtime_error("XTest input failed");
			XFlush(m_display);
		}
	}
	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? m_config.humanization.holdMs.sample() : 30));
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!m_display) throw std::runtime_error("X11 display unavailable");
		if (bgMode)
		{
			sendButtonEventLocked(cx, cy, rx, ry, false);
		}
		else
		{
			if (!XTestFakeButtonEvent(m_display, 1, False, CurrentTime)) throw std::runtime_error("XTest input failed");
			XFlush(m_display);
		}
	}
	if (!m_config.humanizeInput) std::this_thread::sleep_for(std::chrono::milliseconds(40));
}

void X11WindowController::doubleClick(int x, int y)
{
	click(x, y);
	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? m_config.humanization.doubleGapMs.sample() : 100));
	click(x, y);
}

void X11WindowController::longClick(int x, int y, int durationMs)
{
	const int cx = x;
	const int cy = y;
	const int dur = std::max(100, durationMs);
	int rx = 0, ry = 0;
	bool bgMode = false;
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!clientToRootLocked(cx, cy, rx, ry)) throw std::runtime_error("X11 target unavailable");
		bgMode = useBackgroundSendEventLocked();
		if (bgMode)
		{
			sendMotionEventLocked(cx, cy, rx, ry, 0);
			sendButtonEventLocked(cx, cy, rx, ry, true);
		}
		else
		{
			if (!XTestFakeMotionEvent(m_display, -1, rx, ry, CurrentTime)) throw std::runtime_error("XTest input failed");
			if (!XTestFakeButtonEvent(m_display, 1, True, CurrentTime)) throw std::runtime_error("XTest input failed");
			XFlush(m_display);
		}
	}
	std::this_thread::sleep_for(std::chrono::milliseconds(dur));
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!m_display) throw std::runtime_error("X11 display unavailable");
		if (bgMode)
		{
			sendButtonEventLocked(cx, cy, rx, ry, false);
		}
		else
		{
			if (!XTestFakeButtonEvent(m_display, 1, False, CurrentTime)) throw std::runtime_error("XTest input failed");
			XFlush(m_display);
		}
	}
	if (!m_config.humanizeInput) std::this_thread::sleep_for(std::chrono::milliseconds(40));
}

void X11WindowController::swipe(int x1, int y1, int x2, int y2, int durationMs)
{
	int rx1 = 0, ry1 = 0, rx2 = 0, ry2 = 0;
	bool bgMode = false;
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!clientToRootLocked(x1, y1, rx1, ry1) || !clientToRootLocked(x2, y2, rx2, ry2))
		{
			throw std::runtime_error("X11 target or key unavailable");
		}
		bgMode = useBackgroundSendEventLocked();
	}

	const int steps = std::clamp(durationMs / 10, 4, 48);
	const auto plan = planSwipe({x1, y1}, {x2, y2}, screenSize(), steps,
		m_config.humanizeInput ? &m_config.humanization : nullptr);
	const auto& clientPath = plan.path;
	const int offX = rx1 - x1;
	const int offY = ry1 - y1;

	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!m_display) throw std::runtime_error("X11 display unavailable");
		const auto& p0 = clientPath.front();
		if (bgMode)
		{
			sendMotionEventLocked(p0.x, p0.y, p0.x + offX, p0.y + offY, 0);
			sendButtonEventLocked(p0.x, p0.y, p0.x + offX, p0.y + offY, true);
		}
		else
		{
			if (!XTestFakeMotionEvent(m_display, -1, p0.x + offX, p0.y + offY, CurrentTime)) throw std::runtime_error("XTest input failed");
			if (!XTestFakeButtonEvent(m_display, 1, True, CurrentTime)) throw std::runtime_error("XTest input failed");
			XFlush(m_display);
		}
	}

	const auto start = std::chrono::steady_clock::now();
	for (std::size_t i = 1; i < clientPath.size(); ++i)
	{
		std::this_thread::sleep_until(start + plan.offset(i, std::max(steps, durationMs)));
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!m_display) throw std::runtime_error("X11 display unavailable");
		const auto& pt = clientPath[i];
		if (bgMode)
		{
			sendMotionEventLocked(pt.x, pt.y, pt.x + offX, pt.y + offY, Button1Mask);
		}
		else
		{
			if (!XTestFakeMotionEvent(m_display, -1, pt.x + offX, pt.y + offY, CurrentTime)) throw std::runtime_error("XTest input failed");
			XFlush(m_display);
		}
	}

	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!m_display) throw std::runtime_error("X11 display unavailable");
		const auto& pend = clientPath.back();
		if (bgMode)
		{
			sendButtonEventLocked(pend.x, pend.y, pend.x + offX, pend.y + offY, false);
		}
		else
		{
			if (!XTestFakeButtonEvent(m_display, 1, False, CurrentTime)) throw std::runtime_error("XTest input failed");
			XFlush(m_display);
		}
	}
	if (!m_config.humanizeInput) std::this_thread::sleep_for(std::chrono::milliseconds(40));
}

void X11WindowController::drag(int x1, int y1, int x2, int y2, int durationMs)
{
	swipe(x1, y1, x2, y2, durationMs);
}

void X11WindowController::keyPress(const std::string& key)
{
	const bool selectAll = toLowerTrim(key) == "ctrl+a";
	const std::string symName = selectAll ? "a" : mapX11KeysymName(key);
	if (symName.empty()) throw std::invalid_argument("Empty key");

	const KeySym sym = XStringToKeysym(symName.c_str());
	if (sym == NoSymbol)
	{
		Logger::warn("x11", "Unknown X11 keysym for key: '" + key + "'");
		throw std::invalid_argument("Unsupported X11 key: " + key);
	}

	KeyCode kc = 0;
	bool bgMode = false;
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!m_display) throw std::runtime_error("X11 display unavailable");
		kc = XKeysymToKeycode(m_display, sym);
		if (kc == 0)
		{
			Logger::warn("x11", "No X11 keycode mapped for key: '" + key + "'");
			throw std::runtime_error("X11 target or key unavailable");
		}
		bgMode = useBackgroundSendEventLocked();
		if (bgMode)
		{
			sendKeyEventLocked(kc, selectAll ? ControlMask : 0, true);
		}
		else
		{
			if (selectAll && !XTestFakeKeyEvent(m_display, XKeysymToKeycode(m_display, XK_Control_L), True, CurrentTime))
				throw std::runtime_error("XTest control key failed");
			if (!XTestFakeKeyEvent(m_display, kc, True, CurrentTime))
			{
				if (selectAll) XTestFakeKeyEvent(m_display, XKeysymToKeycode(m_display, XK_Control_L), False, CurrentTime);
				XFlush(m_display);
				throw std::runtime_error("XTest input failed");
			}
			XFlush(m_display);
		}
	}

	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? Random::rangeInt(25, 65) : 20));

	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!m_display) throw std::runtime_error("X11 display unavailable");
		if (bgMode)
		{
			sendKeyEventLocked(kc, selectAll ? ControlMask : 0, false);
		}
		else
		{
			const bool released = XTestFakeKeyEvent(m_display, kc, False, CurrentTime);
			if (selectAll) XTestFakeKeyEvent(m_display, XKeysymToKeycode(m_display, XK_Control_L), False, CurrentTime);
			if (!released) throw std::runtime_error("XTest input failed");
			XFlush(m_display);
		}
	}
	std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? Random::rangeInt(30, 90) : 30));
}

void X11WindowController::inputText(const std::string& text)
{
	if (text.empty()) return;
	for (unsigned char c : text)
		if (c != '\n' && c != '\t' && (c < 32 || c > 126))
			throw std::invalid_argument("X11 inputText requires ASCII text");

	KeyCode shiftKc = 0;
	bool bgMode = false;
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!m_display) throw std::runtime_error("X11 display unavailable");
		shiftKc = XKeysymToKeycode(m_display, XK_Shift_L);
		bgMode = useBackgroundSendEventLocked();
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
			if (!m_display) throw std::runtime_error("X11 display unavailable");
			const KeyCode kc = XKeysymToKeycode(m_display, sym);
			if (kc == 0) throw std::runtime_error("Unmapped X11 character");

			if (bgMode)
			{
				const unsigned int mask = needShift ? ShiftMask : 0;
				sendKeyEventLocked(kc, mask, true);
				sendKeyEventLocked(kc, mask, false);
			}
			else
			{
				if (needShift && (!shiftKc || !XTestFakeKeyEvent(m_display, shiftKc, True, CurrentTime)))
					throw std::runtime_error("XTest shift key failed");
				const bool sent = XTestFakeKeyEvent(m_display, kc, True, CurrentTime)
					&& XTestFakeKeyEvent(m_display, kc, False, CurrentTime);
				const bool released = !needShift || XTestFakeKeyEvent(m_display, shiftKc, False, CurrentTime);
				XFlush(m_display);
				if (!sent || !released) throw std::runtime_error("XTest input failed");
			}
		}

		std::this_thread::sleep_for(std::chrono::milliseconds(m_config.humanizeInput ? m_config.humanization.typingMs.sample() : 8));
	}
}

cv::Size X11WindowController::screenSize()
{
	std::lock_guard<std::mutex> lock(m_mutex);
	if (!m_display) return { 0, 0 };
	if (m_window == 0 && !resolveWindowLocked()) return { 0, 0 };
	X11ErrorGuard guard;
	XWindowAttributes attrs{};
	if (XGetWindowAttributes(m_display, m_window, &attrs) && !guard.hadError() && attrs.width > 0 && attrs.height > 0)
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

	X11ErrorGuard guard;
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
