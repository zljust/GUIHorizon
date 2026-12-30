# GUIHorizon

**基于屏幕截图的 Android GUI Agent 推理与执行框架。** 给出一次任务目标，GUIHorizon 根据当前截图和操作历史预测下一步动作。执行前检查页面是否变化，执行后核对技能效果，支持从已确认的设备状态恢复任务。

[离线示例](examples/offline_task.py) · [单步推理](examples/single_step.py) · [Android 执行](examples/run_agent.py) · [自定义 Skill](examples/custom_skill.py) · [执行测试](tests/test_agent.py)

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

## 运行架构

![根据目标和截图选择视觉模型或技能，经动作校验与用户确认后执行，再用新画面更新状态](assets/architecture.svg)

| 模块 | 职责 |
| --- | --- |
| [执行循环](guihorizon/agent.py) · [任务状态](guihorizon/memory.py) | 维护目标、任务版本和近期动作。界面或目标变化时撤销旧审批，恢复前核对设备和画面。 |
| [模型推理](guihorizon/model.py) · [动作协议](guihorizon/actions.py) | 加载本地模型，解析单条动作，检查类型、坐标范围与参数组合。 |
| [技能注册与校验](guihorizon/skills.py) | 仅执行唯一匹配的技能。出现冲突时由预测器决策，执行后检查预期控件是否出现。 |
| [Android 适配器](guihorizon/android.py) · [合成设备](guihorizon/sandbox.py) | 通过统一的截图与执行接口连接 ADB 或内存中的测试环境。 |
| [事件统计](guihorizon/telemetry.py) · [轨迹对比](guihorizon/replay.py) · [本地可视化](guihorizon/visualization.py) | 对比两次执行的首处分歧，统计技能回退，并将合成任务渲染为逐步可查的网页。 |

## Android 交互演示

每条实录只提交一次任务。左列从主页启动，右列在其他应用中打开悬浮窗。

<table>
  <tr>
    <th width="50%" align="center">从主页输入任务</th>
    <th width="50%" align="center">从悬浮窗输入任务</th>
  </tr>
  <tr>
    <td width="50%"><img src="assets/demo-trip.gif" width="100%" alt="从主页发起地点搜索，高德地图返回北京天坛公园东门"></td>
    <td width="50%"><img src="assets/demo-music.gif" width="100%" alt="从时钟打开悬浮窗，在 QQ 音乐搜索陈奕迅，将前三首歌保存到 Notally 并回读核对"></td>
  </tr>
  <tr>
    <td width="50%"><img src="assets/demo-video.gif" width="100%" alt="从主页跳转到 B 站搜索毕导，返回两条总时长 23 分 21 秒的视频"></td>
    <td width="50%"><img src="assets/demo-extra.gif" width="100%" alt="从日历打开悬浮窗，在学习清单中选出 10 分钟的 LoRA 主题，核对 Notally 已有笔记并避免重复创建"></td>
  </tr>
</table>

以上四段 MuMu 模拟器录屏经过剪辑和加速，展示独立客户端 MemGUI 的本地规则与 Android 无障碍流程。该客户端未随 Python 包发布，录屏也未调用下方评测的 4B 模型。

## 模型评测

在相同的示范截图、任务指令和参考操作历史下，比较两种模型的**单步动作准确率**。

| 数据集 | 计分范围 | GUIHorizon-4B-Android | [GELab-Zero-4B-preview](https://huggingface.co/stepfun-ai/GELab-Zero-4B-preview) | 差值 |
| --- | --- | ---: | ---: | ---: |
| [CMGUI](https://huggingface.co/datasets/alibabagroup/CMGUI) | 应用内 2,161 步 | **89.45%** | 86.77% | +2.68 个百分点 |
| [CAGUI-Agent](https://huggingface.co/datasets/openbmb/CAGUI) | 全部 4,516 步 | **69.57%** | 59.61% | +9.96 个百分点 |

CMGUI 用于开发回归，部分截图与训练图像重合。CAGUI-Agent 的计分区分直接启动应用与点击桌面图标，去除首步后两者排名会反转。每步都使用标注历史，表中结果不能推算端到端任务成功率。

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

## 扩展与测试

接入新策略时实现 `Predictor.predict_raw`，接入新设备时实现 `Device.screenshot` 与 `Device.execute`。新增技能可参考[蓝色控件示例](examples/custom_skill.py)，分别实现匹配、动作绑定和执行后校验。

```bash
python examples/offline_task.py
python examples/custom_skill.py
python -m unittest discover -s tests
```

## 许可与致谢

运行时代码采用 [Apache-2.0](LICENSE) 许可。第三方模型、数据集与界面素材的归属见 [NOTICE](NOTICE)。

感谢 Qwen、CMGUI 和 OpenBMB 提供模型与数据资源。轨迹展示参考了 [GELab-Zero](https://github.com/stepfun-ai/gelab-zero)，环境与任务判定的职责划分参考了 [AndroidWorld](https://github.com/google-research/android_world) 和 [BrowserGym](https://github.com/ServiceNow/BrowserGym)，逐步事件分析参考了 [AgentLab](https://github.com/ServiceNow/AgentLab)。
