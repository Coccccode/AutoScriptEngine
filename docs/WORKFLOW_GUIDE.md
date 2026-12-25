# 工作流 JSON (v2) 与插件开发手册

本文档提供 **AutoScriptEngine v2** 工作流配置字段速查、Watchdog 写法与 Python 插件开发规范。完整字段约束见 [schemas/task.schema.json](../schemas/task.schema.json) 与 [schemas/config.schema.json](../schemas/config.schema.json)。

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
- `retries` (`0`) / `retryDelayMs` (`300`)：失败时本步自动重试次数
- `next`：成功后候选下一步列表（按顺序尝试）
- `onTimeout` / `onFailure`：超时或失败时跳转的兜底步骤列表
- `tags`：步骤分类标签数组

### 18 种内置动作
| `action` | 关键参数 / 字段 | 说明 |
| :--- | :--- | :--- |
| `noop` | `delayMs` | 空操作 + 延时 |
| `click` | `recognizer`, `offset: [dx, dy]`, `repeat`, `repeatIntervalMs` | 识别并单击（支持偏移与连点） |
| `doubleClick` | `recognizer`, `offset` | 识别并双击 |
| `longClick` | `recognizer`, `durationMs` (1000), `offset` | 识别并长按 |
| `waitFor` | `recognizer`, `timeoutMs` | 等待目标出现（不点击） |
| `waitVanish` | `recognizer`, `timeoutMs` | 等待目标消失 |
| `swipe` / `drag` | `params.from: [x1,y1]`, `params.to: [x2,y2]`, `params.durationMs`, `params.jitter` | 拟人化贝塞尔曲线滑动/拖拽 |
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
