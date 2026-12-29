# 页面导航与局部异常

这些功能需要 2.1 版引擎。任务沿用 `schemaVersion: 2`。旧任务没有声明 `when` 和 `exceptions` 时，`next` 仍依次尝试动作。旧引擎可能忽略新字段，运行新任务前请先升级。

## 先看一个例子

[查看库存](../examples/shop/tasks/inspect.json) 引用[共享项目](../examples/shop/project.json)。如果当前在主页，引擎点击“进入商店”，确认“商品列表”出现，再判断库存。已经在商店时，省去导航点击。示例使用中文 OCR，2.2 桌面包默认使用本地模型。请根据实际界面调整文字和 ROI。示例会点击导航入口，不会购买商品。

从仓库根目录可以先做离线检查。第一条命令只检查配置。第二条命令运行包括模拟商店在内的 C++ 测试，需要先构建测试目标。

```bash
python3 tools/validate_tasks.py examples/shop/tasks/inspect.json
ctest --test-dir build --output-on-failure -R ase_unit_tests
```

## 共享项目

任务用 `"project": "../project.json"` 指定相对任务文件的路径。项目允许提供 `defaults`、`vars` 和 `pages`。同名条目由任务覆盖，覆盖一个页面时会替换整个页面。识别器可以通过 `$vars.shopTab` 复用。模板图片相对路径仍按引擎工作目录解析。

C++ 调用者用 `runTaskFile` 加载项目。直接传给 `runTaskJson` 的内存对象需要先合并好配置。编辑器保存任务时不会把共享内容复制回任务。另存到其他目录时请同步调整相对路径。

## 页面与导航

```json
{
  "pages": {
    "home": {
      "when": {"type": "ocr", "text": "主界面"},
      "links": [{"to": "shop", "target": {"type": "ocr", "text": "进入商店"}}]
    },
    "shop": {"when": {"type": "ocr", "text": "商品列表"}}
  }
}
```

任务步骤只需要写 `{"action":"goto","params":{"page":"shop","maxHops":3}}`。页面的 `when` 要能唯一标识页面，避免使用各页面都有的工具栏。链接是单向的，需要返回时再声明反向链接。当前链接动作支持单击。

引擎用反向广度优先搜索计算到目标的最少点击数。同长度路径按链接声明顺序尝试可见目标。页面标志和按钮在同一帧上识别。每次点击后，先等原页面标志消失，再优先确认预期页面。落在其他已知页面时按实际位置重新选路。回退搜索出现多个匹配时会停止。原页面一直不变时不会重复点击。

整个 `goto` 共享一个超时预算。默认最多点击 12 次，`maxHops` 允许 1 到 1000。未知画面或找不到按钮会等待到超时。已知页面没有通路、识别器报错或超过跳数时动作失败。失败后沿用动作的重试、Watchdog 和失败分支设置。

## 正常结果与局部异常

```json
{
  "open": {
    "action": "goto",
    "params": {"page": "shop"},
    "next": ["available"],
    "exceptions": ["soldOut"],
    "timeoutMs": 5000,
    "onTimeout": "unknown"
  },
  "available": {"when": "$vars.available", "action": "log", "message": "有库存"},
  "soldOut": {"when": "$vars.soldOut", "action": "log", "message": "已售罄"},
  "unknown": {"action": "stop", "success": false}
}
```

1. 动作成功后开始等待结果。每轮只取一帧，按顺序检查 `exceptions`，再检查 `next`，命中第一个就执行。局部异常只在声明它的步骤等待结果时参与。多个分支同时可见时，异常优先。
2. 任一候选有 `when` 或声明了非空 `exceptions` 时，同组所有候选都需要 `when`。重复目标、缺少条件或全组禁用会报错。禁用的候选会跳过。入口和其他跳转列表也可以使用成组的 `when`。
3. 点击、`waitFor` 和 `ocr` 可直接使用 `when` 的命中结果。另写不同的 `recognizer` 可以指定独立目标。反向条件没有可点击的位置。断点恢复、重试和 Watchdog 恢复后会重新判断，条件变化时不会使用旧坐标。
4. 结果等待使用来源步骤的 `timeoutMs` 和 `intervalMs`，缺省值依次取任务默认值和 10000 / 250 毫秒。间隔最小 10 毫秒。超时为 0 时只判断一轮，导航则每一跳只判断一轮。动作与后续结果等待各有独立预算。同步 OCR 或截图调用可能晚于截止时间返回，超时结果会丢弃。
5. 等待超时优先走来源的 `onTimeout`，省略时走 `onFailure`。识别异常走 `onFailure`。没有可用分支时任务失败。等待结果超时不会自动重做已成功的操作。对购买、提交等操作建议设置 `retries: 0` 并在超时分支核对结果。动作本身失败时仍可能触发原有 Watchdog 恢复重试。
6. 插件返回的显式跳转优先于声明的 `next` 和 `exceptions`。没有来源步骤的候选组（如入口或失败跳转）使用任务默认等待时间，等待失败时直接结束。

## 控制 Watchdog 的检查范围

```json
{
  "name": "重连",
  "onlySteps": ["open"],
  "pollMs": 1000,
  "cooldownMs": 3000,
  "maxTriggers": 2,
  "recognizer": {"type": "ocr", "text": "重新连接"},
  "action": "click"
}
```

把这条规则放进任务的 `watchdogs` 数组。省略 `onlySteps` 时可在全任务触发，空列表停用全部步骤。原有周期检查和动作失败检查也遵守范围。

`pollMs` 默认 0。正数允许在来源步骤等待分支、且本轮局部候选全部未命中时复用当前截图检查。它限制检查频率，实际频率还取决于分支轮询间隔。成功处理后继续等待下一帧，原截止时间保持不变。Watchdog 自带的 `next` 可直接改道。这个检查点位于动作完成后的结果等待阶段，不能中断正在运行的 `goto`、OCR 调用或插件。

## 编辑与诊断

在流程编辑器的“流程跳转”中填写“进入条件 when”和“局部异常 exceptions”。2.2 起可在“页面导航图”编辑页面与连线，项目路径仍在 JSON 源码中指定。见[可视化编辑与回放](SDK_REPLAY.md)。工作台会显示正常分支、局部异常、等待超时及识别失败。对应事件是 `transition_matched`、`exception_matched`、`transition_timeout`、`transition_failed`。命中事件的 `stepId` 是来源，`message` 是选中的目标。
