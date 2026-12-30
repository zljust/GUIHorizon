"""Capture one screen from the only connected device. No inputs are sent."""

from guihorizon import GUIHorizon, TaskState

agent = GUIHorizon.from_pretrained(
    "models/GUIHorizon-4B-Android", base_model="models/Qwen3-VL-4B-Instruct"
)
state = TaskState("打开显示设置", constraints=("不要修改设置",))
preview = agent.run(state, max_steps=10)
print(preview.reason, preview.last_action)
