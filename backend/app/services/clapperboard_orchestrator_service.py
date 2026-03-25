from __future__ import annotations

import asyncio
import difflib
import logging
import math
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from app.config import load_prompt_template
from app.services.llm_service import LLMService
from app.utils.file_manager import TaskFileManager
from app.utils.json_loader import read_json, write_json

logger = logging.getLogger(__name__)

_PUNCT_RE = re.compile(r"[\s\u3000，。！？；：、,.!?;:'\"“”‘’()（）\[\]{}<>《》/\\\-—_~`|+*=^%$#@&]")


class ClapperboardOrchestratorService:
    """Lightweight clapperboard orchestration in main backend.

    This service creates scene-level intermediate artifacts and placeholder media.
    It keeps workflow deterministic and can be replaced by remote clapperboard service later.
    """

    def __init__(self, fm: TaskFileManager, system_config: dict[str, Any] | None = None, llm_config: dict[str, Any] | None = None) -> None:
        self.fm = fm
        self.system_config = system_config or {}
        self.llm_config = llm_config or {}
        self.prompt_llm = LLMService(self.llm_config) if self.llm_config else None
        self.clapper_prompts = load_prompt_template("clapperboard_prompts.json")

    def _now(self) -> str:
        return datetime.now(tz=timezone.utc).isoformat()

    def _normalize(self, text: str) -> str:
        text = (text or "").lower()
        text = _PUNCT_RE.sub("", text)
        return text.strip()

    def _is_meaningful_text(self, text: str) -> bool:
        return bool(self._normalize(text))

    def _safe_float(self, value: Any, default: float = 0.0) -> float:
        try:
            return float(value)
        except Exception:
            return default

    def _get_clapper_prompt(self, *keys: str, default: Any = "") -> Any:
        node: Any = self.clapper_prompts
        for key in keys:
            if not isinstance(node, dict):
                return default
            node = node.get(key)
        return node if node is not None else default

    def _resolve_style_description(self, style: str) -> str:
        prompt_styles = self._get_clapper_prompt("prompt_generator", "styles", default={})
        style_alias = {
            "8-bit风格化": "8bit像素",
            "8-bit像素": "8bit像素",
            "8bit": "8bit像素",
            "8-bit": "8bit像素",
        }
        key = style_alias.get(style, style)
        return str(prompt_styles.get(key) or prompt_styles.get("8bit像素") or prompt_styles.get("扁平矢量") or "flat design illustration")

    def _volcengine_credentials(self) -> tuple[str, str]:
        providers = self.llm_config.get("providers", {}) if isinstance(self.llm_config, dict) else {}
        active = self.llm_config.get("active_provider", "") if isinstance(self.llm_config, dict) else ""
        provider = providers.get(active) or providers.get("volcano_llm") or {}
        api_key = str(provider.get("api_key") or os.getenv(str(provider.get("api_key_env") or ""), "")).strip()
        base_url = str(provider.get("base_url") or "https://ark.cn-beijing.volces.com/api/v3").rstrip("/")
        return api_key, base_url

    def _image_size(self, config: dict[str, Any]) -> str:
        image_size = str(config.get("image_size", "2K") or "2K").strip().upper()
        if image_size == "2K":
            return "1536x2730"
        if "x" in image_size.lower():
            return image_size.lower()
        return "1080x1920"

    def _resolve_image_model(self, config: dict[str, Any]) -> str:
        model = str(config.get("image_model", "")).strip()
        return model or "doubao-seedream-4-5-251128"

    def _resolve_video_model(self, config: dict[str, Any]) -> str:
        model = str(config.get("video_model", "")).strip()
        return model or "doubao-seedance-1-5-pro-251215"

    def _duration_to_video_seconds(self, duration_sec: float) -> int:
        # Seedance duration must be integer and we round up to avoid under-duration.
        return max(4, min(12, int(math.ceil(max(0.2, duration_sec)))))

    def _build_video_clip_plan(self, total_duration_sec: float) -> list[dict[str, Any]]:
        rounded_total = max(4, int(math.ceil(max(0.2, total_duration_sec))))
        if rounded_total <= 12:
            return [{"mode": "sequential", "duration": rounded_total}]

        plan: list[dict[str, Any]] = []
        remaining = rounded_total
        while remaining > 12:
            plan.append({"mode": "dynamic", "duration": 5})
            remaining -= 5

        if remaining < 7 and plan:
            plan.pop()
            remaining += 5

        plan.append({"mode": "sequential", "duration": max(4, remaining)})
        return plan

    def _concat_scene_videos(self, clip_paths: list[Path], output_path: Path) -> bool:
        if not clip_paths:
            return False
        if len(clip_paths) == 1:
            try:
                output_path.parent.mkdir(parents=True, exist_ok=True)
                output_path.write_bytes(clip_paths[0].read_bytes())
                return True
            except Exception as exc:
                logger.warning("[Clapperboard] single clip copy failed: %s", exc)
                return False

        output_path.parent.mkdir(parents=True, exist_ok=True)
        list_file = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", suffix="_clapper_concat.txt", delete=False, encoding="utf-8") as f:
                list_file = Path(f.name)
                for path in clip_paths:
                    escaped = str(path).replace("'", "'\\''")
                    f.write(f"file '{escaped}'\n")

            cmd = [
                "ffmpeg",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_file),
                "-r",
                "30",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(output_path),
            ]
            return self._run_ffmpeg(cmd)
        except Exception as exc:
            logger.warning("[Clapperboard] concat scene videos failed: %s", exc)
            return False
        finally:
            if list_file and list_file.exists():
                try:
                    list_file.unlink()
                except Exception:
                    pass

    def _write_status(self, task_id: str, *, state: str, phase: str, progress: int, message: str = "", summary: dict[str, Any] | None = None) -> None:
        payload = {
            "task_id": task_id,
            "enabled": True,
            "state": state,
            "phase": phase,
            "progress": max(0, min(100, int(progress))),
            "message": message,
            "updated_at": self._now(),
            "summary": summary or {},
        }
        write_json(self.fm.clapperboard_status_file(task_id), payload)

    def _split_script_to_scenes(self, script: str) -> list[dict[str, Any]]:
        chunks: list[str] = []
        for part in re.split(r"[\n\r]+", script or ""):
            part = part.strip()
            if not part:
                continue
            for sentence in re.split(r"(?<=[。！？.!?])", part):
                sentence = sentence.strip()
                if self._is_meaningful_text(sentence):
                    chunks.append(sentence)

        # fallback split if punctuation is sparse
        if len(chunks) <= 1 and script:
            raw = script.strip()
            step = 36
            chunks = [chunk for chunk in (raw[i:i + step] for i in range(0, len(raw), step)) if self._is_meaningful_text(chunk)]

        if not chunks and self._is_meaningful_text(script):
            chunks = [script.strip()]

        scenes: list[dict[str, Any]] = []
        for i, text in enumerate(chunks, start=1):
            scenes.append(
                {
                    "scene_id": f"scene_{i:03d}",
                    "index": i,
                    "text": text,
                    "editable": False,
                    "reserved_for_manual_edit": True,
                }
            )
        return scenes

    async def _split_script_to_scenes_with_llm(self, script: str) -> tuple[str, list[str], list[dict[str, Any]]]:
        if self.prompt_llm is None:
            scenes = self._split_script_to_scenes(script)
            return script[:120], [], scenes

        template = str(self._get_clapper_prompt("article_splitter", "template", default="")).strip()
        if not template:
            scenes = self._split_script_to_scenes(script)
            return script[:120], [], scenes

        user_prompt = template.replace("{article_text}", script)
        response_format = {
            "type": "json_schema",
            "json_schema": {
                "name": "article_split",
                "schema": {
                    "type": "object",
                    "properties": {
                        "summary": {"type": "string"},
                        "keywords": {"type": "string"},
                        "segments": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["summary", "keywords", "segments"],
                },
            },
        }

        try:
            logger.info("[Clapperboard] LLM scene split start")
            data = await self.prompt_llm.chat_json(
                "你是专业的科普口播分镜切分助手，输出严格JSON。",
                user_prompt,
                response_format=response_format,
            )
            summary = str(data.get("summary", "")).strip()[:240]
            keyword_text = str(data.get("keywords", "")).strip()
            keywords = [k.strip() for k in re.split(r"[,，]", keyword_text) if k.strip()][:6]
            raw_segments = [str(x).strip() for x in data.get("segments", []) if self._is_meaningful_text(str(x))]
            if not raw_segments:
                raise ValueError("llm returned empty segments")

            # 防止分镜过多：过长时按相邻两段合并。
            max_scenes = int(self.system_config.get("clapperboard", {}).get("max_scenes", 12) or 12)
            segments = raw_segments
            while len(segments) > max_scenes:
                merged: list[str] = []
                i = 0
                while i < len(segments):
                    if i + 1 < len(segments):
                        merged.append(f"{segments[i]} {segments[i + 1]}")
                        i += 2
                    else:
                        merged.append(segments[i])
                        i += 1
                segments = merged

            scenes: list[dict[str, Any]] = []
            for i, text in enumerate(segments, start=1):
                scenes.append(
                    {
                        "scene_id": f"scene_{i:03d}",
                        "index": i,
                        "text": text.strip(),
                        "editable": False,
                        "reserved_for_manual_edit": True,
                    }
                )
            logger.info("[Clapperboard] LLM scene split done: %d scenes", len(scenes))
            return (summary or script[:120]), keywords, scenes
        except Exception as exc:
            logger.warning("[Clapperboard] LLM scene split failed, fallback local split: %s", exc)
            scenes = self._split_script_to_scenes(script)
            return script[:120], [], scenes

    def _build_prompts(self, scenes: list[dict[str, Any]], style: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for scene in scenes:
            text = scene.get("text", "")
            out.append(
                {
                    "scene_id": scene.get("scene_id"),
                    "status": "completed",
                    "source_text": text,
                    "image_prompt": f"cinematic storyboard frame, {style}, clear subject, vertical 9:16, no text, scene: {text}",
                }
            )
        return out

    def _build_video_prompts(self, image_prompts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for item in image_prompts:
            scene_id = item.get("scene_id")
            image_prompt = str(item.get("image_prompt", "")).strip()
            if not image_prompt:
                continue
            out.append(
                {
                    "scene_id": scene_id,
                    "status": "completed",
                    "source_image_prompt": image_prompt,
                    "video_prompt": (
                        f"Animate this storyboard shot into a cinematic short clip. Keep composition and subject consistent. "
                        f"Smooth camera motion, natural lighting, vertical 9:16. Base scene: {image_prompt}"
                    ),
                }
            )
        return out

    async def _build_prompts_with_llm(
        self,
        scenes: list[dict[str, Any]],
        style: str,
        article_summary: str = "",
        article_keywords: list[str] | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        if not scenes or self.prompt_llm is None:
            image_prompts = self._build_prompts(scenes, style)
            return image_prompts, self._build_video_prompts(image_prompts)

        style_description = self._resolve_style_description(style)
        prompt_template = str(self._get_clapper_prompt("prompt_generator", "template", default="")).strip()
        prompt_system = str(self._get_clapper_prompt("prompt_generator", "system_message", default="You are a prompt engineer.")).strip()
        video_template = str(self._get_clapper_prompt("video_prompt_generator", "template", default="")).strip()
        video_system = str(self._get_clapper_prompt("video_prompt_generator", "system_message", default="You are a video prompt engineer.")).strip()

        keywords_text = ", ".join(article_keywords or [])

        sem = asyncio.Semaphore(4)

        async def gen_one(scene: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
            scene_id = str(scene.get("scene_id", ""))
            scene_text = str(scene.get("text", "")).strip()
            async with sem:
                image_prompt = ""
                video_prompt = ""
                try:
                    if prompt_template:
                        user_prompt = (
                            prompt_template
                            .replace("{article_summary}", article_summary)
                            .replace("{article_keywords}", keywords_text)
                            .replace("{segment_text}", scene_text)
                            .replace("{style_description}", style_description)
                        )
                        user_prompt += "\n\n只返回JSON对象，格式: {\"prompt\":\"...\"}"
                        image_resp = await self.prompt_llm.chat_json(
                            prompt_system,
                            user_prompt,
                            response_format={"type": "json_object"},
                        )
                        image_prompt = str(image_resp.get("prompt", "")).strip() if isinstance(image_resp, dict) else ""
                except Exception:
                    image_prompt = ""

                if not image_prompt:
                    image_prompt = f"cinematic storyboard frame, {style}, {style_description}, clear subject, vertical 9:16, no text, scene: {scene_text}"

                try:
                    if video_template:
                        user_prompt = video_template.replace("{segment_text}", scene_text)
                        user_prompt += "\n\nOnly return JSON object: {\"prompt\":\"...\"}"
                        video_resp = await self.prompt_llm.chat_json(
                            video_system,
                            user_prompt,
                            response_format={"type": "json_object"},
                        )
                        video_prompt = str(video_resp.get("prompt", "")).strip() if isinstance(video_resp, dict) else ""
                except Exception:
                    video_prompt = ""

                if not video_prompt:
                    video_prompt = (
                        "Animate this storyboard shot into a cinematic short clip. Keep composition and subject consistent. "
                        f"Smooth camera motion, natural lighting, vertical 9:16. Base scene: {image_prompt}"
                    )

                return (
                    {
                        "scene_id": scene_id,
                        "status": "completed",
                        "source_text": scene_text,
                        "image_prompt": image_prompt,
                        "prompt_source": "llm_template",
                        "style_description": style_description,
                    },
                    {
                        "scene_id": scene_id,
                        "status": "completed",
                        "source_image_prompt": image_prompt,
                        "video_prompt": video_prompt,
                        "prompt_source": "llm_template",
                    },
                )

        try:
            logger.info("[Clapperboard] Prompt LLM generation start: scenes=%d style=%s", len(scenes), style)
            pairs = await asyncio.gather(*(gen_one(scene) for scene in scenes))
            image_prompts = [p[0] for p in pairs]
            video_prompts = [p[1] for p in pairs]
            logger.info("[Clapperboard] Prompt LLM generation done: scenes=%d", len(image_prompts))
            return image_prompts, video_prompts
        except Exception as exc:
            logger.warning("[Clapperboard] Prompt LLM generation failed, fallback to local template: %s", exc)
            image_prompts = self._build_prompts(scenes, style)
            return image_prompts, self._build_video_prompts(image_prompts)

    def _run_ffmpeg(self, cmd: list[str]) -> bool:
        try:
            proc = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=120)
            if proc.returncode != 0:
                logger.warning("[Clapperboard] ffmpeg failed: %s", proc.stderr.strip()[:300])
                return False
            return True
        except Exception as exc:
            logger.warning("[Clapperboard] ffmpeg execution failed: %s", exc)
            return False

    def _build_placeholder_image(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x1d2b36:s=1080x1920",
            "-frames:v",
            "1",
            str(path),
        ]
        if not self._run_ffmpeg(cmd):
            # minimal fallback binary to keep pipeline moving
            path.write_bytes(b"")

    def _build_placeholder_video(self, image_path: Path, video_path: Path, duration_sec: float) -> None:
        video_path.parent.mkdir(parents=True, exist_ok=True)
        dur = max(0.2, duration_sec)
        if image_path.exists() and image_path.stat().st_size > 0:
            cmd = [
                "ffmpeg",
                "-y",
                "-loop",
                "1",
                "-i",
                str(image_path),
                "-t",
                f"{dur:.3f}",
                "-vf",
                "scale=1080:1920,format=yuv420p",
                "-r",
                "30",
                "-c:v",
                "libx264",
                str(video_path),
            ]
        else:
            cmd = [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"color=c=0x111111:s=1080x1920:d={dur:.3f}",
                "-r",
                "30",
                "-c:v",
                "libx264",
                str(video_path),
            ]
        self._run_ffmpeg(cmd)

    async def _download_to_file(self, url: str, target_path: Path) -> bool:
        if not url:
            return False
        try:
            timeout = httpx.Timeout(connect=10.0, read=120.0, write=30.0, pool=5.0)
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                target_path.parent.mkdir(parents=True, exist_ok=True)
                target_path.write_bytes(resp.content)
            return True
        except Exception as exc:
            logger.warning("[Clapperboard] download failed: %s", exc)
            return False

    async def _generate_scene_image(self, prompt: str, model: str, size: str, output_path: Path) -> dict[str, Any]:
        api_key, base_url = self._volcengine_credentials()
        if not api_key:
            return {"success": False, "error": "missing volcengine api_key"}
        if not model:
            return {"success": False, "error": "missing image model"}

        payload = {
            "model": model,
            "prompt": prompt,
            "size": size,
            "watermark": False,
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        try:
            logger.info("[Clapperboard] image generation request: model=%s size=%s", model, size)
            timeout = httpx.Timeout(connect=10.0, read=180.0, write=30.0, pool=5.0)
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(f"{base_url}/images/generations", headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
            image_url = ((data.get("data") or [{}])[0] or {}).get("url", "")
            if not image_url:
                return {"success": False, "error": f"image url missing: {data}"}
            ok = await self._download_to_file(image_url, output_path)
            if not ok:
                return {"success": False, "error": "download image failed"}
            logger.info("[Clapperboard] image generation done: model=%s path=%s", model, output_path)
            return {"success": True, "image_path": str(output_path), "remote_url": image_url}
        except Exception as exc:
            logger.warning("[Clapperboard] image generation failed: model=%s error=%s", model, exc)
            return {"success": False, "error": str(exc)}

    async def _generate_scene_video(self, prompt: str, model: str, duration_sec: float, image_path: Path, output_path: Path) -> dict[str, Any]:
        api_key, base_url = self._volcengine_credentials()
        if not api_key:
            return {"success": False, "error": "missing volcengine api_key"}
        if not model:
            return {"success": False, "error": "missing video model"}
        if not image_path.exists() or image_path.stat().st_size <= 0:
            return {"success": False, "error": "image input missing"}

        try:
            import base64

            image_data = image_path.read_bytes()
            image_data_url = f"data:image/png;base64,{base64.b64encode(image_data).decode('utf-8')}"
        except Exception as exc:
            return {"success": False, "error": f"image encode failed: {exc}"}

        duration = self._duration_to_video_seconds(duration_sec)
        full_prompt = (
            f"{prompt} --duration {duration} --resolution 720p --ratio 9:16 "
            "--watermark false --generate_audio false"
        )
        payload = {
            "model": model,
            "content": [
                {"type": "text", "text": full_prompt},
                {"type": "image_url", "image_url": {"url": image_data_url}, "role": "first_frame"},
            ],
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        payload_summary = {
            "model": model,
            "duration": duration,
            "prompt_len": len(full_prompt),
            "image_path": str(image_path),
        }

        try:
            logger.info("[Clapperboard] video generation request: model=%s duration=%ss", model, duration)
            timeout = httpx.Timeout(connect=10.0, read=300.0, write=30.0, pool=5.0)
            async with httpx.AsyncClient(timeout=timeout) as client:
                create_resp = await client.post(f"{base_url}/contents/generations/tasks", headers=headers, json=payload)
                if create_resp.status_code >= 400:
                    logger.warning(
                        "[Clapperboard] video generation bad response: status=%s body=%s payload=%s",
                        create_resp.status_code,
                        create_resp.text[:800],
                        payload_summary,
                    )
                create_resp.raise_for_status()
                create_data = create_resp.json()
                task_id = create_data.get("id") or (create_data.get("data") or {}).get("id")
                if not task_id:
                    return {"success": False, "error": f"video task id missing: {create_data}"}
                logger.info("[Clapperboard] video generation task created: task_id=%s model=%s", task_id, model)

                elapsed = 0
                while elapsed < 300:
                    await asyncio.sleep(3)
                    elapsed += 3
                    query_resp = await client.get(f"{base_url}/contents/generations/tasks/{task_id}", headers=headers)
                    query_resp.raise_for_status()
                    query_data = query_resp.json()
                    task_data = query_data.get("data", query_data)
                    status = task_data.get("status") or query_data.get("status")
                    if status == "succeeded":
                        status = "completed"
                    if status == "failed":
                        return {"success": False, "error": f"video task failed: {task_data.get('error') or query_data.get('error') or 'unknown'}"}
                    if status != "completed":
                        continue

                    content = task_data.get("content") or query_data.get("content") or {}
                    video_url = content.get("video_url") if isinstance(content, dict) else ""
                    if not video_url:
                        results = task_data.get("results", []) or query_data.get("results", [])
                        if results:
                            video_url = (results[0] or {}).get("url", "")
                    if not video_url:
                        video_url = task_data.get("output_resource_url") or query_data.get("output_resource_url") or ""
                    if not video_url:
                        output = task_data.get("output") or query_data.get("output") or ""
                        if isinstance(output, str):
                            video_url = output
                        elif isinstance(output, dict):
                            video_url = output.get("url") or output.get("resource_url") or ""

                    if not video_url:
                        return {"success": False, "error": f"video url missing: {query_data}"}

                    ok = await self._download_to_file(video_url, output_path)
                    if not ok:
                        return {"success": False, "error": "download video failed"}
                    logger.info("[Clapperboard] video generation done: task_id=%s model=%s path=%s", task_id, model, output_path)
                    return {"success": True, "video_path": str(output_path), "remote_url": video_url, "task_id": task_id}

            logger.warning("[Clapperboard] video generation timeout: model=%s", model)
            return {"success": False, "error": "video generation timeout"}
        except Exception as exc:
            logger.warning("[Clapperboard] video generation failed: model=%s error=%s", model, exc)
            return {"success": False, "error": str(exc)}

    def _escape_drawtext(self, text: str) -> str:
        return (
            (text or "")
            .replace("\\", "\\\\")
            .replace(":", "\\:")
            .replace("'", "\\'")
            .replace("%", "\\%")
            .replace(",", "\\,")
        )

    def _build_cover(self, task_id: str, script: str, scenes: list[dict[str, Any]], enable_cover: bool) -> dict[str, Any]:
        cover_dir = self.fm.clapperboard_cover_dir(task_id)
        cover_dir.mkdir(parents=True, exist_ok=True)
        bg_path = cover_dir / "cover_bg.png"
        final_path = cover_dir / "cover_final.png"

        if not enable_cover:
            payload = {
                "task_id": task_id,
                "status": "disabled",
                "main_title": "",
                "sub_title": "",
                "cover_background_path": "",
                "cover_final_path": "",
            }
            write_json(self.fm.clapperboard_cover_file(task_id), payload)
            return payload

        main_title = (scenes[0].get("text", "") if scenes else script[:18]).strip()[:18] or "AI剪辑场记板"
        sub_title = (script.strip()[:24] or "文案生成参考分镜").strip()

        self._build_placeholder_image(bg_path)

        # Local text overlay with ffmpeg drawtext (fallback to background if drawtext fails)
        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(bg_path),
            "-vf",
            (
                "drawtext=fontfile=/System/Library/Fonts/PingFang.ttc:"
                f"text='{self._escape_drawtext(main_title)}':"
                "fontcolor=white:fontsize=72:x=(w-text_w)/2:y=h*0.14,"
                "drawtext=fontfile=/System/Library/Fonts/PingFang.ttc:"
                f"text='{self._escape_drawtext(sub_title)}':"
                "fontcolor=white:fontsize=42:x=(w-text_w)/2:y=h*0.24"
            ),
            "-frames:v",
            "1",
            str(final_path),
        ]
        ok = self._run_ffmpeg(cmd)
        if not ok:
            try:
                final_path.write_bytes(bg_path.read_bytes())
            except Exception:
                pass

        payload = {
            "task_id": task_id,
            "status": "completed",
            "main_title": main_title,
            "sub_title": sub_title,
            "cover_background_path": str(bg_path),
            "cover_final_path": str(final_path),
            "layout": {
                "canvas_ratio": "9:16",
                "size": "2K",
                "title_align": "top-center",
                "subtitle_align": "top-center",
            },
        }
        write_json(self.fm.clapperboard_cover_file(task_id), payload)
        return payload

    async def prepare_initial(self, task_id: str, script: str, config: dict[str, Any]) -> None:
        enabled = bool(config.get("enabled", False))
        if not enabled:
            return

        self._write_status(task_id, state="running", phase="splitting", progress=5, message="分镜切分中")

        summary, keywords, scenes = await self._split_script_to_scenes_with_llm(script)
        scenes_payload = {
            "task_id": task_id,
            "summary": summary,
            "keywords": keywords,
            "scenes": scenes,
        }
        write_json(self.fm.clapperboard_scenes_file(task_id), scenes_payload)

        self._write_status(task_id, state="running", phase="prompting", progress=15, message="分镜Prompt生成中", summary={"scene_total": len(scenes)})
        prompt_style = str(config.get("prompt_style", "扁平矢量"))
        image_prompts, video_prompts = await self._build_prompts_with_llm(scenes, prompt_style, summary, keywords)
        write_json(
            self.fm.clapperboard_prompts_file(task_id),
            {
                "task_id": task_id,
                "items": image_prompts,
                "style": prompt_style,
                "pipeline": "scene_text_to_image_prompt",
            },
        )
        write_json(
            self.fm.clapperboard_video_prompts_file(task_id),
            {
                "task_id": task_id,
                "items": video_prompts,
                "pipeline": "image_prompt_to_video_prompt",
            },
        )

        self._write_status(task_id, state="running", phase="image_generating", progress=30, message="分镜图片生成中")
        prompt_by_scene = {str(x.get("scene_id")): x for x in image_prompts}
        image_model = self._resolve_image_model(config)
        image_size = self._image_size(config)
        image_items: list[dict[str, Any]] = []
        for scene in scenes:
            scene_id = scene.get("scene_id")
            image_path = self.fm.clapperboard_images_dir(task_id) / f"{scene_id}.png"
            prompt = str((prompt_by_scene.get(str(scene_id)) or {}).get("image_prompt", "")).strip()
            result = await self._generate_scene_image(prompt, image_model, image_size, image_path)
            status = "completed"
            generation_mode = "volcengine_text_to_image"
            error = ""
            if not result.get("success"):
                self._build_placeholder_image(image_path)
                status = "fallback"
                generation_mode = "placeholder_fallback"
                error = str(result.get("error", ""))
            image_items.append(
                {
                    "scene_id": scene_id,
                    "image_path": str(image_path),
                    "status": status,
                    "image_prompt": prompt,
                    "model": image_model,
                    "size": image_size,
                    "generation_mode": generation_mode,
                    "error": error,
                    "generated_at": self._now(),
                }
            )

        write_json(self.fm.clapperboard_images_file(task_id), {"task_id": task_id, "items": image_items})
        # Initialize videos artifact early so manifest writing never depends on missing files.
        write_json(self.fm.clapperboard_videos_file(task_id), {"task_id": task_id, "items": []})

        cover_payload = self._build_cover(task_id, script, scenes, bool(config.get("enable_cover", True)))

        self._write_manifest(task_id)
        self._write_status(
            task_id,
            state="running",
            phase="waiting_alignment",
            progress=45,
            message="等待步骤5字幕时间轴对齐",
            summary={
                "scene_total": len(scenes),
                "scene_images_done": len(image_items),
                "cover_done": cover_payload.get("status") == "completed",
            },
        )

    def _build_subtitle_char_timeline(self, alignment_segments: list[dict[str, Any]]) -> tuple[str, list[tuple[float, float]]]:
        chars: list[str] = []
        times: list[tuple[float, float]] = []
        for seg in alignment_segments:
            text = str(seg.get("corrected_text", "") or seg.get("original_text", "") or "")
            if not text:
                continue
            start = self._safe_float(seg.get("start_time", 0.0))
            end = self._safe_float(seg.get("end_time", start))
            if end < start:
                end = start
            dur = max(1e-6, end - start)
            per = dur / max(1, len(text))
            for i, ch in enumerate(text):
                norm = self._normalize(ch)
                if not norm:
                    continue
                chars.append(norm)
                times.append((start + i * per, start + (i + 1) * per))
        return "".join(chars), times

    def _best_fuzzy_window(self, source: str, target: str, min_index: int) -> tuple[int, int, float]:
        if not source or not target or min_index >= len(source):
            return -1, -1, 0.0
        t_len = len(target)
        min_len = max(1, t_len - max(2, t_len // 3))
        max_len = min(len(source) - min_index, t_len + max(3, t_len // 2))
        best_start = -1
        best_end = -1
        best_score = 0.0
        search_limit = min(len(source), min_index + 1500)
        for start in range(min_index, search_limit):
            local_max_len = min(max_len, len(source) - start)
            for w_len in range(min_len, local_max_len + 1):
                end = start + w_len
                cand = source[start:end]
                score = difflib.SequenceMatcher(None, target, cand).ratio()
                if score > best_score:
                    best_score = score
                    best_start = start
                    best_end = end
        return best_start, best_end, best_score

    async def align_scene_durations(self, task_id: str, alignment_segments: list[dict[str, Any]]) -> dict[str, Any]:
        scenes_data = read_json(self.fm.clapperboard_scenes_file(task_id))
        scenes = scenes_data.get("scenes", [])
        if not scenes:
            payload = {"task_id": task_id, "items": []}
            write_json(self.fm.clapperboard_alignment_file(task_id), payload)
            return payload

        self._write_status(task_id, state="running", phase="aligning_duration", progress=55, message="分镜时长对齐中")

        ordered_segments = sorted(
            [seg for seg in alignment_segments if isinstance(seg, dict)],
            key=lambda x: (
                int(x.get("video_index", 0) or 0),
                self._safe_float(x.get("start_time", 0.0)),
                self._safe_float(x.get("end_time", 0.0)),
            ),
        )

        out: list[dict[str, Any]] = []
        if not ordered_segments:
            # fallback: evenly split by scene count
            total_end = max((self._safe_float(s.get("end_time", 0.0)) for s in alignment_segments), default=0.0)
            per = total_end / max(1, len(scenes))
            for i, scene in enumerate(scenes):
                start = i * per
                end = (i + 1) * per
                out.append(
                    {
                        "scene_id": scene.get("scene_id"),
                        "index": scene.get("index", i + 1),
                        "text": scene.get("text", ""),
                        "start_time": round(start, 3),
                        "end_time": round(end, 3),
                        "duration_ms": round(max(200.0, end - start), 3),
                        "match_score": 0.0,
                        "alignment_source": "fallback_even_split",
                        "aligned_asr_subtitles": [],
                        "aligned_asr_text": "",
                    }
                )
        else:
            cursor = 0
            total = len(ordered_segments)
            for i, scene in enumerate(scenes):
                scene_text = str(scene.get("text", ""))
                scene_norm = self._normalize(scene_text)
                remaining_scenes = len(scenes) - i

                if cursor >= total:
                    last_end = self._safe_float(out[-1].get("end_time", 0.0), 0.0) if out else 0.0
                    start_time = last_end
                    end_time = last_end + 200.0
                    score = 0.0
                    assigned = []
                    source = "segment_exhausted"
                else:
                    if i == len(scenes) - 1:
                        end_idx = total - 1
                        score = 1.0
                    else:
                        max_end = max(cursor, total - remaining_scenes)
                        best_end = cursor
                        best_score = -1.0
                        agg = ""
                        target = scene_norm[:420]
                        for end_idx in range(cursor, min(total - 1, cursor + 14, max_end) + 1):
                            seg_norm = self._normalize(
                                str(
                                    ordered_segments[end_idx].get("corrected_text", "")
                                    or ordered_segments[end_idx].get("original_text", "")
                                    or ordered_segments[end_idx].get("text", "")
                                )
                            )
                            if seg_norm:
                                agg += seg_norm
                            comp = agg[:420]
                            if not target or not comp:
                                combined = 0.0
                            else:
                                ratio = difflib.SequenceMatcher(None, target, comp).ratio()
                                coverage = min(1.0, len(comp) / max(1, len(target)))
                                combined = ratio * 0.78 + coverage * 0.22
                            if combined > best_score:
                                best_score = combined
                                best_end = end_idx
                        end_idx = best_end
                        score = max(0.0, best_score)

                    assigned = ordered_segments[cursor:end_idx + 1]
                    first = assigned[0]
                    last = assigned[-1]
                    start_time = self._safe_float(first.get("start_time", 0.0), 0.0)
                    end_time = self._safe_float(last.get("end_time", start_time), start_time)
                    if end_time < start_time:
                        end_time = start_time
                    cursor = end_idx + 1
                    source = "segment_window"

                asr_subtitles = [
                    {
                        "id": seg.get("id", ""),
                        "video_index": seg.get("video_index", 0),
                        "start_time": round(self._safe_float(seg.get("start_time", 0.0), 0.0), 3),
                        "end_time": round(self._safe_float(seg.get("end_time", 0.0), 0.0), 3),
                        "text": str(seg.get("corrected_text", "") or seg.get("original_text", "") or seg.get("text", "")),
                    }
                    for seg in assigned
                ]
                aligned_text = " ".join([str(x.get("text", "")).strip() for x in asr_subtitles if str(x.get("text", "")).strip()])
                duration_ms = max(200.0, end_time - start_time)
                out.append(
                    {
                        "scene_id": scene.get("scene_id"),
                        "index": scene.get("index", i + 1),
                        "text": scene_text,
                        "start_time": round(start_time, 3),
                        "end_time": round(end_time, 3),
                        "duration_ms": round(duration_ms, 3),
                        "match_score": round(score, 4),
                        "alignment_source": source,
                        "aligned_asr_subtitles": asr_subtitles,
                        "aligned_asr_text": aligned_text,
                    }
                )

        for idx, item in enumerate(out, start=1):
            item["index"] = idx

        payload = {
            "task_id": task_id,
            "strategy": "hybrid_local_first",
            "source": "subtitle_alignment",
            "items": out,
        }
        write_json(self.fm.clapperboard_alignment_file(task_id), payload)
        self._write_manifest(task_id)
        cb_cfg = read_json(self.fm.clapperboard_config_file(task_id)) if self.fm.clapperboard_config_file(task_id).exists() else {}
        if bool(cb_cfg.get("image_only", True)):
            self._write_status(task_id, state="completed", phase="image_ready", progress=100, message="分镜图片与时间轴已就绪", summary={"scene_total": len(out), "scene_images_done": len(out)})
        else:
            self._write_status(task_id, state="running", phase="video_generating", progress=68, message="分镜视频生成中", summary={"scene_total": len(out)})
        return payload

    async def generate_scene_videos(self, task_id: str) -> dict[str, Any]:
        align = read_json(self.fm.clapperboard_alignment_file(task_id))
        image_data = read_json(self.fm.clapperboard_images_file(task_id))
        video_prompt_data = read_json(self.fm.clapperboard_video_prompts_file(task_id)) if self.fm.clapperboard_video_prompts_file(task_id).exists() else {"items": []}
        image_by_scene = {str(i.get("scene_id")): i for i in image_data.get("items", [])}
        video_prompt_by_scene = {str(i.get("scene_id")): i for i in video_prompt_data.get("items", [])}
        cb_cfg = read_json(self.fm.clapperboard_config_file(task_id)) if self.fm.clapperboard_config_file(task_id).exists() else {}
        video_model = self._resolve_video_model(cb_cfg)

        ordered_scenes = sorted(
            align.get("items", []),
            key=lambda x: (self._safe_float(x.get("start_time", 0.0)), int(x.get("index", 0) or 0)),
        )

        concurrency_cfg = int(cb_cfg.get("video_concurrency", 2) or 2)
        max_concurrency = max(1, min(5, concurrency_cfg))
        sem = asyncio.Semaphore(max_concurrency)

        async def process_scene(scene: dict[str, Any]) -> dict[str, Any]:
            scene_id = str(scene.get("scene_id"))
            raw_duration_sec = max(0.2, self._safe_float(scene.get("duration_ms", 0.0)) / 1000.0)
            rounded_duration_sec = float(max(4, int(math.ceil(raw_duration_sec))))
            clip_plan = self._build_video_clip_plan(raw_duration_sec)
            image_path = Path(image_by_scene.get(scene_id, {}).get("image_path", ""))
            video_path = self.fm.clapperboard_videos_dir(task_id) / f"{scene_id}.mp4"
            video_prompt = str((video_prompt_by_scene.get(scene_id) or {}).get("video_prompt", "")).strip()
            clip_paths: list[Path] = []
            failed = False
            fail_reason = ""

            for idx, clip in enumerate(clip_plan, start=1):
                clip_mode = str(clip.get("mode", "sequential"))
                clip_duration = float(clip.get("duration", 5))
                clip_path = self.fm.clapperboard_videos_dir(task_id) / f"{scene_id}_part{idx:02d}.mp4"
                clip_prompt = video_prompt
                if clip_mode == "dynamic":
                    clip_prompt = (
                        f"{video_prompt}\n"
                        "Dynamic loop mode: keep composition unchanged, animate subtle motions only, "
                        "no scene transition, no camera movement."
                    )
                async with sem:
                    result = await self._generate_scene_video(clip_prompt, video_model, clip_duration, image_path, clip_path)
                if not result.get("success"):
                    failed = True
                    fail_reason = str(result.get("error", ""))
                    self._build_placeholder_video(image_path, clip_path, clip_duration)
                clip_paths.append(clip_path)

            concat_ok = self._concat_scene_videos(clip_paths, video_path)
            if not concat_ok:
                failed = True
                fail_reason = fail_reason or "concat scene clips failed"
                self._build_placeholder_video(image_path, video_path, rounded_duration_sec)

            status = "fallback" if failed else "completed"
            generation_mode = "mixed_clip_plan" if len(clip_plan) > 1 else "volcengine_image_to_video"
            if failed and status == "fallback":
                generation_mode = "placeholder_image_to_video"
            error = fail_reason

            logger.info(
                "[Clapperboard] scene video plan: scene=%s raw=%.3fs rounded=%ss plan=%s status=%s",
                scene_id,
                raw_duration_sec,
                int(rounded_duration_sec),
                clip_plan,
                status,
            )
            return {
                "scene_id": scene_id,
                "video_path": str(video_path),
                "target_duration_ms": round(rounded_duration_sec * 1000.0, 3),
                "actual_duration_ms": round(rounded_duration_sec * 1000.0, 3),
                "status": status,
                "video_prompt": video_prompt,
                "model": video_model,
                "generation_mode": generation_mode,
                "error": error,
                "clip_plan": clip_plan,
            }

        items = await asyncio.gather(*(process_scene(scene) for scene in ordered_scenes))

        payload = {"task_id": task_id, "items": items}
        write_json(self.fm.clapperboard_videos_file(task_id), payload)
        self._write_manifest(task_id)
        self._write_status(
            task_id,
            state="completed",
            phase="completed",
            progress=100,
            message="Clapperboard 素材已就绪",
            summary={
                "scene_total": len(items),
                "scene_videos_done": len(items),
            },
        )
        return payload

    def _write_manifest(self, task_id: str) -> None:
        scenes_path = self.fm.clapperboard_scenes_file(task_id)
        imgs_path = self.fm.clapperboard_images_file(task_id)
        vids_path = self.fm.clapperboard_videos_file(task_id)
        cover_path = self.fm.clapperboard_cover_file(task_id)

        scenes = read_json(scenes_path) if scenes_path.exists() else {"scenes": [], "summary": "", "keywords": []}
        imgs = read_json(imgs_path) if imgs_path.exists() else {"items": []}
        vids = read_json(vids_path) if vids_path.exists() else {"items": []}
        cover = read_json(cover_path) if cover_path.exists() else {}

        image_by_scene = {str(x.get("scene_id")): x.get("image_path", "") for x in imgs.get("items", [])}
        video_by_scene = {str(x.get("scene_id")): x.get("video_path", "") for x in vids.get("items", [])}

        scenes_payload = scenes.get("scenes", [])
        manifest = {
            "task_id": task_id,
            "enabled": True,
            "scene_count": len(scenes_payload),
            "cover_enabled": bool(cover.get("status") == "completed"),
            "summary": scenes.get("summary", ""),
            "keywords": scenes.get("keywords", []),
            "scene_order": [s.get("scene_id") for s in scenes_payload],
            "assets": {
                "cover": cover.get("cover_final_path", ""),
                "scenes": [
                    {
                        "scene_id": s.get("scene_id"),
                        "image": image_by_scene.get(str(s.get("scene_id")), ""),
                        "video": video_by_scene.get(str(s.get("scene_id")), ""),
                    }
                    for s in scenes_payload
                ],
            },
        }
        write_json(self.fm.clapperboard_manifest_file(task_id), manifest)

    def get_bundle(self, task_id: str) -> dict[str, Any]:
        return {
            "config": read_json(self.fm.clapperboard_config_file(task_id)) if self.fm.clapperboard_config_file(task_id).exists() else {},
            "status": read_json(self.fm.clapperboard_status_file(task_id)) if self.fm.clapperboard_status_file(task_id).exists() else {},
            "scenes": read_json(self.fm.clapperboard_scenes_file(task_id)) if self.fm.clapperboard_scenes_file(task_id).exists() else {},
            "scene_prompts": read_json(self.fm.clapperboard_prompts_file(task_id)) if self.fm.clapperboard_prompts_file(task_id).exists() else {},
            "scene_video_prompts": read_json(self.fm.clapperboard_video_prompts_file(task_id)) if self.fm.clapperboard_video_prompts_file(task_id).exists() else {},
            "scene_alignment": read_json(self.fm.clapperboard_alignment_file(task_id)) if self.fm.clapperboard_alignment_file(task_id).exists() else {},
            "scene_images": read_json(self.fm.clapperboard_images_file(task_id)) if self.fm.clapperboard_images_file(task_id).exists() else {},
            "scene_videos": read_json(self.fm.clapperboard_videos_file(task_id)) if self.fm.clapperboard_videos_file(task_id).exists() else {},
            "cover": read_json(self.fm.clapperboard_cover_file(task_id)) if self.fm.clapperboard_cover_file(task_id).exists() else {},
            "manifest": read_json(self.fm.clapperboard_manifest_file(task_id)) if self.fm.clapperboard_manifest_file(task_id).exists() else {},
        }

    async def regenerate_scene_image(self, task_id: str, scene_id: str) -> dict[str, Any]:
        images = read_json(self.fm.clapperboard_images_file(task_id)) if self.fm.clapperboard_images_file(task_id).exists() else {"items": []}
        cb_cfg = read_json(self.fm.clapperboard_config_file(task_id)) if self.fm.clapperboard_config_file(task_id).exists() else {}
        image_model = self._resolve_image_model(cb_cfg)
        image_size = self._image_size(cb_cfg)
        prompts_data = read_json(self.fm.clapperboard_prompts_file(task_id)) if self.fm.clapperboard_prompts_file(task_id).exists() else {"items": []}
        prompt_by_scene = {str(x.get("scene_id")): x for x in prompts_data.get("items", [])}
        items = images.get("items", [])
        target = next((x for x in items if str(x.get("scene_id")) == scene_id), None)
        if target is None:
            raise FileNotFoundError(f"scene image not found: {scene_id}")
        path = Path(target.get("image_path", ""))
        prompt = str((prompt_by_scene.get(scene_id) or {}).get("image_prompt", target.get("image_prompt", ""))).strip()
        result = await self._generate_scene_image(prompt, image_model, image_size, path)
        if not result.get("success"):
            self._build_placeholder_image(path)
            target["status"] = "fallback"
            target["generation_mode"] = "placeholder_fallback"
            target["error"] = str(result.get("error", ""))
        else:
            target["status"] = "completed"
            target["generation_mode"] = "volcengine_text_to_image"
            target["error"] = ""
        target["image_prompt"] = prompt
        target["model"] = image_model
        target["size"] = image_size
        target["generated_at"] = self._now()
        write_json(self.fm.clapperboard_images_file(task_id), images)
        self._write_manifest(task_id)
        return target

    async def regenerate_scene_video(self, task_id: str, scene_id: str) -> dict[str, Any]:
        align = read_json(self.fm.clapperboard_alignment_file(task_id)) if self.fm.clapperboard_alignment_file(task_id).exists() else {"items": []}
        scene = next((x for x in align.get("items", []) if str(x.get("scene_id")) == scene_id), None)
        if scene is None:
            raise FileNotFoundError(f"scene alignment not found: {scene_id}")

        images = read_json(self.fm.clapperboard_images_file(task_id)) if self.fm.clapperboard_images_file(task_id).exists() else {"items": []}
        image = next((x for x in images.get("items", []) if str(x.get("scene_id")) == scene_id), None)
        image_path = Path((image or {}).get("image_path", ""))
        video_prompts = read_json(self.fm.clapperboard_video_prompts_file(task_id)) if self.fm.clapperboard_video_prompts_file(task_id).exists() else {"items": []}
        video_prompt_by_scene = {str(x.get("scene_id")): x for x in video_prompts.get("items", [])}
        cb_cfg = read_json(self.fm.clapperboard_config_file(task_id)) if self.fm.clapperboard_config_file(task_id).exists() else {}
        video_model = self._resolve_video_model(cb_cfg)

        videos = read_json(self.fm.clapperboard_videos_file(task_id)) if self.fm.clapperboard_videos_file(task_id).exists() else {"items": []}
        video_items = videos.get("items", [])
        target = next((x for x in video_items if str(x.get("scene_id")) == scene_id), None)
        if target is None:
            target = {"scene_id": scene_id}
            video_items.append(target)

        video_path = self.fm.clapperboard_videos_dir(task_id) / f"{scene_id}.mp4"
        raw_duration_sec = max(0.2, self._safe_float(scene.get("duration_ms", 0.0)) / 1000.0)
        rounded_duration_sec = float(max(4, int(math.ceil(raw_duration_sec))))
        clip_plan = self._build_video_clip_plan(raw_duration_sec)
        video_prompt = str((video_prompt_by_scene.get(scene_id) or {}).get("video_prompt", target.get("video_prompt", ""))).strip()

        clip_paths: list[Path] = []
        failed = False
        fail_reason = ""
        for idx, clip in enumerate(clip_plan, start=1):
            clip_mode = str(clip.get("mode", "sequential"))
            clip_duration = float(clip.get("duration", 5))
            clip_path = self.fm.clapperboard_videos_dir(task_id) / f"{scene_id}_part{idx:02d}.mp4"
            clip_prompt = video_prompt
            if clip_mode == "dynamic":
                clip_prompt = (
                    f"{video_prompt}\n"
                    "Dynamic loop mode: keep composition unchanged, animate subtle motions only, "
                    "no scene transition, no camera movement."
                )
            result = await self._generate_scene_video(clip_prompt, video_model, clip_duration, image_path, clip_path)
            if not result.get("success"):
                failed = True
                fail_reason = str(result.get("error", ""))
                self._build_placeholder_video(image_path, clip_path, clip_duration)
            clip_paths.append(clip_path)

        concat_ok = self._concat_scene_videos(clip_paths, video_path)
        if not concat_ok:
            failed = True
            fail_reason = fail_reason or "concat scene clips failed"
            self._build_placeholder_video(image_path, video_path, rounded_duration_sec)

        if failed:
            status = "fallback"
            generation_mode = "placeholder_image_to_video"
            error = fail_reason
        else:
            status = "completed"
            generation_mode = "mixed_clip_plan" if len(clip_plan) > 1 else "volcengine_image_to_video"
            error = ""

        target.update(
            {
                "video_path": str(video_path),
                "target_duration_ms": round(rounded_duration_sec * 1000.0, 3),
                "actual_duration_ms": round(rounded_duration_sec * 1000.0, 3),
                "status": status,
                "video_prompt": video_prompt,
                "model": video_model,
                "generation_mode": generation_mode,
                "error": error,
                "clip_plan": clip_plan,
            }
        )
        write_json(self.fm.clapperboard_videos_file(task_id), videos)
        self._write_manifest(task_id)
        return target

    async def regenerate_cover(self, task_id: str) -> dict[str, Any]:
        scenes = read_json(self.fm.clapperboard_scenes_file(task_id)) if self.fm.clapperboard_scenes_file(task_id).exists() else {"scenes": []}
        config = read_json(self.fm.clapperboard_config_file(task_id)) if self.fm.clapperboard_config_file(task_id).exists() else {"enable_cover": True}
        task_cfg = read_json(self.fm.config_file(task_id)) if self.fm.config_file(task_id).exists() else {}
        payload = self._build_cover(task_id, task_cfg.get("script", ""), scenes.get("scenes", []), bool(config.get("enable_cover", True)))
        self._write_manifest(task_id)
        return payload

    def get_pip_tracks(self, task_id: str, fps: int) -> list[dict[str, Any]]:
        align = read_json(self.fm.clapperboard_alignment_file(task_id)) if self.fm.clapperboard_alignment_file(task_id).exists() else {"items": []}
        images = read_json(self.fm.clapperboard_images_file(task_id)) if self.fm.clapperboard_images_file(task_id).exists() else {"items": []}
        image_by_scene = {str(v.get("scene_id")): v for v in images.get("items", [])}

        out: list[dict[str, Any]] = []
        for item in align.get("items", []):
            scene_id = str(item.get("scene_id", ""))
            src = (image_by_scene.get(scene_id) or {}).get("image_path", "")
            if not src:
                continue
            start_ms = self._safe_float(item.get("start_time", 0.0))
            end_ms = self._safe_float(item.get("end_time", start_ms))
            if end_ms < start_ms:
                end_ms = start_ms
            duration_ms = max(200.0, end_ms - start_ms)
            start_frame = int(round(start_ms * fps / 1000.0))
            duration_frames = max(1, int(round(duration_ms * fps / 1000.0)))
            out.append(
                {
                    "id": f"pip_{scene_id}",
                    "type": "image_pip",
                    "src": src,
                    "start_frame": start_frame,
                    "duration_frames": duration_frames,
                    "scene_id": scene_id,
                }
            )
        return out
