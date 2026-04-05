"""Task-related models."""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class TaskStatus:
    """Task status model."""

    task_id: str
    step: str = ""
    progress: int = 0
    status: str = "pending"
    message: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "step": self.step,
            "progress": self.progress,
            "status": self.status,
            "message": self.message,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TaskStatus":
        return cls(
            task_id=data.get("task_id", ""),
            step=data.get("step", ""),
            progress=data.get("progress", 0),
            status=data.get("status", "pending"),
            message=data.get("message", ""),
            updated_at=data.get("updated_at", ""),
        )


@dataclass
class Task:
    """Task model."""

    task_id: str
    config: dict[str, Any] = field(default_factory=dict)
    videos: list[dict[str, Any]] = field(default_factory=list)
    script: str = ""
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "config": self.config,
            "videos": self.videos,
            "script": self.script,
            "created_at": self.created_at,
        }
