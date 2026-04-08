"""本地模型并发控制模块.

解决本地模型资源有限导致的并发超时问题:
- 本地模型(ASR/LLM/Image)默认串行执行
- 云端模型允许并发
- 支持跨类型串行配置(LLM全部完成后再Image)
"""

from __future__ import annotations

import asyncio
import logging
from enum import Enum
from typing import Any, Callable

logger = logging.getLogger(__name__)


class ModelType(str, Enum):
    """模型类型."""

    ASR = "asr"
    LLM = "llm"
    IMAGE = "image"


class ProviderType(str, Enum):
    """提供商类型."""

    LOCAL = "local"
    CLOUD = "cloud"


# 本地提供商映射
LOCAL_PROVIDERS = {
    ModelType.ASR: {"qwen", "funasr"},
    ModelType.LLM: {"ollama"},
    ModelType.IMAGE: {"comfyui"},
}


class LocalModelConcurrencyController:
    """本地模型并发控制器.

    确保本地模型请求串行执行,避免资源竞争导致超时.

    使用方式:
        controller = LocalModelConcurrencyController()

        # 在本地模型服务中使用
        async with controller.acquire(ModelType.LLM, provider_name):
            # 执行本地LLM请求
            result = await llm_generate(...)

        # 跨类型串行配置
        controller = LocalModelConcurrencyController(cross_type_sequential=True)
        # LLM和Image会共享同一个锁,确保LLM全部完成后再执行Image
    """

    def __init__(self, cross_type_sequential: bool = False) -> None:
        """初始化并发控制器.

        Args:
            cross_type_sequential: 是否跨类型串行.
                - False(默认): 同类型串行,不同类型并行(LLM和Image可同时执行)
                - True: 所有本地模型共享一个锁,完全串行
        """
        self.cross_type_sequential = cross_type_sequential

        if cross_type_sequential:
            # 所有本地模型共享一个锁
            self._global_lock = asyncio.Lock()
            self._locks: dict[ModelType, asyncio.Lock] = {}
            logger.info("[Concurrency] 跨类型串行模式: 所有本地模型完全串行")
        else:
            # 每种类型有自己的锁
            self._global_lock = None
            self._locks = {
                ModelType.ASR: asyncio.Lock(),
                ModelType.LLM: asyncio.Lock(),
                ModelType.IMAGE: asyncio.Lock(),
            }
            logger.info("[Concurrency] 同类型串行模式: LLM/Image/ASR各自串行,可并行")

        # 跟踪当前正在执行的请求
        self._current_tasks: dict[ModelType, str | None] = {
            ModelType.ASR: None,
            ModelType.LLM: None,
            ModelType.IMAGE: None,
        }

    def _is_local_provider(self, model_type: ModelType, provider: str) -> bool:
        """判断是否为本地提供商."""
        local_set = LOCAL_PROVIDERS.get(model_type, set())
        return provider.lower() in local_set

    async def acquire(
        self,
        model_type: ModelType,
        provider: str,
        task_info: str = "",
    ) -> LocalModelLock:
        """获取执行锁.

        Args:
            model_type: 模型类型
            provider: 提供商名称
            task_info: 任务信息(用于日志)

        Returns:
            上下文管理器,用于with语句
        """
        is_local = self._is_local_provider(model_type, provider)

        if not is_local:
            # 云端模型,无需锁定
            return LocalModelLock(None, model_type, provider, task_info, is_local, self)

        # 本地模型,需要获取锁
        if self.cross_type_sequential and self._global_lock:
            lock = self._global_lock
            lock_type = "global"
        else:
            lock = self._locks.get(model_type)
            lock_type = model_type.value

        if lock:
            logger.debug(
                "[Concurrency] 等待 %s 锁: %s - %s",
                lock_type,
                provider,
                task_info,
            )
            await lock.acquire()
            self._current_tasks[model_type] = task_info
            logger.info(
                "[Concurrency] 获取 %s 锁: %s - %s",
                lock_type,
                provider,
                task_info,
            )

        return LocalModelLock(lock, model_type, provider, task_info, is_local, self)

    def release(
        self,
        lock: asyncio.Lock | None,
        model_type: ModelType,
        task_info: str,
    ) -> None:
        """释放锁(通常由LocalModelLock调用)."""
        if lock:
            lock.release()
            self._current_tasks[model_type] = None
            logger.info("[Concurrency] 释放锁: %s - %s", model_type.value, task_info)

    def get_status(self) -> dict[str, Any]:
        """获取当前并发状态."""
        return {
            "cross_type_sequential": self.cross_type_sequential,
            "current_tasks": {
                k.value: v for k, v in self._current_tasks.items()
            },
            "locks_status": {
                k.value: v.locked() if v else False
                for k, v in (self._locks or {}).items()
            },
        }


class LocalModelLock:
    """本地模型锁上下文管理器."""

    def __init__(
        self,
        lock: asyncio.Lock | None,
        model_type: ModelType,
        provider: str,
        task_info: str,
        is_local: bool,
        controller: LocalModelConcurrencyController | None = None,
    ):
        self.lock = lock
        self.model_type = model_type
        self.provider = provider
        self.task_info = task_info
        self.is_local = is_local
        self._controller = controller

    async def __aenter__(self) -> LocalModelLock:
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        if self.lock and self._controller:
            self._controller.release(self.lock, self.model_type, self.task_info)

    def __repr__(self) -> str:
        return f"LocalModelLock({self.model_type}, {self.provider}, locked={self.lock.locked() if self.lock else False})"


# 全局并发控制器实例
_default_controller: LocalModelConcurrencyController | None = None


def get_concurrency_controller(
    cross_type_sequential: bool = False,
) -> LocalModelConcurrencyController:
    """获取全局并发控制器实例.

    Args:
        cross_type_sequential: 是否跨类型串行

    Returns:
        LocalModelConcurrencyController实例
    """
    global _default_controller
    if _default_controller is None:
        _default_controller = LocalModelConcurrencyController(cross_type_sequential)
    return _default_controller


def reset_concurrency_controller() -> None:
    """重置全局并发控制器(主要用于测试)."""
    global _default_controller
    _default_controller = None
