#ifdef _WIN32

#define _SILENCE_EXPERIMENTAL_COROUTINE_DEPRECATION_WARNINGS
#include "WindowsGraphicsCapture.hpp"

#include <chrono>
#include <cstring>
#include <mutex>
#include <thread>

#include <d3d11.h>
#include <dxgi1_2.h>
#include <inspectable.h>
#include <windows.graphics.capture.interop.h>
#include <windows.graphics.directx.direct3d11.interop.h>
#include <winrt/Windows.Foundation.h>
#include <winrt/Windows.Graphics.Capture.h>
#include <winrt/Windows.Graphics.DirectX.h>
#include <winrt/Windows.Graphics.DirectX.Direct3D11.h>
#include <winrt/base.h>
#include <opencv2/imgproc.hpp>

namespace ase
{

namespace
{
namespace capture = winrt::Windows::Graphics::Capture;
namespace directx = winrt::Windows::Graphics::DirectX;
namespace d3d11 = winrt::Windows::Graphics::DirectX::Direct3D11;

extern "C" HRESULT __stdcall CreateDirect3D11DeviceFromDXGIDevice(
	IDXGIDevice* dxgiDevice,
	IInspectable** graphicsDevice);

capture::GraphicsCaptureItem createCaptureItemForWindow(HWND hwnd)
{
	auto factory = winrt::get_activation_factory<capture::GraphicsCaptureItem>();
	auto interop = factory.as<IGraphicsCaptureItemInterop>();

	capture::GraphicsCaptureItem item = nullptr;
	winrt::check_hresult(interop->CreateForWindow(
		hwnd,
		winrt::guid_of<capture::GraphicsCaptureItem>(),
		winrt::put_abi(item)));
	return item;
}
} // namespace

struct WindowsGraphicsCapture::Impl
{
	std::mutex mutex;
	winrt::com_ptr<ID3D11Device> d3dDevice;
	winrt::com_ptr<ID3D11DeviceContext> d3dContext;
	d3d11::IDirect3DDevice winrtDevice = nullptr;

	HWND currentHwnd = nullptr;
	capture::GraphicsCaptureItem item = nullptr;
	capture::Direct3D11CaptureFramePool framePool = nullptr;
	capture::GraphicsCaptureSession session = nullptr;

	// Cached staging texture to avoid reallocating GPU memory on every frame
	winrt::com_ptr<ID3D11Texture2D> stagingTexture;
	UINT stagingWidth = 0;
	UINT stagingHeight = 0;
	DXGI_FORMAT stagingFormat = DXGI_FORMAT_UNKNOWN;

	Impl()
	{
		try
		{
			winrt::init_apartment(winrt::apartment_type::multi_threaded);
		}
		catch (const winrt::hresult_error& err)
		{
			if (err.code() != RPC_E_CHANGED_MODE)
			{
				throw;
			}
		}

		UINT flags = D3D11_CREATE_DEVICE_BGRA_SUPPORT;
		D3D_FEATURE_LEVEL levels[] = {
			D3D_FEATURE_LEVEL_11_1,
			D3D_FEATURE_LEVEL_11_0,
			D3D_FEATURE_LEVEL_10_1,
			D3D_FEATURE_LEVEL_10_0
		};
		D3D_FEATURE_LEVEL selected{};

		winrt::check_hresult(D3D11CreateDevice(
			nullptr,
			D3D_DRIVER_TYPE_HARDWARE,
			nullptr,
			flags,
			levels,
			static_cast<UINT>(std::size(levels)),
			D3D11_SDK_VERSION,
			d3dDevice.put(),
			&selected,
			d3dContext.put()));

		auto dxgiDevice = d3dDevice.as<IDXGIDevice>();
		winrt::com_ptr<IInspectable> inspectable;
		winrt::check_hresult(CreateDirect3D11DeviceFromDXGIDevice(dxgiDevice.get(), inspectable.put()));
		winrtDevice = inspectable.as<d3d11::IDirect3DDevice>();
	}

	~Impl()
	{
		closeSession();
	}

	void closeSession()
	{
		if (session != nullptr)
		{
			session.Close();
			session = nullptr;
		}
		if (framePool != nullptr)
		{
			framePool.Close();
			framePool = nullptr;
		}
		item = nullptr;
		currentHwnd = nullptr;
		stagingTexture = nullptr;
		stagingWidth = 0;
		stagingHeight = 0;
		stagingFormat = DXGI_FORMAT_UNKNOWN;
	}

	bool ensureSession(HWND hwnd)
	{
		if (hwnd == nullptr || !IsWindow(hwnd)) return false;
		if (session != nullptr && framePool != nullptr && currentHwnd == hwnd) return true;

		closeSession();
		item = createCaptureItemForWindow(hwnd);
		const auto size = item.Size();
		if (size.Width <= 0 || size.Height <= 0) return false;

		framePool = capture::Direct3D11CaptureFramePool::CreateFreeThreaded(
			winrtDevice,
			directx::DirectXPixelFormat::B8G8R8A8UIntNormalized,
			2,
			size);
		session = framePool.CreateCaptureSession(item);
		session.IsCursorCaptureEnabled(false);
		session.StartCapture();
		currentHwnd = hwnd;
		return true;
	}

	void ensureStagingTexture(const D3D11_TEXTURE2D_DESC& desc)
	{
		if (stagingTexture &&
			stagingWidth == desc.Width &&
			stagingHeight == desc.Height &&
			stagingFormat == desc.Format)
		{
			return;
		}

		D3D11_TEXTURE2D_DESC stagingDesc = desc;
		stagingDesc.BindFlags = 0;
		stagingDesc.MiscFlags = 0;
		stagingDesc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
		stagingDesc.Usage = D3D11_USAGE_STAGING;

		stagingTexture = nullptr;
		winrt::check_hresult(d3dDevice->CreateTexture2D(&stagingDesc, nullptr, stagingTexture.put()));
		stagingWidth = desc.Width;
		stagingHeight = desc.Height;
		stagingFormat = desc.Format;
	}

	cv::Mat capture(HWND hwnd)
	{
		if (!ensureSession(hwnd)) return {};

		capture::Direct3D11CaptureFrame frame = nullptr;
		for (int i = 0; i < 20; ++i)
		{
			frame = framePool.TryGetNextFrame();
			if (frame != nullptr) break;
			std::this_thread::sleep_for(std::chrono::milliseconds(15));
		}
		if (frame == nullptr) return {};

		auto surface = frame.Surface();
		auto access = surface.as<::Windows::Graphics::DirectX::Direct3D11::IDirect3DDxgiInterfaceAccess>();

		winrt::com_ptr<ID3D11Texture2D> frameTexture;
		winrt::check_hresult(access->GetInterface(winrt::guid_of<ID3D11Texture2D>(), frameTexture.put_void()));

		D3D11_TEXTURE2D_DESC desc{};
		frameTexture->GetDesc(&desc);
		if (desc.Width == 0 || desc.Height == 0) return {};

		ensureStagingTexture(desc);
		d3dContext->CopyResource(stagingTexture.get(), frameTexture.get());

		D3D11_MAPPED_SUBRESOURCE mapped{};
		winrt::check_hresult(d3dContext->Map(stagingTexture.get(), 0, D3D11_MAP_READ, 0, &mapped));

		cv::Mat bgra(static_cast<int>(desc.Height), static_cast<int>(desc.Width), CV_8UC4);
		for (UINT y = 0; y < desc.Height; ++y)
		{
			std::memcpy(
				bgra.ptr(static_cast<int>(y)),
				static_cast<const unsigned char*>(mapped.pData) + y * mapped.RowPitch,
				desc.Width * 4);
		}
		d3dContext->Unmap(stagingTexture.get(), 0);

		cv::Mat bgr;
		cv::cvtColor(bgra, bgr, cv::COLOR_BGRA2BGR);
		return bgr;
	}
};

WindowsGraphicsCapture::WindowsGraphicsCapture()
{
	try
	{
		m_impl = std::make_unique<Impl>();
	}
	catch (...)
	{
		m_impl.reset();
	}
}

WindowsGraphicsCapture::~WindowsGraphicsCapture() = default;

bool WindowsGraphicsCapture::isAvailable() const
{
	return m_impl != nullptr;
}

cv::Mat WindowsGraphicsCapture::capture(HWND hwnd)
{
	if (!m_impl || hwnd == nullptr || !IsWindow(hwnd)) return {};
	try
	{
		std::lock_guard<std::mutex> lock(m_impl->mutex);
		return m_impl->capture(hwnd);
	}
	catch (...)
	{
		return {};
	}
}

} // namespace ase

#endif // _WIN32
