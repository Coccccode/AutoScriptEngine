#pragma once

#include "ase/Humanization.hpp"
#include <optional>
#include <memory>
#include <mutex>
#include <string>

#include "ase/IController.hpp"

namespace ase
{

class CachedController : public IController
{
public:
	CachedController(std::unique_ptr<IController> inner, std::string cacheKey = "default", int maxAgeMs = 250,
		std::optional<Humanization> profile = std::nullopt);

	std::string backendName() const override;
	bool isConnected() const override;

	cv::Mat captureScreen() override;
	cv::Mat captureFresh();

	void clickAt(cv::Point p, cv::Rect area, ClickKind kind, int durationMs) override;
	void click(int x, int y) override;
	void doubleClick(int x, int y) override;
	void longClick(int x, int y, int durationMs = 1000) override;
	void swipe(int x1, int y1, int x2, int y2, int durationMs = 300) override;
	void drag(int x1, int y1, int x2, int y2, int durationMs = 500) override;
	void keyPress(const std::string& key) override;
	void inputText(const std::string& text) override;
	cv::Size screenSize() override;

	const std::string& cacheKey() const { return m_cacheKey; }

private:
	// Capture and publish form one operation. An in-flight pre-input frame
	// must never reappear in the cache after a command finishes.
	mutable std::mutex m_io;
	template<class Command> void dispatch(Command command);
	std::unique_ptr<IController> m_inner;
	std::string m_cacheKey;
	int m_maxAgeMs;
	const std::optional<Humanization> m_profile;
	std::optional<cv::Point> m_lastPointer;
	void approach(cv::Point target, cv::Size size, std::uint64_t epoch);
	void afterGesture();
};

} // namespace ase
