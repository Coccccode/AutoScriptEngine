#pragma once

#ifdef __linux__

#include <atomic>
#include <mutex>
#include <string>
#include <vector>

#include "ase/IController.hpp"
#include "ase/Types.hpp"

namespace ase
{

class WaylandController : public IController
{
public:
	explicit WaylandController(const InstanceConfig& config);
	~WaylandController() override = default;

	std::string backendName() const override { return "wayland"; }
	bool isConnected() const override;

	cv::Mat captureScreen() override;
	void click(int x, int y) override;
	void doubleClick(int x, int y) override;
	void longClick(int x, int y, int durationMs = 1000) override;
	void swipe(int x1, int y1, int x2, int y2, int durationMs = 300) override;
	void drag(int x1, int y1, int x2, int y2, int durationMs = 500) override;
	void keyPress(const std::string& key) override;
	void inputText(const std::string& text) override;
	cv::Size screenSize() override;

private:
	bool ensureYdotoolAvailable() const;
	bool runYdotool(const std::vector<std::string>& args) const;

	InstanceConfig m_config;
	mutable std::mutex m_sizeMutex;
	cv::Size m_cachedSize{ 0, 0 };

	bool m_hasGrim = false;
	bool m_hasGnomeScreenshot = false;
	bool m_hasYdotool = false;
	mutable std::atomic<bool> m_warnedNoCapture{ false };
	mutable std::atomic<bool> m_warnedNoYdotool{ false };
};

} // namespace ase

#endif // __linux__
