#include "ase/CaptureService.hpp"

#include <algorithm>
#include <chrono>

#include "ase/CachedController.hpp"
#include "ase/Logger.hpp"

namespace ase
{

CaptureService::~CaptureService()
{
	stop();
}

void CaptureService::start(CachedController* controller, int fps)
{
	if (!controller) return;

	std::lock_guard<std::mutex> lock(m_mutex);
	if (m_running.load()) return;

	const int clampedFps = std::max(1, std::min(60, fps));
	m_running.store(true);
	try
	{
		m_thread = std::thread(&CaptureService::loop, this, controller, clampedFps);
	}
	catch (...)
	{
		m_running.store(false);
		throw;
	}
}

void CaptureService::stop()
{
	std::thread toJoin;
	{
		std::lock_guard<std::mutex> lock(m_mutex);
		if (!m_running.load() && !m_thread.joinable()) return;
		m_running.store(false);
		if (m_thread.joinable())
		{
			toJoin = std::move(m_thread);
		}
	}
	if (toJoin.joinable())
	{
		toJoin.join();
	}
}

bool CaptureService::isRunning() const
{
	return m_running.load();
}

void CaptureService::loop(CachedController* controller, int fps)
{
	using Clock = std::chrono::steady_clock;
	const auto interval = std::chrono::milliseconds(1000 / fps);
	auto nextTick = Clock::now();

	while (m_running.load())
	{
		try
		{
			controller->captureFresh();
		}
		catch (const std::exception& ex)
		{
			// Joining this worker must not require the Python GIL.
			Logger::error("capture", controller->cacheKey() + ": " + ex.what());
		}
		catch (...)
		{
			Logger::error("capture", controller->cacheKey() + ": unknown capture error");
		}

		nextTick += interval;
		const auto now = Clock::now();
		if (now < nextTick)
		{
			// Sleep in small slices so stop() returns promptly
			auto remaining = nextTick - now;
			while (m_running.load() && remaining > std::chrono::milliseconds(0))
			{
				auto slice = std::min(remaining, std::chrono::duration_cast<Clock::duration>(std::chrono::milliseconds(20)));
				std::this_thread::sleep_for(slice);
				remaining = nextTick - Clock::now();
			}
		}
		else if (now > nextTick + interval)
		{
			nextTick = now;
		}
	}
}

} // namespace ase
