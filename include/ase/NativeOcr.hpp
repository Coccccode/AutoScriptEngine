#pragma once

#include <memory>
#include "ase/IOcrEngine.hpp"

namespace ase
{
// In-process CPU inference. No network requests or subprocesses.
bool nativeOcrAvailable();
std::shared_ptr<IOcrEngine> nativeOcrEngine();
} // namespace ase
