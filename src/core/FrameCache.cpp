#include "ase/FrameCache.hpp"

#include <array>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <memory>
#include <mutex>
#include <unordered_map>

namespace ase
{

namespace
{
constexpr std::size_t kRingSize = 4;

struct FrameRing
{
	std::mutex mutex;
	std::condition_variable ready;
	std::array<cv::Mat, kRingSize> ring;
	std::size_t writeIndex = 0;
	std::size_t latestIndex = 0;
	std::uint64_t sequence = 0;
	std::chrono::steady_clock::time_point latestTime{};
	std::atomic<bool> taskRunning{ false };
};

std::mutex g_mapMutex;
std::unordered_map<std::string, std::shared_ptr<FrameRing>> g_rings;

std::shared_ptr<FrameRing> ringFor(const std::string& key)
{
	std::lock_guard<std::mutex> lock(g_mapMutex);
	const std::string k = key.empty() ? "default" : key;
	auto& slot = g_rings[k];
	if (!slot)
	{
		slot = std::make_shared<FrameRing>();
	}
	return slot;
}
} // namespace

void FrameCache::publish(const std::string& key, const cv::Mat& frame)
{
	if (frame.empty())
	{
		return;
	}

	auto cache = ringFor(key);
	{
		std::lock_guard<std::mutex> lock(cache->mutex);
		cache->ring[cache->writeIndex] = frame.clone();
		cache->latestIndex = cache->writeIndex;
		cache->writeIndex = (cache->writeIndex + 1) % kRingSize;
		cache->latestTime = std::chrono::steady_clock::now();
		++cache->sequence;
	}
	cache->ready.notify_all();
}

bool FrameCache::latest(const std::string& key, cv::Mat& outFrame, int maxAgeMs)
{
	auto cache = ringFor(key);
	std::lock_guard<std::mutex> lock(cache->mutex);
	const cv::Mat& latestFrame = cache->ring[cache->latestIndex];
	if (latestFrame.empty())
	{
		return false;
	}

	if (maxAgeMs > 0)
	{
		const auto ageMs = std::chrono::duration_cast<std::chrono::milliseconds>(
			std::chrono::steady_clock::now() - cache->latestTime).count();
		if (ageMs > maxAgeMs)
		{
			return false;
		}
	}

	outFrame = latestFrame;
	return true;
}

bool FrameCache::waitLatest(const std::string& key, cv::Mat& outFrame, int maxAgeMs, int timeoutMs)
{
	auto cache = ringFor(key);
	std::unique_lock<std::mutex> lock(cache->mutex);

	auto isFresh = [&]() {
		const cv::Mat& f = cache->ring[cache->latestIndex];
		if (f.empty()) return false;
		if (maxAgeMs <= 0) return true;
		const auto ageMs = std::chrono::duration_cast<std::chrono::milliseconds>(
			std::chrono::steady_clock::now() - cache->latestTime).count();
		return ageMs <= maxAgeMs;
	};

	if (timeoutMs > 0 && !isFresh())
	{
		cache->ready.wait_for(lock, std::chrono::milliseconds(timeoutMs), isFresh);
	}

	if (!isFresh())
	{
		return false;
	}

	outFrame = cache->ring[cache->latestIndex];
	return true;
}

void FrameCache::clear(const std::string& key)
{
	auto cache = ringFor(key);
	std::lock_guard<std::mutex> lock(cache->mutex);
	for (auto& f : cache->ring)
	{
		f.release();
	}
	cache->writeIndex = 0;
	cache->latestIndex = 0;
	cache->sequence = 0;
	cache->latestTime = {};
}

void FrameCache::setTaskRunning(const std::string& key, bool running)
{
	ringFor(key)->taskRunning.store(running);
}

bool FrameCache::isTaskRunning(const std::string& key)
{
	return ringFor(key)->taskRunning.load();
}

} // namespace ase
