# AutoScriptEngine

一个跨 **Windows** 与 **Ubuntu (Linux)** 的通用自动化脚本引擎（C++17 核心 + 可选 `pybind11` 扩展 + PySide6 多实例界面 + 插件化业务扩展）。

## 核心架构特点

- **彻底解耦引擎与具体游戏/业务**：C++ 核心引擎只提供通用原语（截图、ROI 模板匹配/多目标匹配、OCR、点击/长按/滑动、状态黑板 `ExecutionContext::state`、条件分支、子任务调用）。业务专属逻辑（如阴阳师结界卡扫描择优）作为外部插件放在 `plugins/` 下按名注册。
- **跨平台支持 (Windows + Ubuntu)**：
  - **Windows**：WGC (Windows Graphics Capture) / GDI 窗口采集与输入 + ADB
  - **Ubuntu**：X11 + XTest 窗口采集与输入（未安装 X11 开发库时自动降级为仅 ADB） + ADB
  - **OCR**：跨平台 TCP 客户端 + 共享 `OcrServicePool`（支持连接已有本地/远程 OCR 服务，或无副作用自动拉起本地 `PaddleOCR-json`）
- **真·多实例隔离**：按 `instanceKey` 独立管理停止信号（可立即打断休眠与轮询）、日志回调（不再劫持全局 `std::cout`）、帧缓存与设备连接。
- **统一的 v2 工作流 JSON 协议**：支持 `vars` 变量复用（`"$vars.xxx"`）、统一毫秒时间单位、字符串匹配算法名、归一化/像素自适应 ROI 与 `onFailure` 回退。

## 目录结构

```text
AutoScriptEngine/
├── CMakeLists.txt           # 统一跨平台 CMake 构建（Win + Ubuntu）
├── third_party/nlohmann/    # 单头文件 nlohmann/json（免外部 JSON 库配置）
├── include/ase/             # 公共 C++17 头文件
├── src/
│   ├── core/                # Types, Logger, Random, TaskControl, FrameCache, ExecutionContext
│   ├── controller/          # AdbController, CachedController, CaptureService, ControllerFactory
│   │   ├── win/             # Windows WGC / GDI 后端
│   │   └── linux/           # Ubuntu X11 / XTest 后端
│   ├── vision/              # TemplateCache, ROI 感知模板匹配, 多目标 NMS, 帧差检测
│   ├── ocr/                 # 跨平台 PaddleOCR TCP 客户端与服务池
│   ├── engine/              # ActionRegistry, BuiltinActions, TaskEngine
│   ├── cli/                 # 独立命令行执行器 ase_cli
│   └── python/              # pybind11 扩展模块 autoscript_engine
├── plugins/                 # 业务扩展插件（与核心引擎解耦）
│   └── jiejieka/plugin.py   # 阴阳师结界卡插件示例（注册 jiejieka.* 动作）
├── ui/                      # 跨平台 PySide6 多实例界面
├── tasks/                   # v2 工作流 JSON（start.json, JieJieKa.json）
├── configs/                 # 实例配置文件
├── tests/                   # C++ 单元测试（CTest）
├── vendor/                  # 第三方运行时目录（如 PaddleOCR，不纳入 Git）
└── task_ui.py               # Qt UI 启动入口
```

---

## 构建指南

### 1. Ubuntu (22.04 / 24.04)

安装系统依赖（如需编译 Python 扩展请同时安装 `python3-dev` 和 `pybind11`）：

```bash
sudo apt update
sudo apt install -y build-essential cmake libopencv-dev libx11-dev libxtst-dev adb
# 可选：如需编译 Python 扩展模块和启动 PySide6 UI
sudo apt install -y python3-dev python3-pip libxcb-cursor0
python3 -m pip install -r requirements.txt
```

编译与运行测试：

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j$(nproc)
ctest --test-dir build --output-on-failure
```

### 2. Windows (MSVC + Visual Studio 2022)

安装 OpenCV（例如通过 vcpkg 或官方预编译包），并安装 Python 依赖：

```powershell
python -m pip install -r requirements.txt
cmake -S . -B build -DOpenCV_DIR="C:/path/to/opencv/build"
cmake --build build --config Release
ctest --test-dir build -C Release --output-on-failure
```

> 若运行 Python UI 时 OpenCV DLL 不在系统 `PATH` 中，可设置环境变量 `OPENCV_BIN_DIR` 指向 OpenCV 的 `bin` 目录。

---

## 运行方式

### 命令行 (CLI)

```bash
./build/ase_cli --backends
./build/ase_cli --list-actions
./build/ase_cli --list-windows
./build/ase_cli --task tasks/start.json --config configs/config.json
```

### 图形界面 (PySide6 UI)

```bash
python3 task_ui.py
```

---

## 工作流 JSON (v2) 与插件开发

### 内置通用动作与识别器

- **识别器 (`recognizer.type`)**：`template`、`ocr`、`direct`
- **动作 (`action`)**：`noop`、`click`、`doubleClick`、`longClick`、`swipe`、`drag`、`waitFor`、`ocr`、`callTask`、`setVar`、`branch`

### 编写业务插件（示例：`plugins/my_game/plugin.py`）

新增 `plugins/<name>/plugin.py` 并导出 `register(engine)` 即可在启动时自动加载：

```python
def my_custom_action(ctx, step):
    params = step.get("params", {})
    matches = ctx.match_template_multi(params["template"], threshold=0.9, roi=params.get("roi"))
    if not matches:
        return {"ok": False}
    ctx.set_state("found_count", len(matches))
    ctx.click(matches[0]["x"], matches[0]["y"])
    return {"ok": True}

def register(engine):
    engine.register_action("my_game.find_and_click", my_custom_action)
```

随后在 `tasks/*.json` 的任意步骤中直接配置 `"action": "my_game.find_and_click"` 即可。参考 [plugins/jiejieka/plugin.py](plugins/jiejieka/plugin.py) 与 [tasks/JieJieKa.json](tasks/JieJieKa.json)。

---

## OCR 服务部署

引擎默认通过 TCP 连接 `127.0.0.1:8888`（兼容 `PaddleOCR-json` 协议，使用内存 `image_base64` 传输，无临时文件落盘）：
- 可将第三方 `PaddleOCR-json` 放置在 `vendor/PaddleOCR-json_v.1.3.1/`（已加入 `.gitignore`）由引擎自动按需拉起；
- 或在 Ubuntu / Docker 中独立启动兼容 TCP 服务的 OCR 进程，并在 `configs/config.json` 中配置 `ocr.host` / `ocr.port`（并将 `ocr.autoStart` 设为 `false`）。
