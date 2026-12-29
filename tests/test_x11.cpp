// CTest starts this executable under xvfb-run, never against the user's desktop.
#include <cassert>
#include <stdexcept>
#include "ase/ControllerFactory.hpp"
#include "ase/CachedController.hpp"
#include <X11/Xlib.h>

namespace
{
template<class Command>
void mustReject(Command command)
{
	try { command(); }
	catch (const std::runtime_error&) { return; }
	throw std::runtime_error("Unexpectedly accepted input");
}
}

int main()
{
	Display* display = XOpenDisplay(nullptr);
	assert(display);
	const auto createWindow = [&](const char* title) {
		Window window = XCreateSimpleWindow(display, DefaultRootWindow(display),
			0, 0, 200, 100, 0, 0, 0);
		XStoreName(display, window, title);
		XSelectInput(display, window, KeyPressMask | KeyReleaseMask | ButtonPressMask | ButtonReleaseMask | PointerMotionMask);
		XMapWindow(display, window);
		return window;
	};
	const auto focus = createWindow("focus");
	const auto target = createWindow("background");
	XSetInputFocus(display, focus, RevertToParent, CurrentTime);
	XSync(display, False);

	ase::InstanceConfig cfg;
	cfg.controlMode = ase::ControlMode::Window;
	cfg.captureBackend = "x11";
	cfg.inputMode = "send_message";
	cfg.humanizeInput = false;
	cfg.windowTitle = "absent";
	auto missing = ase::ControllerFactory::create(cfg);
	assert(!missing->isConnected());
	mustReject([&] { missing->keyPress("a"); });
	mustReject([&] { missing->inputText("test"); });
	mustReject([&] { missing->click(10, 10); });

	cfg.windowTitle = "background";
	auto background = ase::ControllerFactory::create(cfg);
	assert(background->isConnected());
	background->keyPress("a");
	XSync(display, False);
	XEvent event{};
	assert(XCheckWindowEvent(display, target, KeyPressMask, &event));
	assert(XCheckWindowEvent(display, target, KeyReleaseMask, &event));
	cfg.humanizeInput = true;
	cfg.humanization.trajectory = "mousecrack";
	cfg.humanization.maxOffsetPx = 64;
	cfg.humanization.pauseMs = {0, 0};
	cfg.humanization.doubleGapMs = {20, 20};
	auto gestures = ase::ControllerFactory::create(cfg, "x11-test");
	gestures->clickAt({199, 99}, {199, 99, 1, 1}, ase::ClickKind::Double, 0);
	XSync(display, False);
	for (int i = 0; i < 2; ++i)
	{
		assert(XCheckWindowEvent(display, target, ButtonPressMask, &event));
		assert(event.xbutton.x == 199 && event.xbutton.y == 99);
		assert(XCheckWindowEvent(display, target, ButtonReleaseMask, &event));
		assert(event.xbutton.x == 199 && event.xbutton.y == 99);
	}
	gestures->swipe(0, 0, 199, 0, 80);
	XSync(display, False);
	assert(XCheckWindowEvent(display, target, ButtonReleaseMask, &event));
	assert(event.xbutton.x == 199 && event.xbutton.y == 0);
	// A background approach moves only inside the intended window and clicks once.
	while (XCheckWindowEvent(display, target, PointerMotionMask | ButtonPressMask, &event)) {}
	cfg.humanization.moveBeforeClick = true;
	cfg.humanization.maxOffsetPx = 0;
	auto pointer = ase::ControllerFactory::create(cfg, "x11-pointer");
	auto verifyClick = [&](int x, bool expectApproach) {
		pointer->clickAt({x, 50}, {}, ase::ClickKind::Single, 0);
		XSync(display, False);
		int intermediate = 0, downs = 0, ups = 0;
		while (XCheckWindowEvent(display, target, PointerMotionMask | ButtonPressMask | ButtonReleaseMask, &event))
		{
			if (event.type == MotionNotify)
			{
				assert(event.xmotion.state == 0);
				if (event.xmotion.x != x || event.xmotion.y != 50) ++intermediate;
			}
			else
			{
				assert(event.xbutton.x == x && event.xbutton.y == 50);
				if (event.type == ButtonPress) ++downs;
				if (event.type == ButtonRelease) ++ups;
			}
		}
		assert(downs == 1 && ups == 1);
		assert((intermediate > 0) == expectApproach);
	};
	verifyClick(10, false);
	verifyClick(185, true);
	verifyClick(115, true);
	verifyClick(114, false);
	assert(!XCheckWindowEvent(display, focus, PointerMotionMask | ButtonPressMask | ButtonReleaseMask, &event));
	XDestroyWindow(display, target);
	XSync(display, False);
	assert(!background->isConnected());
	mustReject([&] { background->keyPress("a"); });
	mustReject([&] { background->inputText("test"); });
	XSync(display, False);
	assert(!XCheckWindowEvent(display, focus, KeyPressMask | KeyReleaseMask, &event));
	XCloseDisplay(display);
}
