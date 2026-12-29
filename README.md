# AutoScriptEngine

一个跨 **Windows** 与 **Ubuntu (Linux)** 的通用自动化脚本引擎（C++17 核心 + `pybind11` 扩展 + PySide6 多实例可视化工作台 + 插件化业务扩展）。

使用前请阅读 [配置隔离与运行包说明](docs/RELEASE.md) 和 [工作流指南](docs/WORKFLOW_GUIDE.md)。编辑器按 F9 切换断点，调试时用 F10 单步、F5 继续。

## 2.2 快速体验

桌面包内置 C++ OCR。请保留 `vendor/ocr` 目录。运行 `./ase_cli --ocr-check` 可在本地识别测试文字。Windows 使用 `.\ase_cli.exe --ocr-check`。

工作流编辑器提供“页面导航图”和“离线回放”。打开 [示例任务](examples/shop/recover.json)，选择 [四帧录制](examples/shop/recovery_frames.json) 即可验证导航、关闭公告与继续等待。详见 [页面图、异常恢复与 Python SDK](docs/SDK_REPLAY.md)。

## 核心特性

### 1. 通用自动化引擎（与具体业务彻底解耦）
- **7 种内置识别器 (`recognizer.type`)**：
  - `template`：支持按整帧基准宽度 `baseWidth` 缩放、PNG Alpha 透明掩码匹配（`useMask`）、灰度匹配（`grayscale`）与 `TemplateCache` 自动热刷新
  - `multi_template`：多目标 NMS 匹配并将结果列表存入上下文状态 `ctx.state`
  - `ocr` 通过 C++ 和 ONNX Runtime CPU 直接运行 PP-OCRv4 检测与识别，支持中英文、数字、子串和正则匹配。也可选用外部 TCP 服务。
  - `color`：HSV 颜色范围占比检测（支持色调环绕）
  - `pixel`：多点 RGB 容差极速状态检测（<0.1ms）
  - `composite`：`allOf` / `anyOf` / `not` 组合条件识别
  - `direct`：固定坐标、比例坐标或随机矩形区域
  - 任意识别器均支持 `"invert": true` 取反（方便等待加载/弹窗消失）
- **19 种内置通用动作 (`action`)**：
  `goto`、`noop`、`click`（支持 `offset` 偏移与 `repeat` 连点）、`doubleClick`、`longClick`、`swipe`、`drag`、`waitFor`、`waitVanish`、`ocr`、`keyPress`、`inputText`、`callTask`、`setVar`、`branch`、`loop`、`screenshot`、`log`（支持 `${state.xxx}` 插值）、`stop`
- **[拟人化输入](docs/WORKFLOW_GUIDE.md#拟人化输入)** 在“实例设置 → 拟人化”选择轻快、自然或舒缓，桌面轨迹支持默认 ONNX 模型、Mousecrack Standard 和贝塞尔曲线。可预览移动节奏并开启点击前移动。运行 `./ase_cli --trajectory-check` 可验证模型。
- **[页面导航与局部异常](docs/NAVIGATION.md)** 支持共享页面与识别器、最短路径导航、同帧判断 `exceptions` 和 `next`，以及指定步骤的 Watchdog。见[商店示例](examples/shop/tasks/inspect.json)。
- **全局异常拦截器 (`watchdogs`)**：按 `priority` 优先级周期巡检或在步骤失败时触发（如自动处理断线重连、随机邀请弹窗），恢复后无缝继续原步骤。
- **插件化业务扩展**：具体业务流程以独立 Python 插件形式放置在 `plugins/` 目录下注册自定义 Action / Recognizer，共享 `ExecutionContext::state` 黑板状态，核心引擎零硬编码。
- **真·多实例隔离与诊断**：按 `instanceKey` 隔离停止/暂停恢复信号、事件总线（`EventBus`）、日志回调、帧缓存；步骤失败时自动保存带 ROI 与候选框标注的诊断图到 `artifacts/failures/`。

### 2. 跨平台后端（Windows + Ubuntu）
- **Windows**：WGC (Windows Graphics Capture，复用 D3D11 staging 纹理) / GDI `PrintWindow` 截屏；支持 `send_message` / `post_message` / `send_input` 三种输入模式；支持失焦窗口 `WM_ACTIVATE` 后台点击、最小化窗口无焦点恢复（`SW_SHOWNOACTIVATE` + `HWND_BOTTOM`）与隐身后台模式（`WS_EX_LAYERED` `alpha=1` 保持 DWM 持续渲染）。
- **Ubuntu (Linux)**：X11 `XComposite` 遮挡穿透后台截屏 + `XSendEvent`（后台不劫持鼠标）/ `XTest`（前台硬件）双输入模式；Wayland 回退后端（`grim`/`gnome-screenshot` + `ydotool`）；窗口后端不可用时报告错误，使用 ADB 需明确选择该模式。
- **ADB（双平台通用）**：常驻持久 `adb shell` 交互管道（大幅降低单次点击/滑动延迟，断线自动重连）+ 目标内点击偏移与直线滑动时长浮动，模拟器彻底最小化或藏入托盘亦可全程后台运行。

### 3. PySide6 可视化工作台 (`ui/`)
- **Apple / macOS 风格现代界面**：左侧实例导航栏 + 无框微浮雕圆角卡片 + 暗色/亮色主题切换 + 系统托盘最小化。
- **可视化 JSON 流程编辑器**：节点画布直接拖线连接（`next` / `onFailure`）、点选删线、60 步撤销/重做（`Ctrl+Z`/`Ctrl+Y`）、下游子图一键折叠与展开、表单属性面板、变量与 Watchdog 管理及实时校验。
- **交互式预览画布**：1:1 原始分辨率画面预览，悬停实时显示像素/比例坐标、拖框选取 ROI 一键复制或导入流程编辑器、按 `baseWidth` 自动归一化保存模板 PNG、测试步骤直接叠加命中绿框与 OCR 文本框。
- **调试与调度**：步骤执行实时高亮（运行中/命中分数与耗时/失败）、暂停/恢复、从选中步骤运行、任务队列（Playlist）与每日/间隔定时调度、插件热重载与按级别着色的可搜索日志过滤。

### 4. JSON Schema、知识文档与双平台 CI
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)（架构分层、多实例隔离、跨平台后端与后台操作机制）
- [docs/WORKFLOW_GUIDE.md](docs/WORKFLOW_GUIDE.md)（v2 工作流 JSON 全字段速查与 Python 插件开发手册）
- [schemas/task.schema.json](schemas/task.schema.json) 与 [schemas/config.schema.json](schemas/config.schema.json) 提供 VS Code 字段补全与校验。
- [tools/validate_tasks.py](tools/validate_tasks.py) 静态检查 JSON 语法、`$vars` 引用、悬空步骤跳转与缺失模板图。
- [.github/workflows/ci.yml](.github/workflows/ci.yml) 在 `ubuntu-latest` 与 `windows-latest` 自动构建并运行 C++ 测试、任务校验和插件检查。Ubuntu 还运行虚拟 X11 输入测试与离屏 Qt 测试。

---

## 构建与运行

### Ubuntu (22.04 / 24.04)

```bash
sudo apt update
sudo apt install -y build-essential cmake libopencv-dev libx11-dev libxtst-dev libxcomposite-dev xvfb xauth adb
# 如需编译 Python 扩展模块和启动 PySide6 UI
sudo apt install -y python3-dev python3-pip libxcb-cursor0
python3 -m pip install -r requirements.txt
python3 tools/prepare_ocr.py

cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j$(nproc)
ctest --test-dir build --output-on-failure
python3 tools/validate_tasks.py
QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests -p "test_*.py"
./build/ase_cli --task self_check
python3 task_ui.py
```

### Windows (MSVC / Visual Studio 2022)

```powershell
python -m pip install -r requirements.txt
python tools/prepare_ocr.py
cmake -S . -B build -DOpenCV_DIR="C:/path/to/opencv/build"
cmake --build build --config Release
ctest --test-dir build -C Release --output-on-failure
python tools/validate_tasks.py
python task_ui.py
```

> 若运行 Python UI 时 OpenCV DLL 不在系统 `PATH` 中，可设置环境变量 `OPENCV_BIN_DIR` 指向 OpenCV 的 `bin` 目录。

## 首次运行与本地配置

- 在项目根目录使用 [self_check.json](tasks/self_check.json) 验证变量、分支和结束状态。该任务不需要图片，也不发送鼠标或键盘输入。其他示例依赖本地模板，使用前请检查校验器列出的缺图警告。
- 实例配置需要指定 controlMode 或兼容字段 controlType。读取失败时跳过损坏的实例并保留原文件。配置变更采用原子替换，上一版保存在同目录的 .json.bak 文件中。关闭工作台后可用备份恢复。
- 后台模式需指定有效目标窗口。X11 桌面级输入需要显式选择 send_input。Wayland 的 ydotool 仅支持全局输入，指定窗口时会拒绝发送。X11 文本接口遇到不支持的非 ASCII 字符会报告错误。
- 停止会阻止后续命令。已经提交的系统输入、设备命令和正在进行的网络调用可能需要时间结束。重要步骤可添加后续画面识别，验证实际操作结果。
