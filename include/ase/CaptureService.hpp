#pragma once

#include <atomic>
#include <mutex>
#include <thread>

namespace ase
{

class CachedController;

class CaptureService
{
public:
	CaptureService() = default;
	~CaptureService();

	CaptureService(const CaptureService&) = delete;
	CaptureService& operator=(const CaptureService&) = delete;

	void start(CachedController* controller, int fps = 30);
	void stop();
	bool isRunning() const;

private:
	void loop(CachedController* controller, int fps);

	std::atomic<bool> m_running{ false };
	std::thread m_thread;
	mutable std::mutex m_mutex;
};

} // namespace ase
