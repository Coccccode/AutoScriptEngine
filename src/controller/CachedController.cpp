#include "ase/CachedController.hpp"

#include "ase/FrameCache.hpp"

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

void CachedController::click(int x, int y)
{
	if (m_inner) m_inner->click(x, y);
}

void CachedController::doubleClick(int x, int y)
{
	if (m_inner) m_inner->doubleClick(x, y);
}

void CachedController::longClick(int x, int y, int durationMs)
{
	if (m_inner) m_inner->longClick(x, y, durationMs);
}

void CachedController::swipe(int x1, int y1, int x2, int y2, int durationMs)
{
	if (m_inner) m_inner->swipe(x1, y1, x2, y2, durationMs);
}

void CachedController::drag(int x1, int y1, int x2, int y2, int durationMs)
{
	if (m_inner) m_inner->drag(x1, y1, x2, y2, durationMs);
}

void CachedController::keyPress(const std::string& key)
{
	if (m_inner) m_inner->keyPress(key);
}

void CachedController::inputText(const std::string& text)
{
	if (m_inner) m_inner->inputText(text);
}

cv::Size CachedController::screenSize()
{
	cv::Mat cached;
	if (FrameCache::latest(m_cacheKey, cached, 0) && !cached.empty())
	{
		return cached.size();
	}
	return m_inner ? m_inner->screenSize() : cv::Size(0, 0);
}

} // namespace ase
