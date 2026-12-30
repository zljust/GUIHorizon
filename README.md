# GUIHorizon

**用一句话描述任务，让 Android Agent 看着屏幕逐步执行。** GUIHorizon 根据当前截图、任务目标和操作历史预测下一步动作。执行器会在操作前复查画面，在技能失效时重新规划，并将每步决策记录为可回放的轨迹。

[应用演示](#应用演示) · [评测结果](#评测结果) · [快速开始](#快速开始) · [运行架构](#运行架构) · [手机客户端与后端](#手机客户端与后端) · [本地模型推理](#本地模型推理) · [扩展与测试](#扩展与测试)

仓库提供 Python 推理与执行框架、Android 客户端源码和本地任务服务。无需权重即可运行合成任务，并验证手机与电脑的连接。配套的 4B 模型适配器尚未公开下载。

## 应用演示

每段只提交一次任务。前两种入口分别是悬浮窗和应用主页，画面左侧保留原始指令，下方标记当前阶段。

这些 MuMu 实录展示早期交互原型通过本地规则和 Android 无障碍服务操作应用的过程。视频经过剪辑、隐私遮挡和品牌标识更新，未调用 4B 模型。当前开源客户端采用[手机提交、电脑审核](#手机客户端与后端)的方式执行任务。

### 从 QQ 音乐整理歌单到 Notally

> 在QQ音乐搜索陈奕迅，把前三首歌存到Notally

![从 QQ 音乐整理歌单到 Notally的操作实录](assets/demo-music.gif)

从时钟界面唤起悬浮窗，检索歌手，把《葡萄成熟时》《最佳损友》《富士山下》写入笔记，再重新打开核对。 [观看 MP4 · 26.3 秒](assets/demo-music.mp4)

### 在 B 站筛选半小时内看完的片单

> 在B站搜毕导，挑两条最热门的视频做片单，总共不超过30分钟

![在 B 站筛选半小时内看完的片单的操作实录](assets/demo-video.gif)

从主页跳转到 B 站，在 10 条候选中选出总时长不超过 30 分钟、合计播放量最高的组合。两条视频分别为 12 分 40 秒和 10 分 41 秒，合计 **23 分 21 秒**。 [观看 MP4 · 22.4 秒](assets/demo-video.mp4)

### 按可用时间和优先级安排学习

> 从学习清单选20分钟内优先级最高的主题，存到Notally

![按可用时间和优先级安排学习的操作实录](assets/demo-extra.gif)

从日历唤起悬浮窗，按时间和优先级选出 10 分钟的 LoRA 主题。打开 Notally 核对已有笔记，避免重复创建。 [观看 MP4 · 22.4 秒](assets/demo-extra.mp4)

### 在高德地图定位公园入口

> 在高德地图搜索北京天坛公园东门

![在高德地图定位公园入口的操作实录](assets/demo-trip.gif)

从主页启动高德地图，提交地名并核对搜索结果。首条结果为天坛公园东门。 [观看 MP4 · 17.1 秒](assets/demo-trip.mp4)

## 评测结果

### Android 单步动作预测

在 [CMGUI](https://huggingface.co/datasets/alibabagroup/CMGUI) 的 44 款应用和 [CAGUI-Agent](https://huggingface.co/datasets/openbmb/CAGUI) 的 600 条示范上，本地对照 GUIHorizon-4B-Android 与 [GELab-Zero-4B-preview](https://huggingface.co/stepfun-ai/GELab-Zero-4B-preview)。每步输入相同的指令、截图和此前的标注动作，两种模型各用原生动作格式。下表统计预测正确的步骤，错误不会改变下一张截图。

| 数据集与计分范围 | 步数 | GUIHorizon | GELab-Zero | 差值 |
| --- | ---: | ---: | ---: | ---: |
| CMGUI · 应用内 | 2,161 | **89.45%** | 86.77% | +2.68 个百分点 |
| CAGUI-Agent · 全部步骤 | 4,516 | **69.57%** | 59.61% | +9.96 个百分点 |
| CAGUI-Agent · 去除首步 | 3,916 | 66.09% | **68.72%** | −2.63 个百分点 |

**首步为何影响排名？** 数据集要求点击桌面图标，直接启动应用按点击未命中计分。CAGUI-Agent 上，GUIHorizon 在首步多命中 553 次，后续少命中 103 次。比较应用内操作时，应看去除首步的结果。CMGUI 用于开发回归，部分测试截图与训练图像重合。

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
| [模型推理](guihorizon/model.py) · [动作协议](guihorizon/actions.py) | 加载本地模型，解析单条动作，检查类型、坐标范围与参数组合。 |
| [技能注册与校验](guihorizon/skills.py) | 仅执行唯一匹配的技能。出现冲突时由预测器决策，执行后检查预期控件是否出现。 |
| [Android 适配器](guihorizon/android.py) · [合成设备](guihorizon/sandbox.py) | 通过统一的截图与执行接口连接 ADB 或内存中的测试环境。 |
| [事件统计](guihorizon/telemetry.py) · [轨迹对比](guihorizon/replay.py) · [本地可视化](guihorizon/visualization.py) | 对比两次执行的首处分歧，统计技能回退，并将合成任务渲染为逐步可查的网页。 |
| [手机任务入口](android/app/src/main/java/io/guihorizon/client/TaskClient.java) · [后端服务](guihorizon/service.py) · [任务执行](guihorizon/host.py) | 通过 ADB 反向端口转发提交任务和查询状态，电脑端保留每次操作的审批权。 |

## 手机客户端与后端

[Android 客户端](android/app/src/main/java/io/guihorizon/client/MainActivity.java)负责输入任务和查看进度。[本地服务](guihorizon/service.py)负责配对、接收任务和回传状态。[执行入口](guihorizon/host.py)在电脑端加载策略并审核动作。手机只需提交一次目标。

![手机提交目标，电脑经 ADB 观察页面，审核后执行动作并返回进度](assets/android-bridge.svg)

### 不加载模型，先验证手机与电脑的连接

先按[快速开始](#快速开始)安装 Python 包。准备 JDK 17、Android SDK Platform 和 Build-Tools 34 或以上版本，将 `ANDROID_HOME` 指向 SDK，并将 Platform-Tools 加入 PATH。下例仅连接一台已授权的 Android 8.0 或更新版本测试设备。

```bash
adb devices
python android/build.py --debug
adb install android/build/GUIHorizon-debug.apk
adb reverse tcp:8765 tcp:8765
guihorizon serve --demo
```

1. 打开 **GUIHorizon**，输入电脑终端显示的 12 位配对码。
2. 依次点「填入演示任务」「提交任务」「确认提交」。演示在电脑的合成设置页执行，手机设置保持不变。
3. 点「刷新进度」。在 MuMu 模拟器上验证的回执如下。

<img src="assets/client-result.png" alt="客户端收到演示已完成，共 3 步的回执" width="360">

[构建脚本](android/build.py)每次生成临时调试签名。重新构建的包无法直接覆盖上一次安装。多台设备在线时，给 `adb install` 和 `adb reverse` 加上 `-s SERIAL`，例如 `adb -s SERIAL reverse tcp:8765 tcp:8765`。

### 在测试设备上执行任务

按[准备权重](#准备权重)安装推理依赖并配置模型。用 Ctrl+C 停止演示服务，保留端口转发，替换下方的 `SERIAL` 后启动设备模式。

```bash
guihorizon serve --device SERIAL --model models/GUIHorizon-4B-Android \
  --base-model models/Qwen3-VL-4B-Instruct --max-steps 20
```

输入新配对码，手动填写任务，或从其他应用分享纯文本到 GUIHorizon。分享只填入草稿。确认提交后切到目标应用，在电脑上核对指令并输入 `START`，逐步检查动作，输入 `EXECUTE` 仅批准当前一步。任务结束后再切回客户端查看结果。模型发出 `STOP` 后仍需核对业务终态。

服务仅监听本机回环地址，一次处理一个任务。使用结束后按 Ctrl+C 停止服务，运行 `adb reverse --remove tcp:8765` 关闭转发。

## 本地模型推理

### 准备权重

**当前仓库提供推理代码，配套 LoRA 适配器尚无公开下载地址。** 已取得适配器的用户可以按下表放置文件。下方下载命令只获取基座模型。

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

感谢 Qwen、CMGUI 和 OpenBMB 提供模型与数据资源。轨迹展示参考了 [GELab-Zero](https://github.com/stepfun-ai/gelab-zero)，环境与任务判定的职责划分参考了 [AndroidWorld](https://github.com/google-research/android_world) 和 [BrowserGym](https://github.com/ServiceNow/BrowserGym)，逐步事件分析参考了 [AgentLab](https://github.com/ServiceNow/AgentLab)。
