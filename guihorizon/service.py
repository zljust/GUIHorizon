"""Compatibility exports for applications using the original task protocol."""

from guihorizon_server.service import DEMO_TASK, TaskInbox, TaskRequest, serve

__all__ = ["DEMO_TASK", "TaskInbox", "TaskRequest", "serve"]
