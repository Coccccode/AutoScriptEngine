#include "ase/NativeOcr.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <filesystem>
#include <mutex>
#include <sstream>
#include <stdexcept>

#include "../core/OnnxRuntime.hpp"
#define ORT_API_MANUAL_INIT
#include <onnxruntime/onnxruntime_cxx_api.h>
#include <opencv2/imgproc.hpp>

namespace ase
{
namespace
{
namespace fs = std::filesystem;
constexpr auto detectorName = "ch_PP-OCRv4_det_infer.onnx";
constexpr auto recognizerName = "ch_PP-OCRv4_rec_infer.onnx";

const fs::path& assets()
{
	static const auto path = onnx::moduleDirectory() / "vendor" / "ocr";
	return path;
}

struct Network
{
	Ort::Session session;
	std::string input, output;

	Network(Ort::Env& env, const fs::path& path, const Ort::SessionOptions& options)
		: session(env, path.c_str(), options)
	{
		Ort::AllocatorWithDefaultOptions allocator;
		input = session.GetInputNameAllocated(0, allocator).get();
		output = session.GetOutputNameAllocated(0, allocator).get();
	}

	Ort::Value run(const cv::Mat& bgr, cv::Size size, int minWidth = 0)
	{
		cv::Mat resized;
		cv::resize(bgr, resized, size, 0, 0, cv::INTER_LINEAR);
		const int width = std::max(size.width, minWidth);
		const auto plane = static_cast<size_t>(width) * size.height;
		std::vector<float> data(3 * plane, 0.0f);
		for (int y = 0; y < size.height; ++y)
		{
			const auto* row = resized.ptr<cv::Vec3b>(y);
			for (int x = 0; x < size.width; ++x)
				for (int c = 0; c < 3; ++c)
					data[c * plane + y * width + x] = row[x][c] / 127.5f - 1.0f;
		}
		const std::array<int64_t, 4> shape{1, 3, size.height, width};
		auto memory = Ort::MemoryInfo::CreateCpu(OrtArenaAllocator, OrtMemTypeDefault);
		auto tensor = Ort::Value::CreateTensor<float>(memory, data.data(), data.size(), shape.data(), shape.size());
		const char* in = input.c_str();
		const char* out = output.c_str();
		auto results = session.Run(Ort::RunOptions{nullptr}, &in, &tensor, 1, &out, 1);
		return std::move(results.front());
	}
};

Ort::SessionOptions cpuOptions()
{
	Ort::SessionOptions options;
	options.SetIntraOpNumThreads(2);
	options.SetInterOpNumThreads(1);
	options.SetGraphOptimizationLevel(GraphOptimizationLevel::ORT_ENABLE_ALL);
	return options;
}

class Models
{
	Ort::Env env{ORT_LOGGING_LEVEL_WARNING, "ase-ocr"};
	Ort::SessionOptions options = cpuOptions();
	Network detector{env, assets() / detectorName, options};
	Network recognizer{env, assets() / recognizerName, options};
	std::vector<std::string> alphabet{""}; // CTC blank

public:
	Models()
	{
		Ort::AllocatorWithDefaultOptions allocator;
		auto characters = recognizer.session.GetModelMetadata().LookupCustomMetadataMapAllocated("character", allocator);
		if (!characters) throw std::runtime_error("PP-OCR model lacks character metadata");
		std::istringstream dict(characters.get());
		std::string symbol;
		while (std::getline(dict, symbol)) alphabet.push_back(symbol);
		alphabet.emplace_back(" ");
	}

	std::vector<cv::Rect> detect(const cv::Mat& image)
	{
		// UI text is horizontal. Use compact line boxes, mapped back to the input ROI.
		const double scale = std::min(1536.0 / std::max(image.cols, image.rows),
			std::max(1.0, std::min(3.0, 480.0 / std::min(image.cols, image.rows))));
		auto aligned = [scale](int length) { return std::max(1, cvRound(length * scale / 32)) * 32; };
		const cv::Size size(aligned(image.cols), aligned(image.rows));
		auto tensor = detector.run(image, size);
		const auto shape = tensor.GetTensorTypeAndShapeInfo().GetShape();
		if (shape != std::vector<int64_t>{1, 1, size.height, size.width})
			throw std::runtime_error("Unexpected PP-OCR detector shape");
		cv::Mat probability(size, CV_32F, tensor.GetTensorMutableData<float>());
		std::vector<std::vector<cv::Point>> contours;
		cv::findContours(probability > 0.3f, contours, cv::RETR_EXTERNAL, cv::CHAIN_APPROX_SIMPLE);
		std::vector<cv::Rect> boxes;
		for (const auto& contour : contours)
		{
			const auto box = cv::boundingRect(contour);
			if (box.width < 3 || box.height < 3 || cv::mean(probability(box))[0] < 0.45) continue;
			const double pad = 0.8 * box.area() / (box.width + box.height);
			const double sx = double(image.cols) / size.width, sy = double(image.rows) / size.height;
			cv::Rect bounds(cv::Point(cvFloor((box.x - pad) * sx), cvFloor((box.y - pad) * sy)),
				cv::Point(cvCeil((box.br().x + pad) * sx), cvCeil((box.br().y + pad) * sy)));
			bounds &= cv::Rect(0, 0, image.cols, image.rows);
			if (bounds.width >= 3 && bounds.height >= 3) boxes.push_back(bounds);
			if (boxes.size() >= 512) break;
		}
		std::sort(boxes.begin(), boxes.end(), [](const auto& a, const auto& b) {
			return a.y == b.y ? a.x < b.x : a.y < b.y;
		});
		return boxes;
	}

	OcrResult read(const cv::Mat& line, const cv::Rect& bounds)
	{
		const int width = std::clamp(cvCeil(48.0 * line.cols / line.rows), 1, 2048);
		auto tensor = recognizer.run(line, {width, 48}, 320);
		const auto shape = tensor.GetTensorTypeAndShapeInfo().GetShape();
		if (shape.size() != 3 || shape[0] != 1 || shape[2] != static_cast<int64_t>(alphabet.size()))
			throw std::runtime_error("Unexpected PP-OCR recognizer vocabulary");
		const float* row = tensor.GetTensorData<float>();
		OcrResult result;
		result.bounds = bounds;
		size_t previous = 0, count = 0;
		for (int64_t t = 0; t < shape[1]; ++t, row += alphabet.size())
		{
			const auto best = std::max_element(row, row + alphabet.size());
			const auto index = static_cast<size_t>(best - row);
			if (index != 0 && index != previous)
			{
				result.text += alphabet[index];
				result.score += *best;
				++count;
			}
			previous = index;
		}
		if (count) result.score /= count;
		return result;
	}
};

class NativeOcr final : public IOcrEngine
{
	std::mutex mutex;
	std::unique_ptr<Models> models;

public:
	bool isReady() const override { return nativeOcrAvailable(); }
	bool ensureReady() override
	{
		std::lock_guard<std::mutex> lock(mutex);
		if (!models)
		{
			if (!isReady()) throw std::runtime_error("Native OCR assets missing. Run tools/prepare_ocr.py before building");
			onnx::initialize();
			models = std::make_unique<Models>();
		}
		return true;
	}

	std::vector<OcrResult> recognize(const cv::Mat& image, const std::string&) override
	{
		if (image.empty() || image.depth() != CV_8U) throw std::invalid_argument("Expected an 8-bit OCR image");
		cv::Mat bgr;
		if (image.channels() == 1) cv::cvtColor(image, bgr, cv::COLOR_GRAY2BGR);
		else if (image.channels() == 4) cv::cvtColor(image, bgr, cv::COLOR_BGRA2BGR);
		else if (image.channels() == 3) bgr = image;
		else throw std::invalid_argument("Unsupported OCR channel count");
		ensureReady();
		std::vector<OcrResult> results;
		for (const auto& box : models->detect(bgr))
		{
			auto word = models->read(bgr(box), box);
			if (!word.text.empty()) results.push_back(std::move(word));
		}
		return results;
	}
};
} // namespace

bool nativeOcrAvailable()
{
	if (!fs::is_regular_file(onnx::runtimeFile())) return false;
	for (auto name : {detectorName, recognizerName})
		if (!fs::is_regular_file(assets() / name)) return false;
	return true;
}

std::shared_ptr<IOcrEngine> nativeOcrEngine()
{
	static auto engine = std::make_shared<NativeOcr>();
	return engine;
}
} // namespace ase
