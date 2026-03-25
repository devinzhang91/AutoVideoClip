"""Remotion 渲染服务

负责与 Remotion CLI 交互，提供预览和渲染功能
"""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import Any

import httpx

from app.config import DATA_DIR

logger = logging.getLogger(__name__)

# 共享 Chrome 缓存目录（Remotion 默认下载到 node_modules/.remotion/）
REPO_ROOT = DATA_DIR.parent
SHARED_CHROME_DIR = REPO_ROOT / "remotion" / "node_modules" / ".remotion"


class RemotionService:
    """Remotion 服务，支持远程 API 调用和本地项目渲染"""

    def __init__(self, system_config: dict[str, Any]) -> None:
        remotion_cfg = system_config.get("remotion", {})
        self.url = remotion_cfg.get("service_url", "http://localhost:3001")
        self.timeout = int(remotion_cfg.get("timeout", 600))
        self.enabled = remotion_cfg.get("enabled", True)
        self.preview_port = int(remotion_cfg.get("preview_port", 3001))
        # 跟踪当前预览服务器运行的项目目录
        self._current_preview_project_dir: Path | None = None
        logger.info("[RemotionService] Initialized: url=%s, timeout=%d, enabled=%s", 
                   self.url, self.timeout, self.enabled)

    async def render(self, remotion_input: dict[str, Any]) -> dict[str, Any]:
        """通过远程 API 渲染（旧方式，保持兼容）"""
        try:
            endpoint = f"{self.url.rstrip('/')}/api/render"
            logger.info("[Remotion] Remote render start: endpoint=%s task_id=%s", 
                       endpoint, remotion_input.get("task_id"))
            async with httpx.AsyncClient(timeout=float(self.timeout)) as client:
                resp = await client.post(endpoint, json=remotion_input)
            resp.raise_for_status()
            result = resp.json()
            logger.info("[Remotion] Remote render success: task_id=%s", remotion_input.get("task_id"))
            return result
        except Exception as exc:
            logger.exception("[Remotion] Remote render failed: task_id=%s", remotion_input.get("task_id"))
            raise

    async def render_project(self, project_dir: Path, remotion_input: dict[str, Any]) -> dict[str, Any]:
        """渲染本地 Remotion 项目
        
        Args:
            project_dir: Remotion 项目目录
            remotion_input: remotion 输入配置
            
        Returns:
            渲染结果
        """
        task_id = remotion_input.get("task_id", "unknown")
        output_dir = project_dir / "out"
        output_file = output_dir / "video.mp4"
        
        comp = remotion_input.get("composition", {})
        logger.info("[Remotion] Render start: task=%s frames=%d", task_id, comp.get("duration_in_frames", 0))
        
        try:
            # 确保输出目录存在
            output_dir.mkdir(parents=True, exist_ok=True)
            
            # 检查依赖是否安装
            if not (project_dir / "node_modules").exists():
                logger.info("[Remotion] Installing npm dependencies...")
                install_result = subprocess.run(
                    ["npm", "install"],
                    cwd=project_dir,
                    capture_output=True,
                    text=True,
                    timeout=300,
                    check=True
                )
                logger.debug("[Remotion] npm dependencies installed")
            else:
                logger.debug("[Remotion] npm dependencies ready")
            
            # 执行渲染
            logger.debug("[Remotion] Command: npx remotion render VideoComposition %s", output_file)
            
            # 设置环境变量使用共享 Chrome
            env = os.environ.copy()
            env["REMOTION_CHROME_HEADLESS_SHELL_CACHE_DIR"] = str(SHARED_CHROME_DIR)
            
            render_result = subprocess.run(
                ["npx", "remotion", "render", "VideoComposition", str(output_file)],
                cwd=project_dir,
                capture_output=True,
                text=True,
                timeout=self.timeout,
                check=True,
                env=env
            )
            
            logger.info("[Remotion] Render completed")
            
            # 检查输出文件
            if output_file.exists():
                file_size_mb = output_file.stat().st_size / (1024 * 1024)
                logger.debug("[Remotion] Output size: %.2f MB", file_size_mb)
            else:
                logger.warning("[Remotion] Output not found: %s", output_file)
            
            return {
                "success": True,
                "task_id": task_id,
                "output_path": str(output_file),
                "output_url": f"/api/tasks/{task_id}/video",
                "message": "Video rendered successfully",
            }
            
        except subprocess.CalledProcessError as e:
            logger.error("[Remotion] Render failed: exit_code=%d", e.returncode)
            raise RuntimeError(f"Remotion rendering failed: {e.stderr}")
        except Exception as exc:
            logger.exception("[Remotion] Unexpected error during render: task_id=%s", task_id)
            raise

    def start_preview(self, project_dir: Path, port: int = None) -> subprocess.Popen:
        """启动预览服务器
        
        Args:
            project_dir: Remotion 项目目录
            port: 预览端口（默认使用配置中的端口）
            
        Returns:
            子进程对象
        """
        if port is None:
            port = self.preview_port
            
        logger.info("[RemotionPreview] Starting: port=%d", port)
        
        try:
            # 检查依赖是否安装
            if not (project_dir / "node_modules").exists():
                logger.info("[RemotionPreview] Installing npm dependencies...")
                install_result = subprocess.run(
                    ["npm", "install"],
                    cwd=project_dir,
                    capture_output=True,
                    text=True,
                    timeout=300,
                    check=True
                )
                logger.debug("[RemotionPreview] npm install completed")
            else:
                logger.debug("[RemotionPreview] Dependencies ready")
            
            # 启动预览服务器
            logger.debug("[RemotionPreview] Command: npx remotion studio --port %d", port)
            
            # 设置环境变量使用共享 Chrome
            env = os.environ.copy()
            env["REMOTION_CHROME_HEADLESS_SHELL_CACHE_DIR"] = str(SHARED_CHROME_DIR)
            
            process = subprocess.Popen(
                ["npx", "remotion", "studio", "--port", str(port)],
                cwd=project_dir,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env
            )
            
            logger.info("[RemotionPreview] Studio process started: PID=%d", process.pid)
            return process
            
        except Exception as exc:
            logger.exception("[RemotionPreview] Failed to start: %s", exc)
            raise

    def check_preview_status(self, port: int = None) -> bool:
        """检查预览服务器是否运行
        
        Args:
            port: 预览端口（默认使用配置中的端口）
            
        Returns:
            是否运行中
        """
        if port is None:
            port = self.preview_port
            
        import socket
        try:
            with socket.create_connection(("localhost", port), timeout=1):
                return True
        except (socket.timeout, ConnectionRefusedError):
            return False

    def stop_preview(self, port: int = None) -> bool:
        """停止预览服务器
        
        Args:
            port: 预览端口（默认使用配置中的端口）
            
        Returns:
            是否成功停止
        """
        if port is None:
            port = self.preview_port
            
        try:
            # 使用更精确的命令停止特定端口的 remotion studio 进程
            import subprocess
            result = subprocess.run(
                ["pkill", "-f", f"remotion studio --port {port}"],
                capture_output=True,
                check=False
            )
            # 同时尝试停止更通用的模式（兼容不同启动方式）
            subprocess.run(
                ["pkill", "-f", f"remotion.*--port.*{port}"],
                capture_output=True,
                check=False
            )
            logger.info("[RemotionPreview] Stopped preview server on port %d", port)
            self._current_preview_project_dir = None
            return True
        except Exception as exc:
            logger.warning("[RemotionPreview] Error stopping preview server: %s", exc)
            return False

    async def get_preview_url(self, task_id: str, project_dir: Path, auto_start: bool = True) -> str | None:
        """获取预览 URL，如果服务未启动则自动启动
        
        如果预览服务器已经在运行但指向不同的项目目录，会先停止现有服务器
        然后在新项目目录下重新启动。
        
        Args:
            task_id: 任务 ID
            project_dir: 项目目录
            auto_start: 如果服务未运行是否自动启动
            
        Returns:
            预览 URL 或 None
        """
        port = self.preview_port
        
        # 检查预览服务器是否已经在运行
        if self.check_preview_status(port):
            # 检查当前运行的项目目录是否与请求的项目目录相同
            if self._current_preview_project_dir == project_dir:
                url = f"http://localhost:{port}"
                logger.debug("[RemotionPreview] Already running for same project: %s", url)
                return url
            else:
                # 项目目录不同，需要停止现有服务器并重新启动
                logger.info("[RemotionPreview] Project directory changed, restarting preview server...")
                logger.debug("[RemotionPreview] Old: %s", self._current_preview_project_dir)
                logger.debug("[RemotionPreview] New: %s", project_dir)
                self.stop_preview(port)
                # 等待端口释放
                import asyncio
                await asyncio.sleep(2)
        
        if auto_start and project_dir.exists():
            try:
                process = self.start_preview(project_dir, port)
                # 更新当前预览项目目录
                self._current_preview_project_dir = project_dir
                
                # 等待服务启动
                import asyncio
                logger.debug("[RemotionPreview] Waiting for server...")
                for i in range(60):  # 最多等待 60 秒
                    await asyncio.sleep(1)
                    if self.check_preview_status(port):
                        url = f"http://localhost:{port}"
                        logger.info("[RemotionPreview] Ready: %s (%ds)", url, i+1)
                        return url
                    if i % 10 == 0:
                        logger.debug("[RemotionPreview] Waiting... (%ds)", i+1)
                
                logger.error("[RemotionPreview] Timeout")
                return None
                
            except Exception as exc:
                logger.exception("[RemotionPreview] Failed to start: task_id=%s", task_id)
                return None
        
        logger.warning("[RemotionPreview] Project not found: %s", project_dir)
        return None
