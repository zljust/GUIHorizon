"""Two independent browser experiments on labelled controls and visible tables.

These functions only propose a button index or a draft. They do not register
Android skills or run a browser, model, simulator or device.
"""

from .exploration import Grid, Learner, Proposal, recommend
from .navigation import RULES, Demonstration, Rule, distill, navigate

__all__ = [
    "RULES",
    "Demonstration",
    "Grid",
    "Learner",
    "Proposal",
    "Rule",
    "distill",
    "navigate",
    "recommend",
]
