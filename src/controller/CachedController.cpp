#include "ase/CachedController.hpp"

#include "ase/FrameCache.hpp"
#include "ase/TaskControl.hpp"
#include <algorithm>
#include <chrono>
#include <thread>
#include <stdexcept>

namespace ase
{

CachedController::CachedController(std::unique_ptr<IController> inner, std::string cacheKey, int maxAgeMs,
	std::optional<Humanization> profile)
	: m_inner(std::move(inner))
	, m_cacheKey(cacheKey.empty() ? "default" : std::move(cacheKey))
	, m_maxAgeMs(maxAgeMs)
	, m_profile(std::move(profile))
{
}

std::string CachedController::backendName() const
{
	return m_inner ? m_inner->backendName() : "none";
}

bool CachedController::isConnected() const
{
	std::lock_guard<std::mutex> lock(m_io);
	return m_inner && m_inner->isConnected();
}

cv::Mat CachedController::captureScreen()
{
	cv::Mat cached;
	if (m_maxAgeMs >= 0 && FrameCache::latest(m_cacheKey, cached, m_maxAgeMs))
	{
		return cached;
	}
	return captureFresh();
}

cv::Mat CachedController::captureFresh()
{
	std::lock_guard<std::mutex> lock(m_io);
	if (!m_inner)
	{
		return {};
	}
	cv::Mat frame = m_inner->captureScreen();
	if (m_maxAgeMs >= 0 && !frame.empty())
	{
		FrameCache::publish(m_cacheKey, frame);
	}
	return frame;
}

template<class Command>
void CachedController::dispatch(Command command)
{
	std::lock_guard<std::mutex> lock(m_io);
	if (!m_inner) throw std::runtime_error("Missing input controller");
	if (TaskControl::shouldStop(m_cacheKey) || TaskControl::isPaused(m_cacheKey))
		throw std::runtime_error("Input interrupted");
	if (m_maxAgeMs >= 0) FrameCache::clear(m_cacheKey);
	command();
}

void CachedController::afterGesture()
{
	// Leave the device mutex free for preview captures while waiting.
	if (m_profile) TaskControl::sleepInterruptible(m_cacheKey, m_profile->pauseMs.sample());
}

void CachedController::approach(cv::Point target, cv::Size size, std::uint64_t epoch)
{
	const auto origin = m_inner->pointerOrigin(m_lastPointer);
	if (!origin || !cv::Rect({0, 0}, size).contains(*origin)) return;
	const double distance = cv::norm(target - *origin);
	if (distance < 8) return;
	const int ms = m_profile->duration(cvRound(std::min(450.0, 80 + 0.26 * distance)), false);
	const int steps = std::clamp(ms / 10, 6, 48);
	const auto plan = planSwipe(*origin, target, size, steps, &*m_profile);
	const auto& path = plan.path;
	const auto start = std::chrono::steady_clock::now();
	for (int i = 1; i <= steps; ++i)
	{
		// Model intervals can contain pauses. Keep cancellation responsive during those too.
		const auto deadline = start + plan.offset(i, ms);
		for (;;)
		{
			if (TaskControl::shouldStop(m_cacheKey) || TaskControl::pauseEpoch(m_cacheKey) != epoch)
				throw std::runtime_error("Pointer motion interrupted");
			const auto now = std::chrono::steady_clock::now();
			if (now >= deadline) break;
			std::this_thread::sleep_until(std::min(deadline, now + std::chrono::milliseconds(10)));
		}
		if (path[i] == target) continue; // Let the click itself deliver the final position.
		if (path[i] == path[i - 1]) continue;
		if (m_inner->screenSize() != size) throw std::runtime_error("Target resized during pointer motion");
		m_inner->movePointer(path[i]);
		m_lastPointer = path[i];
	}
	if (m_inner->screenSize() != size) throw std::runtime_error("Target resized before click");
}

void CachedController::clickAt(cv::Point p, cv::Rect area, ClickKind kind, int durationMs)
{
	const auto epoch = TaskControl::pauseEpoch(m_cacheKey);
	dispatch([&] {
		if (m_profile)
		{
			const auto size = m_inner->screenSize();
			p = m_profile->landing(p, area, size);
			if (m_profile->moveBeforeClick) approach(p, size, epoch);
		}
		if (TaskControl::pauseEpoch(m_cacheKey) != epoch || TaskControl::shouldStop(m_cacheKey))
			throw std::runtime_error("Click interrupted");
		if (kind == ClickKind::Long)
			m_inner->longClick(p.x, p.y, m_profile ? m_profile->duration(durationMs, true) : durationMs);
		else
			m_inner->click(p.x, p.y);
		m_lastPointer = p;
	});
	if (kind == ClickKind::Double)
	{
		const int gap = m_profile ? m_profile->doubleGapMs.sample() : 100;
		if (!TaskControl::sleepInterruptible(m_cacheKey, gap)) return;
		dispatch([&] {
			if (TaskControl::pauseEpoch(m_cacheKey) != epoch)
				throw std::runtime_error("Double click interrupted by pause");
			m_inner->click(p.x, p.y);
		});
	}
	afterGesture();
}

void CachedController::click(int x, int y)
{
	clickAt({x, y}, {}, ClickKind::Single, 0);
}

void CachedController::doubleClick(int x, int y)
{
	clickAt({x, y}, {}, ClickKind::Double, 0);
}

void CachedController::longClick(int x, int y, int durationMs)
{
	clickAt({x, y}, {}, ClickKind::Long, durationMs);
}

void CachedController::swipe(int x1, int y1, int x2, int y2, int durationMs)
{
	dispatch([&] {
		m_inner->swipe(x1, y1, x2, y2, m_profile ? m_profile->duration(durationMs, false) : durationMs);
		m_lastPointer = cv::Point(x2, y2);
	});
	afterGesture();
}

void CachedController::drag(int x1, int y1, int x2, int y2, int durationMs)
{
	dispatch([&] {
		m_inner->drag(x1, y1, x2, y2, m_profile ? m_profile->duration(durationMs, false) : durationMs);
		m_lastPointer = cv::Point(x2, y2);
	});
	afterGesture();
}

void CachedController::keyPress(const std::string& key)
{
	dispatch([&] { m_inner->keyPress(key); });
}

void CachedController::inputText(const std::string& text)
{
	dispatch([&] { m_inner->inputText(text); });
}

cv::Size CachedController::screenSize()
{
	cv::Mat cached;
	if (m_maxAgeMs >= 0 && FrameCache::latest(m_cacheKey, cached, 0) && !cached.empty())
	{
		return cached.size();
	}
	std::lock_guard<std::mutex> lock(m_io);
	return m_inner ? m_inner->screenSize() : cv::Size(0, 0);
}

} // namespace ase
