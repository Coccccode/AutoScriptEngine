# AutoScriptEngine 架构与核心知识整理

本文档沉淀了 **AutoScriptEngine v2** 的整体架构设计、跨平台实现机制、并发隔离模型与常见排障经验。

---

## 1. 系统分层架构

```mermaid
flowchart TD
    UI["PySide6 可视化工作台 (ui/)<br/>多实例管理 · 交互式画布 · 可视化流程编辑器 · 调度器"]
    Plugins["外部业务插件 (plugins/*/plugin.py)<br/>注册自定义 Action / Recognizer"]
    Validator["静态校验与 Schema (schemas/ + tools/validate_tasks.py)"]
    Bridge["pybind11 扩展层 (src/python/PyBridge.cpp)<br/>autoscript_engine · GIL 安全 · 退出自动清理"]

    subgraph Core["C++17 核心引擎 (ase_core)"]
        Engine["TaskEngine + ActionRegistry + BuiltinActions<br/>状态机 · $vars 展开 · Watchdog · EventBus"]
        Context["ExecutionContext<br/>黑板状态 state · 暂停/停止控制 · 失败诊断截图"]
        Vision["VisionEngine + TemplateCache<br/>ROI 整帧缩放 · Alpha 掩码 · HSV · Pixel · Composite"]
        OCR["OcrServicePool + PaddleOcrClient<br/>跨平台 TCP · image_base64 内存传输"]
        Ctrl["ControllerFactory + CachedController + CaptureService"]
    end

    subgraph Backends["跨平台设备后端"]
        Win["Windows<br/>WGC (D3D11 Staging 缓存) / GDI<br/>SendMessage / PostMessage / SendInput / 隐身后台"]
        Linux["Ubuntu / Linux<br/>X11 + XTest / Wayland (grim + ydotool)"]
        ADB["跨平台 ADB<br/>常驻持久 adb shell 管道 + screencap"]
    end

    UI --> Bridge
    UI --> Validator
    Plugins --> Bridge
    Bridge --> Engine
    Engine --> Context
    Context --> Vision
    Context --> OCR
    Context --> Ctrl
    Ctrl --> Win
    Ctrl --> Linux
    Ctrl --> ADB
```

---

## 2. 核心设计原则与关键问题解法

### 2.1 引擎与业务逻辑彻底解耦
- **反模式（旧版）**：将特定游戏玩法（如阴阳师结界卡的 `PriorityRecord`、跨区收集、滚动回放）硬编码进 C++ `TaskRunner`，导致核心类膨胀且无法复用。
- **v2 解法**：
  - C++ 核心只保留通用原语（7 种识别器 + 19 种动作 + 状态流转 + 按需 Watchdog）。
  - 通过 `ExecutionContext::state`（`nlohmann::json` 黑板）在步骤与插件间共享任意结构化数据。
  - 通过 `ActionRegistry::global()` 支持 C++ 与 Python 双向注册 `namespace.action_name`（如 `jiejieka.collect_cards`），UI 启动时自动扫描 `plugins/*/plugin.py` 并支持热重载。

### 2.2 多实例真隔离（线程安全）
| 资源 | 隔离键 | 关键机制 |
| :--- | :--- | :--- |
| 停止 / 暂停信号 | `instanceKey`（配置路径） | `TaskControl` 按实例维护独立 `StopState`（`mutex` + `condition_variable`）；`sleepInterruptible` 与 `waitIfPaused` 在收到停止时**毫秒级唤醒**，绝不阻塞等待超时。 |
| 日志输出 | `instanceKey` | `Logger::setCallback(key, cb)` 按实例路由，彻底移除全局 `std::cout.rdbuf()` 劫持，避免多线程悬空指针崩溃与日志串台。 |
| 步骤事件 | `instanceKey` | `EventBus::setCallback(key, cb)` 推送 `step_started` / `step_matched` / `step_failed` / `watchdog_triggered` 到 Qt 信号，驱动 UI 实时高亮。 |
| 帧缓存 | `instanceKey` | `FrameCache` 按实例维护 4 槽环形缓冲，输入和取帧按设备串行化。发送输入前清空缓存，避免继续使用旧画面。任务和预览独立持有采集服务，最后一个使用者退出时停止采集。 |
| OCR 服务 | `host:port` | `OcrServicePool` 多实例共享同一 OCR 守护进程，避免端口冲突与每次任务冷启动。 |

### 2.3 视觉识别关键细节
1. **ROI 缩放修正**：当步骤指定了 `roi` 裁剪区域时，模板缩放系数始终按 **`fullFrame.cols / baseWidth`** 计算（而非裁剪后的 `roi.cols / baseWidth`），避免小 ROI 下模板被误缩成极小图。
2. **模板缓存 (`TemplateCache`)**：按 `(path, preserveAlpha)` 缓存 `cv::Mat` 并校验文件 `mtime`，轮询时零磁盘 I/O，替换模板 PNG 后自动热生效。
3. **Alpha 透明掩码**：对圆角/异形图标开启 `"useMask": true`，自动提取 PNG Alpha 通道（`> 127`）作为 `cv::matchTemplate` 掩码（适配 `TM_SQDIFF` / `TM_CCORR_NORMED`）。
4. **失败诊断图**：步骤识别失败且开启 `saveFailureSnapshots` 时，自动在 `artifacts/failures/` 保存带黄色 ROI 框与红/绿候选框的标注图，方便定位阈值或 ROI 偏移问题。

### 2.4 跨平台采集与后台操作机制
- **Windows 窗口后端**：
  - **WGC (Windows Graphics Capture)**：缓存 D3D11 Staging 纹理，仅窗口尺寸变化时重建，30 FPS 下无频繁 GPU 内存抖动；支持窗口被完全遮挡时的真正后台截图。
  - **后台输入**：支持 `send_message`、`post_message`、`send_input`；在 `send_message`/`post_message` 模式下自动向目标子窗口补发局部 `WM_ACTIVATE(WA_ACTIVE)`，提升失焦窗口点击成功率。
  - **最小化处理**：Windows 原生最小化（`SW_MINIMIZE`）会暂停 DWM 合成导致截屏黑屏；框架提供两种解法：
    1. 检测到 `IsIconic` 时自动 `ShowWindow(SW_SHOWNOACTIVATE)` + `HWND_BOTTOM` 无焦点置底恢复；
    2. `set_window_stealth_background(hwnd, True)` 通过 `WS_EX_LAYERED`（`alpha=1`）+ 置底让窗口视觉隐身但保持 DWM 持续渲染；
    3. **模拟器推荐用 ADB 后端**：彻底最小化甚至收进托盘也 100% 正常工作。
- **Ubuntu (Linux) 后端**：
  - **X11 + XTest**：通过 `_NET_CLIENT_LIST` / `XQueryTree` 枚举窗口，`XGetImage` 截屏，`XTestFakeMotionEvent` / `XTestFakeButtonEvent` / `XTestFakeKeyEvent` 注入键鼠输入。
  - **Wayland 回退**：检测 `WAYLAND_DISPLAY` 时调用 `grim` / `gnome-screenshot` 截屏、`ydotool` 注入输入。
- **ADB 常驻 Shell 通道**：
  - 通过持久化 `adb shell` 管道直接写入 `input tap / swipe / keyevent / text`，发送前检查设备连接，管道断开后尝试重连或回退单次命令。持久管道写入成功只表示命令已提交。

### 2.5 pybind11 生命周期与 GIL 安全
- 耗时 C++ 操作（`run_task`、`capture_png`、`test_step`、点击/滑动/休眠）均使用 `py::gil_scoped_release` 释放 GIL，保证 PySide6 界面流畅。
- Python 回调（自定义 Action、Recognizer、LogCallback、EventCallback）执行前通过 `py::gil_scoped_acquire` 重新获取 GIL。
- 模块注册了 `_cleanup` `py::capsule`，在 Python 解释器 `Py_Finalize()` 前自动注销所有保存在静态 `ActionRegistry` / `EventBus` / `Logger` 中的 `py::function`，彻底避免退出时 GIL 析构崩溃。

- 设备注册表只在持有 GIL 时访问。任务、截图和步骤测试在释放 GIL 前获取共享设备快照，使用中拒绝更换配置。关闭时先请求停止，待活动操作退出后再释放设备、OCR 服务和回调。
