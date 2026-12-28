## 下载与启动

- **Windows x64** 下载 `win-amd64-desktop.zip`，完整解压后运行 `AutoScriptEngine.exe`。包含 OpenCV，系统需具备 Microsoft Visual C++ x64 运行库。
- **Linux x86_64** 下载 `linux-x86_64-desktop.tar.gz`，在 Ubuntu 24.04 上解压后运行 `./AutoScriptEngine`。需安装系统运行库，可执行 `sudo apt install libopencv-imgcodecs-dev libxtst6 libxcomposite1 libegl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-shape0 libxcb-xinerama0 libxcb-xkb1 libxcb-image0 libxcb-render-util0`。

两个桌面包均提供 Python、Qt、命令行工具、示例任务及 SHA-256 校验文件。启动时请保留同目录下的 `_internal` 文件夹。ADB 和 OCR 服务按需单独安装，详见包内 `docs/RELEASE.md`。

## 本版功能

- 工作流编辑器支持参数保留、实时校验、F9 断点、F10 单步和 F5 继续。
- 引擎支持 Watchdog 恢复、按步骤重试、OCR 缓存与暂停后重新识别。
- 实例配置隔离并自动备份。首次使用可运行 `self_check.json`，它不会发送鼠标或键盘输入。其他示例需要自行提供模板图片。
