"""A self-contained, script-free trace viewer for the synthetic Settings demo."""

from __future__ import annotations

import base64
import io
from html import escape
from pathlib import Path

from PIL import Image

from .actions import Action
from .memory import private_file
from .sandbox import _BACK, _CONTINUE, _DISPLAY, _OFF, _ON, _locate
from .telemetry import RunEvent, RunMetrics

_SOURCE = {"model": "Visual policy", "skill": "Skill", None: "—"}
_LABEL = {
    "verified": "Goal verified",
    "model_stop": "Policy stopped",
    "unverified_stop": "Goal unverified",
    "skill_failed": "Skill check failed",
    "stale": "Approval expired",
    "step_limit": "Step limit reached",
}
_STYLE = """
:root{--ink:#152c35;--muted:#526671;--sea:#096453;--edge:#dce4e5;--gold:#99500c;
  color:var(--ink);background:#f5f7f7;font:15px/1.55 system-ui,sans-serif}
*{box-sizing:border-box}
body{max-width:1060px;margin:auto;padding:0 24px 56px}
h1,h2,p,figure,dl,dd,ol{margin:0}
a{color:inherit;text-decoration:none}
a:focus-visible,summary:focus-visible{outline:3px solid #ce752b;outline-offset:3px}
header,.row,nav a,.pair,figcaption{display:flex;align-items:center;justify-content:space-between}
header{padding:18px 0;border-bottom:1px solid var(--edge)}
header strong{display:flex;gap:10px;align-items:center;font-size:18px;letter-spacing:-.7px}
header strong:before{content:"";width:25px;height:25px;border-radius:7px;background:
  radial-gradient(circle at 50% 60%,#f6ce75 0 25%,transparent 27%),
  linear-gradient(transparent 60%,#fff 60% 66%,transparent 66%),var(--sea)}
small,dt,figcaption,nav b{color:var(--muted);font-size:11px;font-weight:650;
  letter-spacing:1.3px;text-transform:uppercase}
.hero{padding:26px 0 30px;gap:22px}
h1{font-size:clamp(29px,4vw,40px);line-height:1.2;letter-spacing:-1.5px}
.hero p{color:var(--muted);margin-top:7px;font-size:14px}
.status{font-size:13px;font-weight:650;padding:6px 12px;border-radius:20px;
  background:#f9ead6;color:var(--gold);white-space:nowrap}
.ok{background:#dcefe7;color:var(--sea)}
main{display:grid;grid-template-columns:218px minmax(0,1fr);align-items:start;gap:30px}
aside{position:sticky;top:20px}
dl{display:grid;grid-template-columns:1fr 1fr;gap:14px;padding:0 0 20px;
  border-bottom:1px solid var(--edge);margin-bottom:18px}
dt{font-size:10px;letter-spacing:1px}
dd{font-size:26px;font-weight:600;line-height:1.3;font-variant-numeric:tabular-nums}
nav b{display:block;margin-bottom:8px}
nav a{border-radius:7px;padding:8px;gap:10px;justify-content:start;font-size:14px;font-weight:550}
nav a:hover{background:#e3efeb;color:var(--sea)}
nav span,.index{font:600 12px ui-monospace,monospace;color:var(--sea)}
nav a:last-child{margin-top:7px;color:var(--sea)}
section,details{background:white;border:1px solid var(--edge);border-radius:17px;
  padding:20px 24px;margin-bottom:18px;scroll-margin:16px;box-shadow:0 2px 5px #16353105}
:target{border-color:#69a396}
h2{font-size:19px;letter-spacing:-.4px}
.row{gap:10px;flex-wrap:wrap}
.index{display:inline-block;margin-right:10px;vertical-align:2px}
.meta{color:var(--muted);font-size:13px;font-weight:500}
.meta strong{color:var(--sea)}
.note{margin:12px 0 0;background:#fff4e3;color:#794310;border-radius:8px;
  padding:9px 12px;font-size:14px}
.pair{margin-top:16px;gap:12px;align-items:start;justify-content:center;background:#f3f6f7;
  border-radius:12px;padding:14px 12px 20px}
figure{width:min(44%,246px)}
figure+figure{margin-left:clamp(3px,3vw,42px)}
figcaption{padding-bottom:8px}
figcaption span{color:#a84216;letter-spacing:0;font-size:11px;text-transform:none}
.screen{position:relative;border-radius:12px;overflow:hidden;box-shadow:0 0 0 1px #2338451c,
  0 4px 10px #1428330c}
img{display:block;width:100%;height:auto}
.point{position:absolute;transform:translate(-50%,-50%);width:12%;aspect-ratio:1;
  border-radius:50%;border:3px solid #ed5826;box-shadow:0 0 0 2px white,0 1px 6px #152c3555;
  background:#ff7d351f}
.point.end{border-style:dashed}
summary{cursor:pointer;font-size:17px;font-weight:650;color:var(--sea)}
ol{list-style:none;padding:10px 0 0}
li{display:grid;align-items:center;grid-template-columns:55px 1fr 1fr 1.35fr 80px;
  gap:8px;padding:11px 0;border-bottom:1px solid var(--edge);font-size:13px}
li span:first-child,li time{font-variant-numeric:tabular-nums;color:var(--muted)}
li time{text-align:right}
li:last-child{border:0}
footer{font-size:13px;color:var(--muted);text-align:right}
footer a{color:var(--sea)}
@media(max-width:790px){
  body{padding:0 15px 32px}
  main{display:block}
  aside{position:static;margin-bottom:16px}
  dl{grid-template-columns:repeat(4,1fr);padding-bottom:12px;margin-bottom:10px;gap:6px}
  nav{display:flex;gap:4px;flex-wrap:wrap}
  nav b{display:none}
  nav a,nav a:last-child{font-size:13px;margin:0;padding:5px 7px;gap:5px}
  .hero{padding:20px 0}
  section,details{padding:16px}
}
@media(max-width:560px){
  header strong{font-size:16px}
  header small{font-size:10px;letter-spacing:.8px}
  .hero{align-items:start;gap:12px}
  .status{font-size:12px}
  .pair{flex-direction:column;align-items:center;gap:18px;padding:14px}
  figure{width:min(100%,285px)}
  figure+figure{margin-left:0}
  li{grid-template-columns:42px 1fr 1fr;gap:4px}
  li strong{grid-column:2}
  li time{text-align:left}
  dt{font-size:9px;letter-spacing:.35px}
}
@media print{aside{display:none}main{display:block}section{break-inside:avoid}}
"""


def _label(value: str | None) -> str:
    if value is None:
        return "—"
    return escape(_LABEL.get(value, value.replace("_", " ").capitalize()))


def _title(screen: Image.Image, action: Action | None) -> str:
    """Name only controls found at the actual tap in the synthetic pre-action frame."""
    if action is None:
        return "Screen refresh"
    if action.kind == "tap":
        for color, label in (
            (_DISPLAY, "Display"),
            (_CONTINUE, "Continue"),
            (_OFF, "Dark theme"),
            (_ON, "Dark theme"),
            (_BACK, "Back"),
        ):
            target = _locate(screen, color)
            if (
                target
                and abs(target["x"] - action.x) < 0.5 / screen.width
                and abs(target["y"] - action.y) < 0.5 / screen.height
            ):
                return f"Tap {label}"
    return _label(action.kind)


def _figure(image: Image.Image, caption: str, action: Action | None = None) -> str:
    # Rebuild from pixels so filenames, PNG comments, EXIF and profiles stay out.
    clean = Image.frombytes("RGB", image.size, image.convert("RGB").tobytes())
    buffer = io.BytesIO()
    clean.save(buffer, format="PNG")
    data = base64.b64encode(buffer.getvalue()).decode("ascii")
    marks = legend = ""
    if action is not None and action.x is not None:
        legend = "<span>Touch point</span>"
        for cls, x, y in (("point", action.x, action.y), ("point end", action.x2, action.y2)):
            if x is not None and y is not None:
                left = min(float(x) * image.width, image.width - 1) / image.width
                top = min(float(y) * image.height, image.height - 1) / image.height
                marks += f'<i class="{cls}" style="left:{left:.4%};top:{top:.4%}"></i>'
        if action.x2 is not None:
            legend = "<span>Dashed end</span>"
    return (
        f"<figure><figcaption>{caption}{legend}</figcaption>"
        f'<div class="screen"><img src="data:image/png;base64,{data}" '
        f'alt="{caption} screen">{marks}</div></figure>'
    )


def _event_row(event: RunEvent) -> str:
    source = _SOURCE[event.source]
    elapsed = f"{event.elapsed_ms:.2f} ms" if event.elapsed_ms else "—"
    return (
        f"<li><span>R{event.step:02}</span><span>{_label(event.phase)}</span>"
        f"<span>{source}</span><strong>{_label(event.outcome)}</strong>"
        f"<time>{elapsed}</time></li>"
    )


def write_demo_report(
    path: str | Path,
    frames: list[tuple[Image.Image, Action | None, int]],
    events: list[RunEvent],
) -> None:
    """Write one private HTML artifact for a single offline sandbox run.

    Supply synthetic frames only. The report embeds their visible pixels. Action
    text, task descriptions and image metadata are never used as report fields.
    """
    metrics = RunMetrics()
    changes = []
    reason = None
    last_round = 0
    for event in events:
        metrics(event)
        if event.step < last_round or reason is not None:
            raise ValueError("Expected one ordered demo run.")
        last_round = event.step
        if event.phase == "termination":
            reason = event.outcome
        if (event.phase == "approval" and event.outcome == "stale") or (
            event.phase == "execution" and event.outcome != "error"
        ):
            changes.append(event)
    if not frames or frames[0][1:] != (None, 0) or len(changes) + 1 != len(frames):
        raise ValueError("Expected an initial screen and one frame per refresh or dispatch.")

    nav, cards = [], []
    number = 0
    previous = frames[0][0]
    for i, event in enumerate(changes, 1):
        image, action, count = frames[i]
        refresh = event.phase == "approval"
        if refresh != (action is None) or (action is not None and type(action) is not Action):
            raise ValueError("A refresh has no action. A dispatch requires an Action.")
        if action is not None:
            number += 1
            if event.kind is not None and action.kind != event.kind:
                raise ValueError("Action and event kinds differ.")
        if type(count) is not int or count != number:
            raise ValueError("Frames must follow the executed action count.")
        title = _title(previous, action)
        index = "↻" if refresh else f"{number:02}"
        detail = f"Round {event.step} · <strong>{_SOURCE[event.source]}</strong>"
        note = ""
        if refresh:
            note = '<p class="note">The screen changed during approval. No input was sent.</p>'
        elif event.outcome == "skill_failed":
            note = (
                '<p class="note">The skill check failed. Control returned to the visual policy.</p>'
            )
        nav.append(f'<a href="#step-{i}"><span>{index}</span>{title}</a>')
        cards.append(
            f'<section id="step-{i}"><div class="row">'
            f'<h2><span class="index">{index}</span>{title}</h2>'
            f'<span class="meta">{detail}</span></div>{note}<div class="pair">'
            f'{_figure(previous, "Before", action)}{_figure(image, "After")}</div></section>'
        )
        previous = image
    if not cards:
        cards.append(f'<section><div class="pair">{_figure(previous, "Initial")}</div></section>')

    totals = metrics.summary()
    stats = (
        ("Actions", number),
        ("Predictions", sum(totals["predictions"].values())),
        ("Replans", totals["replans"]),
        ("Fallbacks", totals["fallbacks"]),
    )
    summary = "".join(f"<div><dt>{key}</dt><dd>{n}</dd></div>" for key, n in stats)
    status = _label(reason) if reason else "Run incomplete"
    state = "ok" if reason == "verified" else ""
    rows = "".join(_event_row(event) for event in events)
    with private_file(path) as output:
        output.write(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:;
 style-src 'unsafe-inline'; script-src 'none'; base-uri 'none'; form-action 'none'">
<title>GUIHorizon · Action trace</title><style>{_STYLE}</style></head>
<body id="top"><header><strong>GUIHorizon</strong><small>Offline demo</small></header>
<div class="row hero"><div><h1>Action trace</h1>
<p>Skills and a visual policy operate on synthetic screens. No device or model was used.</p>
</div><span class="status {state}">{status}</span></div>
<main><aside><dl>{summary}</dl><nav aria-label="Screen changes"><b>Timeline</b>
{''.join(nav)}<a href="#events">Event log ↓</a></nav></aside>
<div>{''.join(cards)}<details id="events" open>
<summary>Event log · {len(events)}</summary><ol>{rows}</ol></details>
<footer><a href="#top">Back to top ↑</a></footer></div></main></body></html>
""")
