#pragma once

#include <filesystem>

namespace ase::onnx
{
const std::filesystem::path& moduleDirectory();
const std::filesystem::path& runtimeFile();
// Must be called before constructing any ORT objects. Shared across OCR and gestures.
void initialize();
}
