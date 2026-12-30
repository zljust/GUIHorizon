"""Predict an action on the bundled, synthetic settings page."""

from pathlib import Path

from guihorizon import GUIHorizon

agent = GUIHorizon.from_pretrained(
    "models/GUIHorizon-4B-Android", base_model="models/Qwen3-VL-4B-Instruct"
)
action = agent.predict(Path(__file__).with_name("screen.png"), "打开显示设置")
print(action.to_history())
