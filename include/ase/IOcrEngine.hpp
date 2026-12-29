#pragma once

#include <string>
#include <vector>

#include <opencv2/core.hpp>

#include "ase/Types.hpp"

namespace ase
{

class IOcrEngine
{
public:
	virtual ~IOcrEngine() = default;

	virtual bool cacheByPixels() const { return true; }
	virtual bool ensureReady() = 0;
	virtual bool isReady() const = 0;
	virtual std::vector<OcrResult> recognize(const cv::Mat& image, const std::string& configName = "") = 0;
};

} // namespace ase
