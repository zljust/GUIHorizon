"""Navigation on visible browser labels. Nothing here clicks, writes or submits.

A signature combines the page family, last action and sorted routing controls.
Support counts agreeing demonstrations, including repeated visits. The previous
action may describe a write, but it is never replayed as part of the rule.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from typing import NamedTuple

_NAV = {"工单箱", "返回事务中心", "重读工单", "查看工单", "返回列表", "工作台", "查询回执", "返回"}
_GUARDS = {"关闭工单", "提交变更", "取消", "结束任务"}
_LIST = ("工作台", "结束任务", "返回列表")
_DETAIL = ("工作台", "结束任务", "返回")


class Rule(NamedTuple):
    title: str
    previous: str
    menu: tuple[str, ...]
    action: str
    support: int


# Only the two slots below can vary with the request. No example IDs are stored.
RULES = (
    Rule("事务中心", "提交变更", ("查看工单", "返回事务中心"), "查看工单", 864),
    Rule("事务中心", "提交变更", ("返回事务中心", "重读工单"), "重读工单", 288),
    Rule("事务中心", "无", ("$app", "工单箱"), "工单箱", 864),
    Rule("事务中心", "返回事务中心", ("$app", "工单箱"), "$app", 1152),
    Rule("工单", "$ticket", ("工单箱", "返回事务中心"), "返回事务中心", 864),
    Rule("工单", "重读工单", ("工单箱", "返回事务中心"), "返回事务中心", 288),
    Rule("工单箱", "工单箱", ("$ticket", "返回事务中心"), "$ticket", 864),
    Rule("书架", "复制整条", _LIST, "工作台", 120),
    Rule("云盘·", "归档文件", _DETAIL, "工作台", 383),
    Rule("云盘·", "查询回执", _DETAIL, "工作台", 25),
    Rule("会议", "复制整条", _LIST, "工作台", 144),
    Rule("商城", "复制整条", _LIST, "工作台", 168),
    Rule("地图", "复制整条", _LIST, "工作台", 168),
    Rule("天气", "复制整条", _LIST, "工作台", 120),
    Rule("待办·", "新增待办", _DETAIL, "工作台", 378),
    Rule("待办·", "查询回执", _DETAIL, "工作台", 40),
    Rule("快递", "复制整条", _LIST, "工作台", 96),
    Rule("手记·", "保存笔记", _DETAIL, "工作台", 383),
    Rule("手记·", "查询回执", _DETAIL, "工作台", 38),
    Rule("播客", "复制整条", _LIST, "工作台", 96),
    Rule("播客", "复制时长", _LIST, "工作台", 10),
    Rule("日程·", "创建日程", _DETAIL, "工作台", 396),
    Rule("日程·", "查询回执", _DETAIL, "工作台", 35),
    Rule("看板", "复制整条", _LIST, "工作台", 144),
    Rule("票务", "复制整条", _LIST, "工作台", 240),
    Rule("私信·", "发送消息", _DETAIL, "工作台", 371),
    Rule("私信·", "查询回执", _DETAIL, "工作台", 39),
    Rule("课堂", "复制学分", _LIST, "工作台", 12),
    Rule("课堂", "复制整条", _LIST, "工作台", 96),
    Rule("车票", "复制整条", _LIST, "工作台", 192),
    Rule("运动", "复制整条", _LIST, "工作台", 120),
    Rule("速算", "合计", _LIST, "工作台", 120),
    Rule("速算", "较低项", _LIST, "工作台", 72),
    Rule("邮箱·", "发送邮件", _DETAIL, "工作台", 393),
    Rule("邮箱·", "查询回执", _DETAIL, "工作台", 39),
    Rule("酒店", "复制整条", _LIST, "工作台", 216),
    Rule("钱包", "复制整条", _LIST, "工作台", 96),
    Rule("钱包", "复制记账", _LIST, "工作台", 16),
)


def _identify(title, previous, buttons, ticket, app):
    slots = {value: name for value, name in ((ticket, "$ticket"), (app, "$app")) if value}
    if (
        len(buttons) != len(set(buttons))
        or any(s.startswith("$") for s in (*buttons, previous, *slots))
        or any(s in _NAV or s in _GUARDS for s in slots)
        or (ticket and ticket == app)
    ):
        return None
    title = re.sub(r"^工单 [0-9A-F]+$", "工单", title)
    if "·" in title:
        title = title.split("·", 1)[0].strip() + "·"
    symbols = tuple(slots.get(b, b) for b in buttons)
    menu = tuple(sorted(s for s in symbols if s in _NAV or s in _GUARDS or s in slots.values()))
    choices = {i: s for i, s in enumerate(symbols) if s in _NAV or s in slots.values()}
    return (title, slots.get(previous, previous), menu), choices


def navigate(
    title: str,
    previous: str,
    buttons: Sequence[str],
    *,
    ticket: str | None = None,
    app: str | None = None,
    rules: Sequence[Rule] = RULES,
) -> int | None:
    """Return a unique zero-based button index, or defer. Bind slots from the request only."""
    found = _identify(title, previous, buttons, ticket, app)
    if not found:
        return None
    signature, choices = found
    actions = {r.action for r in rules if r[:3] == signature}
    hits = [i for i, symbol in choices.items() if symbol in actions]
    return hits[0] if len(actions) == len(hits) == 1 else None


class Demonstration(NamedTuple):
    title: str
    previous: str
    buttons: tuple[str, ...]
    chosen: int
    ticket: str | None = None
    app: str | None = None


def distill(examples: Iterable[Demonstration]) -> tuple[Rule, ...]:
    """Require ten or more unanimous votes. Any non-navigation vote vetoes the signature."""
    votes = defaultdict(Counter)
    for d in examples:
        found = _identify(d.title, d.previous, d.buttons, d.ticket, d.app)
        if found:
            signature, choices = found
            votes[signature][choices.get(d.chosen)] += 1
    return tuple(
        Rule(*signature, action, count)
        for signature, counts in sorted(votes.items())
        for action, count in counts.items()
        if len(counts) == 1 and action is not None and count >= 10
    )
