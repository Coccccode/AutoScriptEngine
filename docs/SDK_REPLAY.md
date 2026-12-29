# 页面图、异常恢复与离线回放

## 不连接设备试跑

打开工作流编辑器，选择 [recover.json](../examples/shop/recover.json)，点击画布上方的“离线回放”，选择 [recovery_frames.json](../examples/shop/recovery_frames.json)。回放读取四帧，依次显示主页、商店、公告和库存。预期记录两次虚拟点击，分别位于 (350, 230) 和 (560, 302)。关闭公告后继续等库存，进入商店的动作只执行一次。

回放窗口左侧可以逐帧检查。中间预览显示识别区域和虚拟点击位置，右侧列出步骤、识别结果、异常恢复和引擎日志。选择“全部事件”查看完整过程。帧号从 1 开始，0 表示首次截图前。回放可以使用编辑器中尚未保存的修改。

要测试真实的本地 OCR，请打开 [read_text.json](../examples/shop/read_text.json) 并选择 [ocr_frames.json](../examples/shop/ocr_frames.json)。它直接识别 [enter.png](../examples/shop/enter.png)，预期得到“进入商店”。需要引擎目录中的 `vendor/ocr`。这个示例不需要启动任何 OCR 服务。

开发环境也可以在仓库根目录执行下列命令。退出码 0 表示通过，1 表示任务失败，2 表示参数、文件或运行环境错误。

```bash
python -m ase_sdk examples/shop/recover.json examples/shop/recovery_frames.json
python -m ase_sdk examples/shop/read_text.json examples/shop/ocr_frames.json
```

## 页面导航图

进入“页面导航图”，点击“+ 页面”，填写唯一的 ID 和页面标志。普通文字会生成 OCR 条件，也可以填写 `$vars.homeTitle` 或完整的识别器对象。从页面下方的蓝点拖至目标页面，再输入需要点击的按钮。右侧列出当前页面的出口，双击可编辑。选择预览终点可查看静态最短路径，实际导航还会核对画面。

- 右键卡片可修改识别条件。修改任务页面 ID 时会同步直接引用它的连线、`goto` 和恢复页面。通过变量间接引用的名称需要在变量定义中修改。
- 共享页面来自 `project.json`。编辑后会在当前任务生成同名覆盖，可通过“还原共享配置”撤销。共享页面的原始名称和定义由项目文件管理。
- “应用到任务”会将改动和节点坐标合并到工作流，支持编辑器撤销。保存任务后写入磁盘。取消会丢弃当前对话框内的改动。
- 在步骤属性中选择 `goto`，通过“导航目标”选择已定义页面。详细规则见[导航说明](NAVIGATION.md)。

## 异常恢复

在来源步骤的 `exceptions` 里引用异常步骤。在异常步骤上设置 `when`、处理动作和 `recovery`。处理动作成功后才执行恢复策略。没有配置策略时保留常规步骤的跳转行为。

```json
{
  "action": "click",
  "when": {"type": "ocr", "text": "关闭公告"},
  "recovery": {"mode": "resume", "maxAttempts": 1, "delayMs": 300},
  "onFailure": "manual"
}
```

| mode | 处理成功后的行为 |
| --- | --- |
| `resume` | 重新等待来源步骤的结果，重新计算等待预算，保留原有候选和异常 |
| `retry` | 再次执行来源步骤。仅用于允许重复执行的操作 |
| `skip` | 走异常步骤自己的 `next`，为空时成功结束 |
| `renavigate` | 先按 `recovery.page` 导航，确认到达后按 `resume` 继续 |
| `stop` | 以失败状态结束任务 |

每次任务运行对每一对来源和异常分别计数。默认最多一次，范围 1 到 1000。再次命中且达到上限时，执行动作前就走异常步骤的 `onFailure`，未设置时失败。恢复导航失败也走此分支。处理动作不会继承常规自动重试，显式连点仍然有效。`delayMs` 范围 0 到 600000 毫秒。处理动作本身如果是 `stop`，则直接采用该动作的结果。请避免给购买或提交动作配置 `retry`。恢复策略只在通过 `exceptions` 命中时生效。

## Python SDK

在能导入 `autoscript_engine` 扩展的 Python 中使用 `ase_sdk`。开发源码的构建方法见 [README](../README.md)。可以直接写 Python，也可以加载已有任务。

```python
from ase_sdk import Workflow, ocr, read_text

flow = (Workflow("库存检查")
        .page("home", ocr("主界面"))
        .page("shop", ocr("商品列表"))
        .link("home", "shop", ocr("进入商店"))
        .goto("shop")
        .wait(ocr("已售罄")))

report = flow.replay("examples/shop/recording.json")
assert report.ok, report.error
print(report.steps, report.inputs)
print(read_text("examples/shop/enter.png"))
```

- `goto`、`wait`、`click`、`then` 自动串联线性步骤。后续传入的命名参数沿用 JSON 字段。复杂分支用 `step("ID", "动作", next=..., exceptions=...)` 明确连线。
- `Workflow.load(path)` 和 `Workflow.from_dict(data, source=path)` 都可以读取任务。`validate()` 返回错误与警告，`build()` 合并共享项目并校验，`save(path)` 保留项目引用。Windows 跨盘或跨共享目录另存时，SDK 会在新任务旁创建独立的项目副本。例如，保存为 `copy.json` 时会生成 `copy.project.json`。原项目的后续修改不会同步到副本。如果副本已存在，SDK 会报错并保留现有文件。
- `flow.run(config="configs/local/config.json", log=print)` 会向配置指定的真实设备发送输入。调用前核对目标和任务。插件动作可在回调内调用 `ctx.goto("shop", max_hops=5, timeout_ms=5000)`，返回是否成功到达。
- `read_text(path_or_bytes)` 调用 C++ 内置模型，接受文件路径、PNG 或 JPEG 字节。结果包含 `text`、`score` 和 `bounds`。
- `flow.replay(recording, timeout_ms=30000)` 只使用虚拟控制器。结果包含 `ok`、`error`、`frames_used`、`steps`、`inputs`、`detected`、`events` 和 `logs`。

## 自制录制文件

每次引擎截图消耗一帧。不同识别器同轮共享截图。文件可以包含真实图片、预标注文字或两者。相对图片路径基于录制文件所在目录。`bounds` 为全图像素坐标的左、上、宽、高。

```json
{
  "frames": [
    {"image": "home.png"},
    {"size": [1280, 720], "ocr": [{"text": "继续", "score": 0.99, "bounds": [500, 260, 100, 40]}]}
  ]
}
```

有图片且省略 `ocr` 时，OCR 请求会调用本地模型。显式 `ocr: []` 表示画面没有可识别文字。没有图片时会创建空白底图，默认尺寸 1280 × 720。也可以用 `Recording("my-run")` 创建新目录，逐次调用 `add_png(png_bytes)` 或 `capture(config_path)` 添加帧。后者会从指定设备读取真实截图。请自行保管可能含有敏感信息的截图和日志。

回放禁用真实输入、外部 OCR、Python 插件、`callTask` 和写入截图的 `screenshot` 动作。录制耗尽时报告失败。使用真实轮询时间，等待和重试会消耗时间。回放超时向引擎发出停止请求，正在执行的同步推理会先返回。

### 离线检查轨迹

```python
from ase_sdk import plan_trajectory

result = plan_trajectory(
    (20, 180), (950, 250), (1000, 600), steps=30,
    settings={"trajectory": "mousecrack"},
)
print(result["trajectory"], result["predictedMs"])
for point, fraction in zip(result["path"], result["timeFractions"]):
    print(point, round(300 * fraction, 2))  # 以 300 ms 总时长计算到达时间
```

该接口只生成候选点，不连接设备。前三个参数是起点、终点和画面尺寸，单位为像素。`steps` 范围为 4 至 240，返回的路径包含两个端点，共 `steps + 1` 个点。返回的 `trajectory` 显示实际使用的模式。Mousecrack Standard 对应 `mousecrack`，默认模型对应 `onnx`，手选贝塞尔对应 `bezier`，模型失败后使用贝塞尔则为 `fallback`。相同起终点不调用模型。

`timeFractions` 与路径一一对应，从 0 递增到 1，乘以手势总时长即可得到各点的计划到达时间。Mousecrack 的 `predictedMs` 是缩放前的预测时长，其他模式返回 0。
