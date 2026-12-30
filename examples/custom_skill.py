"""Exercise a visual skill on two in-memory pages without a model or device."""

from PIL import Image, ImageDraw

from guihorizon import Action, Observation, Skill, SkillRegistry


def page(active: bool) -> Image.Image:
    frame = Image.new("RGB", (320, 480), "white")
    ImageDraw.Draw(frame).rectangle((80, 210, 240, 270), fill="green" if active else "blue")
    return frame


def bind(view: Observation) -> dict | None:
    if view.instruction != "Select the blue tile" or view.screen.mode != "RGB":
        return None
    mask = view.screen.getchannel("B").point(lambda p: 255 if p > 200 else 0)
    red = view.screen.getchannel("R").point(lambda p: 255 if p < 40 else 0)
    bounds = Image.composite(mask, Image.new("L", mask.size), red).getbbox()
    if not bounds:
        return None
    left, top, right, bottom = bounds
    center = ((left + right) // 2, (top + bottom) // 2)
    if view.screen.getpixel(center) != (0, 0, 255):
        return None
    return {"center": center, "size": view.screen.size}


def tap(params: dict) -> Action:
    x, y = params["center"]
    width, height = params["size"]
    return Action("tap", x=x / width, y=y / height)


def changed(before: Observation, after: Observation, params: dict) -> bool:
    return before.screen.size == after.screen.size and after.screen.getpixel(params["center"]) == (
        0,
        128,
        0,
    )


tile = Skill("select-tile", bind, tap, changed)

if __name__ == "__main__":
    registry = SkillRegistry([tile])
    before = Observation("Select the blue tile", page(False), (), 1)
    proposal = registry.select(before)
    assert proposal is not None
    after = Observation(before.instruction, page(True), (proposal.action,), 1)
    print(proposal.action.to_history())
    print("Simulated visual check:", proposal.verified(before, after))
