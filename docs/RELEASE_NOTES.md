## 下载与启动

- **Windows x64** 下载 `win-amd64-desktop.zip`，完整解压后运行 `AutoScriptEngine.exe`。包含 OpenCV，系统需具备 Microsoft Visual C++ x64 运行库。
- **Linux x86_64** 下载 `linux-x86_64-desktop.tar.gz`，在 Ubuntu 24.04 上解压后运行 `./AutoScriptEngine`。需安装系统运行库，可执行 `sudo apt install libopencv-imgcodecs-dev libxtst6 libxcomposite1 libegl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-shape0 libxcb-xinerama0 libxcb-xkb1 libxcb-image0 libxcb-render-util0`。

两个桌面包均提供 Python、Qt、命令行工具、示例任务及 SHA-256 校验文件。启动时请保留同目录下的 `_internal` 文件夹。内置 OCR 需要保留 vendor/ocr 目录，使用 ADB 时需另行安装，详见包内 `docs/RELEASE.md`。

## 本版功能

- 桌面拟人化新增 Mousecrack Standard，可在实例设置中预览移动轨迹和节奏。使用原有配置时仍选用默认模型。
- 2.2 桌面包直接在 C++ 中运行 PP-OCRv4，包含 ONNX Runtime CPU 和中英文识别模型。默认识别不启动服务、不监听端口。
- 新增页面图、有限次数的异常恢复、Python SDK 和离线回放。参见包内 `docs/SDK_REPLAY.md`。
- 2.1 支持共享项目和 `goto` 页面导航，自动选择最短路径并确认实际到达的页面。
- `when`、`next` 和 `exceptions` 共用截图。Watchdog 可以限定步骤和轮询间隔。配置示例见包内 `docs/NAVIGATION.md` 和 `examples/shop/`。
- 工作流编辑器支持参数保留、实时校验、F9 断点、F10 单步和 F5 继续。
- 引擎支持 Watchdog 恢复、按步骤重试、OCR 缓存与暂停后重新识别。
- 实例配置隔离并自动备份。首次使用可运行 `self_check.json`，它不会发送鼠标或键盘输入。旧版图像识别示例需要自行提供模板图片。
