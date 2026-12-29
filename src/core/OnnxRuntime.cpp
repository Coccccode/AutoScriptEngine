#include "OnnxRuntime.hpp"

#include <mutex>
#include <stdexcept>
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <dlfcn.h>
#endif

#define ORT_API_MANUAL_INIT
#include <onnxruntime/onnxruntime_cxx_api.h>

namespace ase::onnx
{
namespace fs = std::filesystem;
#ifdef _WIN32
constexpr auto runtimeName = "onnxruntime.dll";
#else
constexpr auto runtimeName = "libonnxruntime.so.1.23.2";
#endif

// Locate the CLI or extension that owns this implementation, independently
// of the current working directory or the path of a user-supplied task.
static fs::path locateModule()
{
	static int anchor;
#ifdef _WIN32
	HMODULE module = nullptr;
	if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
		reinterpret_cast<LPCWSTR>(&anchor), &module)) throw std::runtime_error("Cannot locate ASE module");
	std::wstring path(32768, L'\0');
	const auto length = GetModuleFileNameW(module, path.data(), static_cast<DWORD>(path.size()));
	if (!length || length >= path.size()) throw std::runtime_error("Invalid ASE module path");
	path.resize(length);
	return fs::path(path).parent_path();
#else
	Dl_info info{};
	if (!dladdr(&anchor, &info) || !info.dli_fname) throw std::runtime_error("Cannot locate ASE module");
	return fs::canonical(info.dli_fname).parent_path();
#endif
}

const fs::path& moduleDirectory()
{
	static const auto dir = locateModule();
	return dir;
}

const fs::path& runtimeFile()
{
	static const auto path = moduleDirectory() / "vendor" / "ocr" / runtimeName;
	return path;
}

static void loadRuntime()
{
	const auto& file = runtimeFile();
	// Hold this library for the module lifetime. ORT allocators and sessions
	// may still use the API during static destruction.
#ifdef _WIN32
	static const auto handle = LoadLibraryExW(file.c_str(), nullptr,
		LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
	auto getApi = handle ? reinterpret_cast<decltype(&OrtGetApiBase)>(GetProcAddress(handle, "OrtGetApiBase")) : nullptr;
#else
	static const auto handle = dlopen(file.c_str(), RTLD_LOCAL | RTLD_NOW);
	auto getApi = handle ? reinterpret_cast<decltype(&OrtGetApiBase)>(dlsym(handle, "OrtGetApiBase")) : nullptr;
#endif
	const auto* api = getApi ? getApi()->GetApi(ORT_API_VERSION) : nullptr;
	if (!api) throw std::runtime_error("Cannot load ONNX Runtime from " + file.u8string());
	Ort::InitApi(api);
}

void initialize()
{
	static std::once_flag once;
	std::call_once(once, loadRuntime);
}
} // namespace ase::onnx
