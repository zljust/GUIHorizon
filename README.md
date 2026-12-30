# GUIHorizon

**基于屏幕截图的 Android GUI Agent。** 输入任务目标，视觉模型根据当前画面与操作历史预测动作。执行器在点击前复查页面，在技能失效时重新规划，并记录每一步的决策和结果。

[项目结构](#项目结构) · [应用演示](#应用演示) · [评测结果](#评测结果) · [快速开始](#快速开始) · [客户端与服务端](#客户端与服务端) · [模型接入](#模型接入) · [复现与诊断](#复现与诊断)

## 项目结构

```text
GUIHorizon/
├── guihorizon_client/       任务客户端
│   ├── android/             原生 Android 应用与 APK 构建脚本
│   ├── http.py              Python SDK，负责配对、提交与查询
│   └── __main__.py          终端客户端入口
├── guihorizon_server/       任务服务端
│   ├── service.py           HTTP 接口、身份校验与任务状态
│   ├── host.py              任务调度、设备绑定与人工审批
│   └── __main__.py          本地服务启动入口
├── guihorizon_llm/          视觉模型接入
│   ├── qwen.py              Transformers 本地推理与 LoRA 加载
│   ├── local_api.py         本机多模态 Chat Completions 接口
│   ├── options.py           后端选择与参数校验
│   └── __main__.py          单张截图推理入口
├── guihorizon/              Agent 执行框架
│   ├── agent.py             观察、决策、确认、执行与重规划
│   ├── actions.py           动作解析与参数校验
│   ├── memory.py            任务版本、历史动作与恢复快照
│   ├── skills.py            技能匹配、参数绑定与执行校验
│   ├── android/adb.py       Android 截图与输入
│   └── sandbox.py           可重复的合成任务与终态检查
├── examples/                单步推理、设备执行与技能示例
├── tests/                   单元测试和跨模块集成测试
└── assets/                  演示视频、架构图与轨迹预览
```

[客户端](guihorizon_client/http.py)只提交目标和查询进度。[服务端](guihorizon_server/host.py)持有设备连接，调用 [Agent](guihorizon/agent.py) 决定下一步。[模型后端](guihorizon_llm/options.py)只返回动作提议，用户在电脑上确认后才由 ADB 执行。无需模型权重即可[运行合成任务](#快速开始)或[验证两端通信](#客户端与服务端)。

## 应用演示

五段 MuMu 实录保留了原型的逐步指令、操作来源和最终画面。左侧「任务目标」概括整段任务，「原始指令」显示当前步骤的子目标。共展示 98 步，其中 68 步采用模型预测，30 步由人工指定。实录经过分段剪辑，悬浮球统一换为 H，地图中的位置提示已遮挡。演示不计入下方的任务成功率。

### 高德地图 × Notally · 保存并查找换乘路线

> 从北京南站到天坛公园东门，比较公交方案，把换乘站和出站路线记下来。

![比较路线后切换至 Notally，保存并检索换乘笔记](assets/demo-trip.gif)

按「蒲黄榆」检索，重新打开已保存的换乘笔记。 [高清 MP4 · 22 步 · 59.5 秒](assets/demo-trip.mp4)

### QQ 音乐 × 哔哩哔哩 × Notally · 整理周末试听清单

> 对照陈奕迅的两张专辑，查找官方 MV 和现场版，整理成一份带时长的试听清单。

![跨三个应用查询曲目、核对视频版本并置顶试听清单](assets/demo-music.gif)

重新打开置顶清单，核对《是但求其爱》和《人神斗》的版本与时长。 [高清 MP4 · 32 步 · 82.3 秒](assets/demo-music.mp4)

### 哔哩哔哩 · 筛选北京一日游攻略

> 按播放量排序，筛选时长 10–30 分钟、画质为 1080P 的一日游视频。

![依次设置搜索关键词、播放量、时长和画质并查看结果](assets/demo-video.gif)

在搜索结果中切换到「一日游」标签查看候选攻略。 [高清 MP4 · 9 步 · 24.9 秒](assets/demo-video.mp4)

### 日历 · 安排跨年周末行程

> 比较周末两天的安排，添加天坛公园一日游，填写集合地点并关闭提醒。

![切换日期、创建全天活动、关闭提醒并重新查看活动详情](assets/demo-calendar.gif)

回读 1 月 2 日的全天活动，核对集合地点和提醒状态。 [高清 MP4 · 16 步 · 38.2 秒](assets/demo-calendar.mp4)

### Loop 习惯追踪 · 汇总晚间阅读时长

> 设定每天至少阅读 30 分钟的目标，合并当天的两次记录并检查完成进度。

![设置目标、更新当日阅读时长并对照统计图](assets/demo-reading.gif)

使用演示数据将当日记录从 18 分钟更新到 35 分钟，并在历史图表中核对。 [高清 MP4 · 19 步 · 48.2 秒](assets/demo-reading.mp4)

## 评测结果

### Android 单步动作预测

在 [CMGUI](https://huggingface.co/datasets/alibabagroup/CMGUI) 的 44 款应用和 [CAGUI-Agent](https://huggingface.co/datasets/openbmb/CAGUI) 的 600 条示范上，本地对照 GUIHorizon-4B-Android 与 [GELab-Zero-4B-preview](https://huggingface.co/stepfun-ai/GELab-Zero-4B-preview)。每步输入相同的指令、截图和此前的标注动作，两种模型各用原生动作格式。下表统计预测正确的步骤，错误不会改变下一张截图。

| 数据集与计分范围 | 步数 | GUIHorizon | GELab-Zero | 差值 |
| --- | ---: | ---: | ---: | ---: |
| CMGUI · 应用内 | 2,161 | **89.45%** | 86.77% | +2.68 个百分点 |
| CAGUI-Agent · 全部步骤 | 4,516 | **69.57%** | 59.61% | +9.96 个百分点 |

### 哪些动作更准确

剔除每条示范的首步，按标注动作分类。CMGUI 上净增的 58 次命中中，文本输入贡献 26 次，滑动贡献 15 次。CAGUI-Agent 上，文本输入和滑动仍有优势，长按和停止判断是主要短板。

| 标注动作 | CMGUI 步数 | GUIHorizon | GELab-Zero | CAGUI-Agent 步数 | GUIHorizon | GELab-Zero |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 点击 | 1,573 | **90.78%** | 90.65% | 2,637 | 66.74% | **68.52%** |
| 输入 | 223 | **96.86%** | 85.20% | 574 | **76.83%** | 74.56% |
| 滑动 | 91 | **72.53%** | 56.04% | 79 | **26.58%** | 22.78% |
| 停止 | 274 | **81.39%** | 75.91% | 600 | 61.00% | **70.50%** |
| 长按 | — | — | — | 25 | 0.00% | **60.00%** |
| 等待 | — | — | — | 1 | 0.00% | 0.00% |

<details>
<summary>查看评分规则与整条示范的预测结果</summary>

- 两侧使用 576 × 1280 截图、贪心解码和相同的生成上限。CMGUI 要求点击落入标注框、输入逐字匹配、滑动方向一致。CAGUI-Agent 沿用 OpenBMB 的动作匹配规则，允许点击距离容差与文本子串匹配。各数据集单独计分。
- 去掉首步后，若要求一条示范的**其余动作全部预测正确**，CMGUI 为 221/386 对 186/386，CAGUI-Agent 为 82/600 对 94/600，均按 GUIHorizon、GELab-Zero 顺序列出。这项统计仍使用标注历史，无法据此推算手机端闭环成功率。

</details>

### 跨应用长程任务

以下为**浏览器仿真研究分支**的配对回归。该分支通过候选控件执行动作，使用独立的策略权重和技能库，与上面的 Android 坐标预测模型分开评测。仿真环境和专用策略未随本仓库发布。

同一批 824 个任务覆盖 128 个模板。两份不同训练种子的策略各对每个任务计分一次，每次最多 36 步，按交互事件和业务终态验收。成功轨迹为 10–32 步。

| 逐步加入的模块 | 成功次数 / 执行次数 | 任务成功率 | 模型请求总数 |
| --- | ---: | ---: | ---: |
| 模型直接选择控件 | 1,245 / 1,648 | 75.55% | 26,149 |
| 加入约束规划、筛选与执行复核 | 1,500 / 1,648 | 91.02% | 23,386 |
| 由固定导航技能接管重复路径 | 1,500 / 1,648 | 91.02% | 17,434 |
| 再更新筛选与排序复核规则 | 1,539 / 1,648 | **93.39%** | **17,425** |

- **导航复用**　逐题通过结果相同，模型请求减少 **25.45%**。请求数按策略调用统计，未测端到端延迟。
- **规则更新**　冻结策略权重，在同模板的 72 个独立学习任务上迭代三轮。筛选与排序专项由 107/160 提升至 146/160，贡献了全部 39 次新增成功，整体提升 **2.37 个百分点**。

<details>
<summary>查看回归范围与轨迹复用方式</summary>

历史结果用于定位已知场景的缺陷。专项覆盖 8 个模板、80 个任务，每个任务有两份策略的运行记录。最终更新只替换复核规则，逐步核对后复用 1,604 条动作不变的轨迹，重新执行 44 条变化分支。两份策略分别通过 771 和 768 个任务。这里统计同题配对回归，不代表对未知场景的盲测。

</details>

## 快速开始

只需 Python 3.10 及以上版本和 Pillow，即可在本地跑通一条多步任务。示例使用合成界面和像素定位规则，无需手机、GPU 或模型权重。

```bash
git clone https://github.com/zljust/GUIHorizon.git
cd GUIHorizon
python -m pip install .
guihorizon demo --scenario failed-skill --trace run.jsonl --report demo.html
```

**任务目标**　进入显示设置，打开深色主题，再回到设置首页。

打开 `demo.html` 可以看到第一次点击后出现了引导页。预期的主题开关没有出现，执行器停用本次任务的 Skill，改由截图策略点击「继续」并完成后续操作。最后，独立的检查函数验证深色主题已开启，且当前页面确实是设置首页。

![本地生成的交互轨迹，左图标记点击位置，右图显示意外出现的引导页](assets/trace-preview.png)

## 运行架构

![根据目标和截图选择视觉模型或技能，经动作校验与用户确认后执行，再用新画面更新状态](assets/architecture.svg)

| 模块 | 职责 |
| --- | --- |
| [执行循环](guihorizon/agent.py) · [任务状态](guihorizon/memory.py) | 维护目标、任务版本和近期动作。界面或目标变化时撤销旧审批，恢复前核对设备和画面。 |
| [模型推理](guihorizon_llm/qwen.py) · [动作协议](guihorizon/actions.py) | 调用本地模型或[本机视觉服务](guihorizon_llm/local_api.py)，解析单条动作，检查类型、坐标范围与参数组合。 |
| [技能注册与校验](guihorizon/skills.py) | 仅执行唯一匹配的技能。出现冲突时由预测器决策，执行后检查预期控件是否出现。 |
| [Android 适配器](guihorizon/android/adb.py) · [合成设备](guihorizon/sandbox.py) | 通过统一的截图与执行接口连接 ADB 或内存中的测试环境。 |
| [事件统计](guihorizon/telemetry.py) · [轨迹对比](guihorizon/replay.py) · [本地可视化](guihorizon/visualization.py) | 对比两次执行的首处分歧，统计技能回退，并将合成任务渲染为逐步可查的网页。 |
| [手机任务入口](guihorizon_client/android/app/src/main/java/io/guihorizon/client/TaskClient.java) · [后端服务](guihorizon_server/service.py) · [任务执行](guihorizon_server/host.py) | 通过 ADB 反向端口转发提交任务和查询状态，电脑端保留每次操作的审批权。 |

## 客户端与服务端

### 用两个终端跑通任务

在安装好 Python 包的同一台电脑上打开两个终端。第一步在终端 A 启动[任务服务](guihorizon_server/service.py)。服务仅监听本机回环地址，默认端口为 `8765`。也可使用等价命令 `guihorizon serve --demo`。

```bash
python -m guihorizon_server --demo
```

在终端 B 启动 [Python 客户端](guihorizon_client/__main__.py)，按提示输入终端 A 显示的 12 位配对码。客户端只提交一次任务，随后查询进度。正常完成时输出 `completed | 3 steps | verified`。

```bash
python -m guihorizon_client --demo
```

| 接口 | 用途 |
| --- | --- |
| `GET /v1/health` | 确认服务处于合成演示模式还是设备模式 |
| `POST /v1/tasks` | 提交一个任务，返回任务 ID。已有活动任务时返回 409 |
| `GET /v1/tasks/{id}` | 查询状态、执行步数和停止原因 |

三个接口均需本次服务的配对码，客户端通过 Bearer 请求头发送。重启服务后配对码失效。请求超时时，先检查服务端的任务状态，避免重复提交。

### 从 Android 应用提交任务

[Android 客户端](guihorizon_client/android/app/src/main/java/io/guihorizon/client/MainActivity.java)负责输入任务和查看进度。[本地服务](guihorizon_server/service.py)负责配对、接收任务和回传状态。[执行入口](guihorizon_server/host.py)在电脑端加载策略并审核动作。手机只需提交一次目标。

![手机提交目标，电脑经 ADB 观察页面，审核后执行动作并返回进度](assets/android-bridge.svg)

若终端 A 已运行演示服务，只需安装应用并配置端口转发，无需重复启动服务。

先按[快速开始](#快速开始)安装 Python 包。准备 JDK 17、Android SDK Platform 和 Build-Tools 34 或以上版本，将 `ANDROID_HOME` 指向 SDK，并将 Platform-Tools 加入 PATH。下例仅连接一台已授权的 Android 8.0 或更新版本测试设备。

```bash
adb devices
python guihorizon_client/android/build.py --debug
adb install guihorizon_client/android/build/GUIHorizon-debug.apk
adb reverse tcp:8765 tcp:8765
guihorizon serve --demo
```

1. 打开 **GUIHorizon**，输入电脑终端显示的 12 位配对码。
2. 依次点「填入演示任务」「提交任务」「确认提交」。演示在电脑的合成设置页执行，手机设置保持不变。
3. 点「刷新进度」。在 MuMu 模拟器上验证的回执如下。

<img src="assets/client-result.png" alt="客户端收到演示已完成，共 3 步的回执" width="360">

[构建脚本](guihorizon_client/android/build.py)每次生成临时调试签名。重新构建的包无法直接覆盖上一次安装。多台设备在线时，给 `adb install` 和 `adb reverse` 加上 `-s SERIAL`，例如 `adb -s SERIAL reverse tcp:8765 tcp:8765`。

### 在测试设备上执行任务

按[准备权重](#准备权重)安装推理依赖并配置模型。用 Ctrl+C 停止演示服务，保留端口转发，替换下方的 `SERIAL` 后启动设备模式。

```bash
guihorizon serve --device SERIAL --model models/GUIHorizon-4B-Android \
  --base-model models/Qwen3-VL-4B-Instruct --max-steps 20
```

输入新配对码，手动填写任务，或从其他应用分享纯文本到 GUIHorizon。分享只填入草稿。确认提交后切到目标应用，在电脑上核对指令并输入 `START`，逐步检查动作，输入 `EXECUTE` 仅批准当前一步。任务结束后再切回客户端查看结果。模型发出 `STOP` 后仍需核对业务终态。

服务仅监听本机回环地址，一次处理一个任务。使用结束后按 Ctrl+C 停止服务，运行 `adb reverse --remove tcp:8765` 关闭转发。

## 模型接入

`predict`、`run` 和 `serve` 共用[模型选择逻辑](guihorizon_llm/options.py)。使用 `--model` 从本地加载权重，或用 `--api-model` 连接已启动的本机视觉模型服务。两种配置互斥。

### 接入本机视觉模型服务

[HTTP 适配器](guihorizon_llm/local_api.py)向本机的 `/v1/chat/completions` 发送截图、指令与已执行动作。服务需要支持图像输入、非流式响应，并按[动作协议](guihorizon/actions.py)输出一个 JSON 动作。下例中的 `vision-model` 请换成实际部署的模型名。

```bash
python -m guihorizon_llm --api-model vision-model --api-port 8000 \
  --image examples/screen.png --instruction "打开显示设置"
```

此命令只预测下一步。已有兼容服务时，也可以在电脑上启动设备任务服务，再从手机或 Python 客户端提交任务。

```bash
python -m guihorizon_server --device SERIAL --api-model vision-model --api-port 8000
```

视觉模型端口和任务端口必须不同。请确认模型端口由可信进程提供。接口固定连接本机，默认不附加密钥，不使用代理或重定向。第三方服务如何记录或转发截图取决于其自身配置。上方的 Android 评测使用本地 Qwen 权重。

### 准备权重

**配套的 GUIHorizon-4B-Android LoRA 适配器尚无公开下载地址。** 已取得适配器的用户可以按下表放置文件。下方下载命令只获取基座模型。

| 组件 | 目录 | 内容 |
| --- | --- | --- |
| GUIHorizon-4B-Android | `models/GUIHorizon-4B-Android/` | 45.04 MiB LoRA、`adapter_config.json` 和 `SHA256SUMS` |
| [Qwen3-VL-4B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct/tree/ebb281ec70b05090aa6165b016eac8ec08e71b17) | `models/Qwen3-VL-4B-Instruct/` | 基座权重、处理器和分词器 |

```bash
python -m pip install -r requirements.txt
(cd models/GUIHorizon-4B-Android && sha256sum -c SHA256SUMS)
hf download Qwen/Qwen3-VL-4B-Instruct --revision ebb281ec70b05090aa6165b016eac8ec08e71b17 --local-dir models/Qwen3-VL-4B-Instruct
```

### 从一张截图预测动作

使用仓库内的[合成设置页](examples/screen.png)预测「显示」入口的位置。

```bash
guihorizon predict --model models/GUIHorizon-4B-Android \
  --base-model models/Qwen3-VL-4B-Instruct --image examples/screen.png \
  --instruction "打开显示设置"
```

本地 BF16 推理得到的点击坐标如下。模型输出采用 0–1000 的相对坐标，对应 720 × 1600 截图中的像素位置 (359, 699)。

```json
{"action":"CLICK","touch_coord":[499,437]}
```

也可以在 Python 中直接调用。返回的 `Action` 使用 0–1 坐标，`to_history()` 将其转换为模型的历史动作格式。

```python
from guihorizon import GUIHorizon

agent = GUIHorizon.from_pretrained(
    "models/GUIHorizon-4B-Android",
    base_model="models/Qwen3-VL-4B-Instruct",
    device="auto",
)
action = agent.predict("examples/screen.png", "打开显示设置")
print(action.to_history())
```

### 连接 Android 设备

另行安装 Android SDK Platform-Tools，在可重置的测试设备上授权 ADB 调试，打开设置首页。先列出设备，再预览下一步动作。

```bash
guihorizon devices
guihorizon run --model models/GUIHorizon-4B-Android \
  --base-model models/Qwen3-VL-4B-Instruct --task "打开显示设置" \
  --max-steps 10 --metrics --dry-run
```

- 多台设备在线时用 `--device SERIAL` 指定设备。用 `--compute cuda:0` 选择推理设备。
- 默认只预览一步。将 `--dry-run` 改为 `--execute` 后，每次输入前都需要在交互终端键入 `EXECUTE`。同一个任务无需重复输入目标。
- `--save-state PATH` 保存任务快照，`--resume PATH` 从匹配的设备和画面恢复。快照含任务原文及近期动作，请留在本地。
- 模型返回 `STOP` 仅表示模型决定停止。用 Python 接口中的 `goal` 回调检查最终状态，或人工核对结果。

请使用测试数据。避免批准真实支付、下单、删除、发送消息、授权和账号修改操作。ADB 文本输入仅支持部分可打印 ASCII 字符。

## 复现与诊断

三种场景使用同一条任务指令。切换 `--scenario` 即可观察执行器怎样处理页面变化和技能失效。

| 场景 | 触发条件 | 可验证的行为 |
| --- | --- | --- |
| `normal` | 页面符合预期 | 执行 3 次点击，两次技能校验通过 |
| `stale` | 审核期间「显示」和「声音」交换位置 | 丢弃旧坐标，重新规划一次，实际点击 3 次 |
| `failed-skill` | 主题开关前多出引导页 | 技能回退一次，实际点击 4 次 |

```bash
guihorizon demo --scenario normal --trace normal.jsonl
guihorizon demo --scenario stale --trace stale.jsonl
guihorizon inspect run.jsonl
guihorizon inspect normal.jsonl --compare stale.jsonl
```

两条对照轨迹都执行了三次点击。对比结果中，首个不同的字段是 `step`。正常场景在第一轮执行点击，布局变化时，第一轮的提议失效，第二轮才发出第一次点击。

- **交互轨迹**　`--report` 仅用于合成任务。生成的 HTML 可离线查看操作前后截图、触点、技能校验和事件时间线。
- **控制日志**　`--trace` 记录规划轮次、任务版本、动作来源、动作类型、画面变化及技能校验结果。日志不包含截图、输入原文和坐标。再次运行时请指定新文件名。
- **运行统计**　设备模式下使用 `--metrics` 可查看预测与执行次数、规划耗时、重规划和回退次数。日志中的 `model` 表示预测器分支，合成任务在该分支使用像素规则。

## 扩展与测试

[单步推理](examples/single_step.py) · [Android 执行](examples/run_agent.py) · [离线任务](examples/offline_task.py) · [执行器测试](tests/test_agent.py)

接入新策略时实现 `Predictor.predict_raw`，接入新设备时实现 `Device.screenshot` 与 `Device.execute`。新增技能可参考[蓝色控件示例](examples/custom_skill.py)，分别实现匹配、动作绑定和执行后校验。

```bash
python examples/offline_task.py
python examples/custom_skill.py
python -m unittest discover -s tests
```

## 许可与致谢

运行时代码采用 [Apache-2.0](LICENSE) 许可。第三方模型、数据集与界面素材的归属见 [NOTICE](NOTICE)。

感谢 Qwen、CMGUI 和 OpenBMB 提供模型与数据资源。客户端、服务端分工与演示排版参考了 [GELab-Zero](https://github.com/stepfun-ai/gelab-zero)，环境与任务判定的职责划分参考了 [AndroidWorld](https://github.com/google-research/android_world) 和 [BrowserGym](https://github.com/ServiceNow/BrowserGym)，逐步事件分析参考了 [AgentLab](https://github.com/ServiceNow/AgentLab)。
