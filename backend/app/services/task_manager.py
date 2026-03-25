"""
全局任务管理器 - 管理异步任务执行和服务状态

状态机：
- idle: 空闲，可以开始新任务
- running: 运行中，可以点击"紧急停止"
- completed: 运行完成，可以使用"视频导出选项"，可以点击"清除任务"
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from app.utils.json_loader import read_json, write_json
from app.config import DATA_DIR


logger = logging.getLogger(__name__)


class ServiceState(Enum):
    """服务状态"""
    IDLE = "idle"          # 空闲
    RUNNING = "running"    # 运行中
    COMPLETED = "completed"  # 运行完成


class TaskManager:
    """
    全局任务管理器 - 单例模式
    
    负责：
    1. 管理当前任务状态（idle/running/completed）
    2. 异步执行任务
    3. 支持紧急停止任务（running -> idle）
    4. 支持清除任务（completed -> idle）
    5. 持久化状态到文件，支持重启后恢复
    """
    
    _instance: TaskManager | None = None
    
    def __new__(cls) -> TaskManager:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance
    
    def __init__(self) -> None:
        if self._initialized:
            return
        
        self._state = ServiceState.IDLE
        self._current_task_id: str | None = None
        self._current_task_future: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        
        # 状态文件路径
        self._status_file = DATA_DIR / "service_status.json"
        
        self._initialized = True
        
        # 尝试恢复之前的状态
        self._load_status()
    
    def _load_status(self) -> None:
        """从文件加载状态（重启后恢复）"""
        if not self._status_file.exists():
            return
        
        try:
            data = read_json(self._status_file)
            saved_state = data.get("state")
            saved_task_id = data.get("task_id")
            
            if saved_state == "running" and saved_task_id:
                # 如果发现之前有运行中的任务，标记为中断
                logger.warning("[TaskManager] Found interrupted task: %s", saved_task_id)
                self._mark_interrupted(saved_task_id)
                self._state = ServiceState.IDLE
                self._current_task_id = None
            elif saved_state == "completed" and saved_task_id:
                # 恢复完成状态
                self._state = ServiceState.COMPLETED
                self._current_task_id = saved_task_id
                logger.info("[TaskManager] Restored completed task: %s", saved_task_id)
            
            self._save_status()
        except Exception as e:
            logger.error("[TaskManager] Failed to load status: %s", e)
    
    def _save_status(self) -> None:
        """保存状态到文件"""
        try:
            data = {
                "state": self._state.value,
                "task_id": self._current_task_id,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            write_json(self._status_file, data)
        except Exception as e:
            logger.error("[TaskManager] Failed to save status: %s", e)
    
    def _mark_interrupted(self, task_id: str) -> None:
        """标记任务为中断状态"""
        from app.utils.file_manager import TaskFileManager
        
        fm = TaskFileManager()
        status_file = fm.status_file(task_id)
        
        if status_file.exists():
            try:
                status = read_json(status_file)
                if status.get("status") == "processing":
                    status["status"] = "failed"
                    status["message"] = "任务被中断（服务重启）"
                    status["updated_at"] = datetime.now(timezone.utc).isoformat()
                    write_json(status_file, status)
                    logger.info("[TaskManager] Marked task %s as interrupted", task_id)
            except Exception as e:
                logger.error("[TaskManager] Failed to mark interrupted: %s", e)
    
    @property
    def state(self) -> ServiceState:
        return self._state
    
    @property
    def current_task_id(self) -> str | None:
        return self._current_task_id
    
    def get_service_status(self) -> dict[str, Any]:
        """获取服务状态（用于前端查询）"""
        return {
            "state": self._state.value,  # "idle" | "running" | "completed"
            "current_task_id": self._current_task_id,
        }
    
    async def start_task(self, task_id: str, task_service: Any) -> dict[str, Any]:
        """
        启动异步任务
        
        状态转换: idle -> running
        """
        if self._state == ServiceState.RUNNING:
            return {
                "success": False,
                "error": "服务正在运行中，无法启动新任务",
                "current_task_id": self._current_task_id,
            }
        
        if self._state == ServiceState.COMPLETED:
            return {
                "success": False,
                "error": "请先清除当前任务再开始新任务",
                "current_task_id": self._current_task_id,
            }
        
        # 清除停止事件
        self._stop_event.clear()
        
        # 设置状态
        self._state = ServiceState.RUNNING
        self._current_task_id = task_id
        self._save_status()
        
        logger.info("[TaskManager] Starting task: %s", task_id)
        
        # 创建异步任务
        self._current_task_future = asyncio.create_task(
            self._run_task(task_id, task_service)
        )
        
        return {
            "success": True,
            "task_id": task_id,
            "message": "任务已启动",
        }
    
    async def _run_task(self, task_id: str, task_service: Any) -> None:
        """运行任务（内部方法）"""
        try:
            # 执行实际任务
            result = await task_service.process_task(task_id)
            
            # 任务成功完成，转换到 completed 状态
            self._state = ServiceState.COMPLETED
            logger.info("[TaskManager] Task %s completed", task_id)
            
        except asyncio.CancelledError:
            logger.warning("[TaskManager] Task %s was cancelled", task_id)
            self._mark_task_failed(task_id, "任务被用户取消")
            self._state = ServiceState.IDLE
            self._current_task_id = None
            
        except Exception as e:
            logger.exception("[TaskManager] Task %s failed: %s", task_id, e)
            self._mark_task_failed(task_id, str(e))
            self._state = ServiceState.IDLE
            self._current_task_id = None
            
        finally:
            self._current_task_future = None
            self._save_status()
    
    def _mark_task_failed(self, task_id: str, message: str) -> None:
        """标记任务为失败状态"""
        from app.utils.file_manager import TaskFileManager
        
        fm = TaskFileManager()
        status_file = fm.status_file(task_id)
        
        try:
            if status_file.exists():
                status = read_json(status_file)
            else:
                status = {"task_id": task_id}
            
            status["status"] = "failed"
            status["message"] = message
            status["updated_at"] = datetime.now(timezone.utc).isoformat()
            write_json(status_file, status)
        except Exception as e:
            logger.error("[TaskManager] Failed to mark task failed: %s", e)
    
    async def stop_task(self) -> dict[str, Any]:
        """
        紧急停止当前任务
        
        状态转换: running -> idle
        """
        if self._state != ServiceState.RUNNING:
            return {
                "success": False,
                "error": "没有正在运行的任务",
            }
        
        task_id = self._current_task_id
        logger.warning("[TaskManager] Stopping task: %s", task_id)
        
        # 设置停止事件
        self._stop_event.set()
        
        # 取消 asyncio 任务
        if self._current_task_future and not self._current_task_future.done():
            self._current_task_future.cancel()
            try:
                await asyncio.wait_for(self._current_task_future, timeout=5.0)
            except asyncio.TimeoutError:
                logger.error("[TaskManager] Task %s did not stop in time", task_id)
            except asyncio.CancelledError:
                pass
        
        # 杀死子进程
        await self._kill_subprocesses()
        
        # 标记任务为失败
        self._mark_task_failed(task_id, "任务被用户紧急停止")
        
        # 清理状态
        self._state = ServiceState.IDLE
        self._current_task_id = None
        self._current_task_future = None
        self._save_status()
        
        logger.info("[TaskManager] Task %s stopped", task_id)
        
        return {
            "success": True,
            "task_id": task_id,
            "message": "任务已停止",
        }
    
    async def _kill_subprocesses(self) -> None:
        """杀死所有子进程（用于紧急停止）"""
        import psutil
        
        current_process = psutil.Process()
        children = current_process.children(recursive=True)
        
        for child in children:
            try:
                logger.warning("[TaskManager] Killing subprocess: %s", child.pid)
                child.terminate()
            except Exception as e:
                logger.error("[TaskManager] Failed to kill subprocess %s: %s", child.pid, e)
        
        # 等待进程结束
        gone, alive = psutil.wait_procs(children, timeout=3)
        
        # 强制杀死剩余进程
        for child in alive:
            try:
                logger.warning("[TaskManager] Force killing subprocess: %s", child.pid)
                child.kill()
            except Exception as e:
                logger.error("[TaskManager] Failed to force kill %s: %s", child.pid, e)
    
    async def clear_task(self) -> dict[str, Any]:
        """
        清除当前任务
        
        状态转换: completed -> idle
        """
        if self._state != ServiceState.COMPLETED:
            return {
                "success": False,
                "error": "没有已完成的任务需要清除",
            }
        
        task_id = self._current_task_id
        logger.info("[TaskManager] Clearing task: %s", task_id)
        
        # 清理状态
        self._state = ServiceState.IDLE
        self._current_task_id = None
        self._save_status()
        
        return {
            "success": True,
            "task_id": task_id,
            "message": "任务已清除",
        }
    
    def check_stop(self) -> None:
        """
        检查是否需要停止，如果需要则抛出 CancelledError
        供任务内部在长耗时操作前调用
        """
        if self._stop_event.is_set():
            raise asyncio.CancelledError("任务被用户停止")


# 全局任务管理器实例
task_manager = TaskManager()
