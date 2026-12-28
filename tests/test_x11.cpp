// CTest starts this executable under xvfb-run, never against the user's desktop.
#include <cassert>
#include <stdexcept>
#include "ase/ControllerFactory.hpp"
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
		XSelectInput(display, window, KeyPressMask | KeyReleaseMask);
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
	XDestroyWindow(display, target);
	XSync(display, False);
	assert(!background->isConnected());
	mustReject([&] { background->keyPress("a"); });
	mustReject([&] { background->inputText("test"); });
	XSync(display, False);
	assert(!XCheckWindowEvent(display, focus, KeyPressMask | KeyReleaseMask, &event));
	XCloseDisplay(display);
}
