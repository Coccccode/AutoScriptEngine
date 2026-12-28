#include "ase/CachedController.hpp"

#include "ase/FrameCache.hpp"
#include "ase/TaskControl.hpp"
#include <stdexcept>

namespace ase
{

CachedController::CachedController(std::unique_ptr<IController> inner, std::string cacheKey, int maxAgeMs)
	: m_inner(std::move(inner))
	, m_cacheKey(cacheKey.empty() ? "default" : std::move(cacheKey))
	, m_maxAgeMs(maxAgeMs)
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
	if (FrameCache::latest(m_cacheKey, cached, m_maxAgeMs))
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
	if (!frame.empty())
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
	FrameCache::clear(m_cacheKey);
	command();
}

void CachedController::click(int x, int y)
{
	dispatch([&] { m_inner->click(x, y); });
}

void CachedController::doubleClick(int x, int y)
{
	click(x, y);
	if (TaskControl::sleepInterruptible(m_cacheKey, 100)) click(x, y);
}

void CachedController::longClick(int x, int y, int durationMs)
{
	dispatch([&] { m_inner->longClick(x, y, durationMs); });
}

void CachedController::swipe(int x1, int y1, int x2, int y2, int durationMs)
{
	dispatch([&] { m_inner->swipe(x1, y1, x2, y2, durationMs); });
}

void CachedController::drag(int x1, int y1, int x2, int y2, int durationMs)
{
	dispatch([&] { m_inner->drag(x1, y1, x2, y2, durationMs); });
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
	if (FrameCache::latest(m_cacheKey, cached, 0) && !cached.empty())
	{
		return cached.size();
	}
	std::lock_guard<std::mutex> lock(m_io);
	return m_inner ? m_inner->screenSize() : cv::Size(0, 0);
}

} // namespace ase
