# 工作流 JSON (v2) 与插件开发手册

本文档提供 **AutoScriptEngine v2** 工作流配置字段速查、Watchdog 写法与 Python 插件开发规范。完整字段约束见 [schemas/task.schema.json](../schemas/task.schema.json) 与 [schemas/config.schema.json](../schemas/config.schema.json)。

使用 `goto`、共享项目、`when`、`exceptions` 或按需 Watchdog 时，请先阅读[页面导航与局部异常](NAVIGATION.md)。这些字段需要 2.1 版引擎。

---

## 1. 任务文件顶层结构 (`tasks/*.json`)

```json
{
  "$schema": "../schemas/task.schema.json",
  "schemaVersion": 2,
  "name": "ExampleTask",
  "description": "任务说明",
  "entry": "step_1",
  "maxIterations": 2000,
  "defaults": {
    "timeoutMs": 10000,
    "intervalMs": 500,
    "ocrConfig": "config_chinese.txt",
    "baseWidth": 1280,
    "watchdogIntervalSteps": 5
  },
  "vars": {
    "main_roi": { "x": 0.1, "y": 0.2, "w": 0.5, "h": 0.6 }
  },
  "watchdogs": [
    {
      "name": "reconnect_popup",
      "priority": 100,
      "cooldownMs": 3000,
      "recognizer": { "type": "ocr", "text": "重新连接", "minScore": 0.6 },
      "action": "click",
      "afterDelayMs": 1500
    }
  ],
  "steps": {
    "step_1": { "...": "..." }
  }
}
```

- **变量引用**：在 `steps` 或 `watchdogs` 中任意位置写入 `"$vars.<key>"`，加载时自动递归展开为 `vars[key]` 的完整值，消除重复配置。
- **ROI 坐标规则**：`{ "x": 0.16, "y": 0.23, "w": 0.33, "h": 0.62 }` 所有值在 `[0, 1]` 时自动按画面比例计算；大于 `1` 时按像素计算（也支持显式 `"unit": "px"` 或 `"unit": "ratio"`）。

---

## 2. 内置识别器 (`recognizer`) 速查

任意识别器均可附加 `"invert": true`（取反：未匹配时视为成功）。

| `type` | 核心字段 | 适用场景 |
| :--- | :--- | :--- |
| `template` | `template`, `threshold` (0.89), `method` (`ccoeff_normed`/`ccorr_normed`/`sqdiff_normed`), `useMask`, `grayscale`, `baseWidth`, `roi` | 图标、按钮、卡片匹配 |
| `multi_template` | 同 `template` + `minDistance` (24), `minCount` (1), `saveAs` (`_lastMultiMatches`) | 列表多目标计数与批量定位 |
| `ocr` | `text`, `minScore` (0.5), `regex` (false), `ocrConfig`, `roi` | 文字按钮、弹窗标题、数值识别 |
| `color` | `lower`: `[H,S,V]`, `upper`: `[H,S,V]`, `minRatio` (0.05), `roi` | 按钮灰态/亮态、血条、加载黑屏 |
| `pixel` | `points`: `[{x, y, rgb:[R,G,B], tolerance:15}]`, `matchAll` (true), `minMatches` | 极速 (<0.1ms) 固定特征点界面判定 |
| `composite` | `allOf`: `[...]`, `anyOf`: `[...]`, `not`: `{...}` | 同一帧上做多条件逻辑组合 |
| `direct` | `x`, `y` 或 `box`: `[x1, y1, x2, y2]`, `random` (true) | 固定点或随机区域点击 |

---

## 3. 内置动作 (`action`) 与步骤控制字段速查

### 常用步骤控制字段
- `description`：步骤说明（输出到日志与可视化节点）
- `enabled` (`true`)：设为 `false` 时跳过本步直接走 `next`
- `timeoutMs` / `intervalMs`：覆盖 `defaults` 中的识别超时与轮询间隔
- `beforeDelayMs` / `afterDelayMs`：执行前/后可打断延时（毫秒）
- `retries` (`0`) / `retryDelayMs` (`0`)：失败时本步自动重试次数
- `next` 指定正常候选。没有进入条件和局部异常时，依次尝试动作。
- `when` 指定候选的进入条件。`exceptions` 指定局部异常候选。启用条件后在同一轮截图中优先检查局部异常，再检查正常候选，执行首个命中的动作。
- `onTimeout` / `onFailure`：识别超时优先走前者，其他失败走后者。未配置超时分支时可使用失败分支。
- `tags`：步骤分类标签数组

模板丢失、OCR 不可用和 ROI 越界会报告失败。反向识别和等待消失仅在有效识别返回未命中时成功。暂停后已过期的目标不会直接用于输入，必要时可配置单步重试。停止信号阻止后续输入，已经送入操作系统的命令无法撤回。

Watchdog 通过 defaults.watchdogIntervalSteps 设置巡检间隔，默认每 5 步检查。兼容旧版根级同名字段，根级优先。处理动作失败时不报告恢复成功。

### 19 种内置动作
| `action` | 关键参数 / 字段 | 说明 |
| :--- | :--- | :--- |
| `goto` | `params.page`, `params.maxHops` (12) | 自动导航并确认目标页面 |
| `noop` | `delayMs` | 空操作 + 延时 |
| `click` | `recognizer`, `offset: [dx, dy]`, `repeat`, `repeatIntervalMs` | 识别并单击（支持偏移与连点） |
| `doubleClick` | `recognizer`, `offset` | 识别并双击 |
| `longClick` | `recognizer`, `durationMs` (1000), `offset` | 识别并长按 |
| `waitFor` | `recognizer`, `timeoutMs` | 等待目标出现（不点击） |
| `waitVanish` | `recognizer`, `timeoutMs` | 等待目标消失 |
| `swipe` / `drag` | `params.from: [x1,y1]`, `params.to: [x2,y2]`, `params.durationMs`, `params.jitter` | 桌面支持默认 ONNX、Mousecrack Standard 和贝塞尔曲线，ADB 使用直线 |
| `ocr` | `recognizer`, `saveAs`, `click` (false) | 识别文字并存入 `state[saveAs]`，可选点击 |
| `keyPress` | `params.key` (`enter`/`esc`/`back`/`home`/`tab`/`space`/`up`...) | 发送按键 |
| `inputText` | `params.text`, `params.clearFirst` | 输入文本 |
| `setVar` | `params.key`, `params.value` | 写入状态黑板变量 |
| `branch` | `var`+`equals` 或 `recognizer`, `onTrue`, `onFalse` | 条件分支跳转 |
| `loop` | `params.count`, `params.id`, `body`, `next` | 循环执行 `body` 指定次数后走 `next` |
| `callTask` | `params.file`, `params.entry` | 调用子任务 JSON 文件（最大深度 16） |
| `screenshot` | `params.path` / `params.tag`, `params.roi` | 手动保存截图 |
| `log` | `params.message` (支持 `${state.xxx}`), `params.level` | 输出格式化日志 |
| `stop` | `params.success` (true), `params.message` | 立即结束当前任务 |

---

## 4. 编写业务插件 (`plugins/<name>/plugin.py`)

在 `plugins/` 下新建目录并放置 `plugin.py`，导出 `register(engine)` 即可自动加载（支持 UI 内一键热重载）：

```python
def my_action(ctx, step):
    params = step.get("params") or {}
    # 1. 读取/写入黑板状态
    count = int(ctx.get_state("my.count", 0))
    # 2. 调用 C++ 引擎的视觉/OCR/控制原语
    matches = ctx.match_template_multi(
        template_path=params["template"],
        threshold=0.92,
        roi=params.get("roi"),
        use_mask=False,
    )
    if not matches:
        return {"ok": False}

    ctx.click(matches[0]["x"], matches[0]["y"])
    ctx.set_state("my.count", count + 1)
    ctx.log(f"clicked #{count + 1} at ({matches[0]['x']}, {matches[0]['y']})")
    # 可选：返回 {"ok": True, "next": ["custom_step"]} 动态指定下一步
    return {"ok": True}

def register(engine):
    engine.register_action("my_plugin.my_action", my_action)
```

### `ctx` (`ExecutionContext`) 常用方法速查
- **控制**：`screen_size()`, `click(x, y)`, `double_click(x, y)`, `long_click(x, y, duration_ms)`, `swipe(...)`, `drag(...)`, `key_press(key)`, `input_text(text)`
- **视觉与 OCR**：`match_template(...)`, `match_template_multi(...)`, `match_color(lower_hsv, upper_hsv, min_ratio, roi)`, `ocr(roi, ocr_config)`, `wait_resolve_recognizer(spec, timeout_ms, interval_ms)`
- **帧差检测**：`snapshot_frame(slot)`, `diff_from_snapshot(slot)`
- **状态与流程**：`get_state(key, default)`, `set_state(key, value)`, `should_stop()`, `sleep_ms(ms)`, `log(msg, level)`

---

## 5. 静态校验与可视化编辑

- 命令行批量校验所有任务：
  ```bash
  python3 tools/validate_tasks.py
  ```
- 在 PySide6 主界面点击顶部 **「流程编辑器」** 可直接可视化查看节点连线、拖拽排版、表单编辑步骤/识别器/Watchdog，并一键导入主界面预览画布上框选的 ROI。

## 断点和重试

选中节点按 F9，或右键添加断点。红点表示已设置，断点 ID 保存到任务根级 `breakpoints` 数组。编辑器中的“调试”会先保存到 tasks 目录、校验，再回到主窗口启动当前实例。主窗口也可直接调试已保存任务。调试会实际执行动作，建议先用 self_check.json 熟悉操作。

- 入口和断点在步骤动作执行前暂停。F10 运行到下一个步骤尝试，包含重试和进入子任务。F5 继续到下一个断点，也可在运行时手动暂停。停止会唤醒已暂停的任务。
- 将鼠标悬停在暂停的步骤上可查看当时的用户变量。按 ID 设置的断点只匹配顶层流程。普通运行、队列、定时任务和 CLI 自动运行均忽略断点。
- Python 可调用 `run_task(path, config, breakpoints=["check"], pause_on_entry=True)`，在其他线程中用 `step_task(config)`、`resume_task(config)`、`request_stop(config)` 控制。事件 `step_paused` 附带变量，`step_retry` 附带下一次尝试序号和延时。

任务 defaults 与单步均支持以下重试配置，单步优先。显式设置 retries 为 0 可取消继承的重试次数。

```json
{
  "defaults": {
    "retries": 3,
    "retryDelayMs": 200,
    "retryBackoff": 2,
    "maxRetryDelayMs": 500,
    "watchdogIntervalSteps": 5
  }
}
```

此例最多执行 4 次，三次等待依次为 200、400、500 毫秒。默认不重试，倍率默认为 1，延时上限默认为 60000 毫秒。重试上限为 1000 次。输入、支付或消耗资源等有副作用的步骤需要单独评估能否重复执行。

Watchdog 的 maxTriggers 限制单次任务内的触发次数，默认 0 表示不限。周期扫描后继续当前步骤，步骤失败后恢复成功可额外尝试一次。成功处理后若声明 next 则直接跳转，stop 动作立即结束本次流程。将 watchdogIntervalSteps 设为 0 可关闭周期扫描，保留失败时扫描。

OCR 按执行上下文、像素内容和 OCR 配置复用结果，最多缓存 4 张图，图像总量不超过 8 MiB，1 秒过期。有效空结果可复用，服务错误不会缓存。实例配置 ocr.timeoutMs 可设为 100 至 120000 毫秒，默认 10000 毫秒，用于套接字收发，不含 OCR 服务冷启动时间。

## 拟人化输入

在“实例设置 → 拟人化”选择轻快、自然或舒缓，也可以逐项调整。预览使用 C++ 规划器生成 64 个点击样本和一条桌面滑动轨迹，不连接设备。保存后从下一次任务开始使用新设置。不同实例可以独立设置。

旧配置沿用 `humanizeInput` 开关，未提供具体数值时使用自然档。以下是[实例配置示例](../configs/config.example.json)中的相关字段。

```json
{
  "humanizeInput": true,
  "humanization": {
    "trajectory": "onnx",
    "moveBeforeClick": false,
    "maxOffsetPx": 4,
    "pauseMs": [50, 140],
    "doubleGapMs": [80, 180],
    "holdMs": [30, 80],
    "typingMs": [12, 35],
    "durationPercent": 10,
    "curvePercent": 8
  }
}
```

- `maxOffsetPx` 限制每个轴的偏移。OCR、模板、页面导航和 Watchdog 点击保留目标边界。小目标自动缩小采样范围，单像素目标固定落点。直接坐标受屏幕边界限制。
- `direct.box` 每次连点重新采样区域内落点，双击只采样一次。使用 `random: false` 时固定在中心。两种方式均不再叠加偏移。显式非零 `offset` 应用后也不会再偏移。
- 时间区间为毫秒，要求最小值不大于最大值。`pauseMs` 是点击、双击、长按、滑动或拖动完成后的停顿，可暂停或停止。双击共用一个落点，两次点击之间仅使用 `doubleGapMs`，暂停会取消第二击。设置业务等待时还要计入脚本原有延时。
- `durationPercent` 控制滑动、拖动耗时的双向浮动，长按仅向上浮动。脚本中的 `params.jitter` 会先作用于滑动参数。桌面后端默认使用本地 ONNX 轨迹，也可切换 Mousecrack Standard 或贝塞尔曲线。`curvePercent` 约束模型轨迹的横向偏移或贝塞尔控制点的法向偏移，按两端距离的百分比计算。ADB 使用系统直线滑动。
- `holdMs` 和 `typingMs` 分别控制 Windows、X11 的鼠标按下时间和逐字输入间隔。ADB 与 Wayland 使用各自的整段文本命令。实际耗时也受系统调度与设备通信影响。

工作流编辑器的“精确落点”对应步骤字段 `preciseClick: true`。它保留输入节奏，将点击固定在识别中心或指定坐标，仍应用显式偏移。也可用于 `goto` 内的导航点击以及 Watchdog。Python SDK 示例为 `Workflow().click(ocr("确定"), preciseClick=True)`。

关闭 `humanizeInput` 后，点击和滑动使用固定参数，区域取中心，脚本中的滑动 `jitter` 也会停用。离线回放同样关闭这些随机变化，方便比较多次执行的结果。

### 本地轨迹模型

桌面滑动和拖动默认使用 `trajectory: "onnx"`。C++ 引擎通过内置的 ONNX Runtime 在 CPU 上加载[轨迹模型和 MIT 许可](../third_party/cursor/README.md)，不上传坐标或截图。模型给出 40 个位置估计。引擎将它们映射到实际起点、终点和时间步数，并限制偏移。模型不负责点击时长、按键或文本输入。选择 `"bezier"` 可手动使用贝塞尔曲线。

在“实例设置 → 拟人化 → 桌面轨迹”选择 **Mousecrack Standard**，或把 `humanization.trajectory` 设为 `"mousecrack"`。[模型与许可](../third_party/cursor/mousecrack/README.md)随桌面包发布，直接在 C++ 中离线运行。它根据上一步的位移、间隔以及到目标的剩余距离预测下一步。每次移动单独初始化状态。超过 1000 像素的路径先等比例缩小，生成后再映射回实际画面。

“离线预览”右侧的点按相同时间间隔绘制，点越密表示移动越慢。预测时长是模型原始估计。实际执行将各段间隔按比例缩放到手势总时长，保留脚本设置的时长及其浮动。点击前移动由引擎按距离决定总时长。点击落点、按下时长和打字节奏仍由各自设置控制。

Mousecrack 不可用、两次采样都未收敛或距离不足 3 像素时使用默认 ONNX 模型。默认模型也不可用时使用贝塞尔曲线。起终点相同则原地停留。预览会显示实际使用的模式。

运行 `./ase_cli --trajectory-check`（Windows 使用 `.\ase_cli.exe --trajectory-check`）可在不连接设备的情况下验证两个内置模型。若发生回退，自检会返回失败。保留安装目录下的 `third_party/cursor` 和 `vendor/ocr`，恢复文件后重新打开应用。

**点击前移动** 默认关闭。开启 `moveBeforeClick` 后，Windows 和 X11 在点击前模拟鼠标移动。后台模式从本实例上次落点出发，前台使用目标窗口内的鼠标位置。起点未知、在窗口外或距离小于 8 像素时直接点击。双击只在第一击之前移动。暂停、停止或移动中窗口尺寸改变时取消当前移动，不补发点击。Wayland 和 ADB 不执行点击前移动。
