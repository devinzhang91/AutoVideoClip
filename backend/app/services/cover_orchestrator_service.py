from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

import httpx

from app.config import load_prompt_template
from app.core.model_config import ModelConfig
from app.services.llm import LLMService
from app.services.text2image.grs_provider import GRSImageProvider
from app.services.text2image.schemas import ImageOptions
from app.services.text2image.service import Text2ImageService
from app.utils.file_manager import TaskFileManager
from app.utils.json_loader import write_json
from app.utils.text_utils import utc_now_iso


logger = logging.getLogger(__name__)
_ALLOWED_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}


class CoverOrchestratorService:
    def __init__(self, fm: TaskFileManager, model_config: ModelConfig | None = None) -> None:
        self.fm = fm
        self.model_config = model_config if model_config is not None else ModelConfig()
        self.llm_config = self.model_config.get_llm_config()
        self.llm_service = LLMService(self.model_config)
        self.image_service = Text2ImageService(self.model_config)
        self.prompt_cfg = load_prompt_template("cover_prompt.json")
        self._llm_calls: list[dict[str, Any]] = []

    def _volcengine_credentials(self) -> tuple[str, str]:
        """Get Volcengine API credentials, preferring image config then falling back to llm config."""
        img_cfg = self.model_config.get_image_config()
        api_key = str(img_cfg.get("api_key", "")).strip()
        base_url = str(img_cfg.get("base_url", "https://ark.cn-beijing.volces.com/api/v3")).rstrip("/")

        if not api_key:
            api_key = str(self.llm_config.get("api_key", "")).strip()
            base_url = str(self.llm_config.get("base_url", "https://ark.cn-beijing.volces.com/api/v3")).rstrip("/")

        return api_key, base_url

    def _get_image_model(self, cover_cfg: dict[str, Any] | None = None) -> str:
        """Get image model from config with fallback to models.json."""
        # Check task-level config first
        if cover_cfg:
            model = str(cover_cfg.get("image_model") or "").strip()
            if model:
                return model
        # Fall back to model_config (from .env IMAGE_SIZE)
        img_cfg = self.model_config.get_image_config()
        model = str(img_cfg.get("model") or "").strip()
        if model:
            return model
        # Default fallback
        return "doubao-seedream-4-5-251128"

    def _get_image_size(self, cover_cfg: dict[str, Any] | None = None) -> str:
        """Get image size from config with fallback to environment."""
        aspect_ratio = self._normalize_aspect_ratio((cover_cfg or {}).get("aspect_ratio", ""))

        def _map_2k_by_ratio(ratio: str) -> str:
            if ratio and self._is_landscape_ratio(ratio):
                return "2730x1536"
            return "1536x2730"

        # Check task-level config first
        if cover_cfg:
            size = str(cover_cfg.get("image_size") or "").strip()
            if size:
                if size.lower() == "2k":
                    return _map_2k_by_ratio(aspect_ratio)
                return size
        # Fall back to model_config (from .env IMAGE_SIZE)
        img_cfg = self.model_config.get_image_config()
        size = img_cfg.get("image_size", "2K")
        if size and size.upper() == "2K":
            return _map_2k_by_ratio(aspect_ratio)
        if size:
            return str(size)
        # Default fallback
        return _map_2k_by_ratio(aspect_ratio)

    @staticmethod
    def _is_landscape_ratio(aspect_ratio: str) -> bool:
        try:
            left, right = str(aspect_ratio).split(":", 1)
            w = int(left)
            h = int(right)
            return w > h
        except Exception:
            return False

    @classmethod
    def _normalize_aspect_ratio(cls, aspect_ratio: str) -> str:
        raw = str(aspect_ratio or "").strip().replace(" ", "")
        if not raw:
            return ""
        m = re.match(r"^(\d+):(\d+)$", raw)
        if not m:
            return ""
        w = int(m.group(1))
        h = int(m.group(2))
        if w <= 0 or h <= 0:
            return ""
        return f"{w}:{h}"

    async def _resolve_cover_aspect_ratio(self, task_id: str, cover_cfg: dict[str, Any]) -> str:
        configured = self._normalize_aspect_ratio(str(cover_cfg.get("aspect_ratio") or ""))
        if configured:
            return configured
        return "9:16" if await self._is_vertical_video(task_id) else "16:9"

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
            logger.warning("[Cover] download failed: %s", exc)
            return False

    @staticmethod
    def _parse_size(size: str) -> tuple[int, int]:
        """Parse size string like '1024x1024' into (width, height)."""
        try:
            parts = size.lower().split("x")
            if len(parts) == 2:
                return int(parts[0]), int(parts[1])
        except (ValueError, AttributeError):
            pass
        # Default fallback
        return 1024, 1024

    async def _generate_t2i(self, prompt: str, model: str, size: str, output_path: Path) -> dict[str, Any]:
        """Generate image using unified Text2ImageService."""
        try:
            width, height = self._parse_size(size)
            options = ImageOptions(
                width=width,
                height=height,
                timeout=300,
                retries=3,
            )
            result = await self.image_service.generate(
                prompt=prompt,
                output_path=output_path,
                options=options,
            )
            return {
                "success": True,
                "image_path": str(result.path),
                "remote_url": result.metadata.get("filename", ""),
            }
        except Exception as exc:
            detail = str(exc)
            logger.warning("[Cover] image generation failed: %s", detail)
            return {"success": False, "error": detail}

    async def _generate_i2i(self, prompt: str, model: str, size: str, input_path: Path, output_path: Path) -> dict[str, Any]:
        """Generate image using unified Text2ImageService (i2i falls back to t2i for ComfyUI)."""
        # Check if using ComfyUI provider
        if self.model_config and self.model_config.get_image_provider() == "comfyui":
            # ComfyUI currently only supports t2i workflow, fall back to t2i
            logger.warning("[Cover] ComfyUI i2i not supported, falling back to t2i (input image ignored)")
            return await self._generate_t2i(prompt, model, size, output_path)

        # For Volcano engine, use native i2i API
        api_key, base_url = self._volcengine_credentials()
        if not api_key:
            return {"success": False, "error": "missing volcengine api_key"}
        if not input_path.exists() or input_path.stat().st_size <= 0:
            return {"success": False, "error": "plate image missing"}
        try:
            image_data = input_path.read_bytes()
            # 与图片翻译流程对齐：使用 data URL 作为 image 字段传入 i2i
            image_data_url = f"data:image/png;base64,{base64.b64encode(image_data).decode('utf-8')}"
        except Exception as exc:
            return {"success": False, "error": f"image encode failed: {exc}"}

        payload = {
            "model": model,
            "prompt": prompt,
            "size": size,
            "image": image_data_url,
            "watermark": False,
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        try:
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
            return {"success": True, "image_path": str(output_path), "remote_url": image_url}
        except Exception as exc:
            detail = str(exc)
            resp = getattr(exc, "response", None)
            if resp is not None:
                try:
                    detail = f"{detail} | body={resp.text[:800]}"
                except Exception:
                    pass
            return {"success": False, "error": detail}

    @staticmethod
    def _normalize_keyword(keyword: str, title: str) -> str:
        key = (keyword or "").strip()
        if key:
            return key
        title = (title or "").strip()
        if not title:
            return "高能"
        # 简单兜底：取前4个字符作为高亮关键词
        return title[:4]

    async def _is_vertical_video(self, task_id: str) -> bool:
        """根据任务第一个视频的宽高判断是否为竖版视频。
        优先从 status.json 的 videos 数组读取宽高，若无则直接用 ffmpeg probe 第一个原始视频文件。
        """
        import json as _json

        # 1) 尝试从 status.json 的 videos 数组读取宽高
        try:
            status_file = self.fm.status_file(task_id)
            if status_file.exists():
                content = await asyncio.to_thread(status_file.read_text, encoding="utf-8")
                status = _json.loads(content)
                videos = status.get("videos", [])
                if videos:
                    w = videos[0].get("width", 0)
                    h = videos[0].get("height", 0)
                    if w and h:
                        return h > w
        except Exception:
            pass

        # 2) fallback：用 ffmpeg probe 直接读取第一个原始视频的宽高
        try:
            video_dir = self.fm.task_dir(task_id) / "original_videos"
            if not video_dir.exists():
                return False
            files = sorted(video_dir.iterdir())
            if not files:
                return False
            video_path = files[0]
            proc = await asyncio.create_subprocess_exec(
                "ffprobe",
                "-v", "quiet",
                "-print_format", "json",
                "-show_streams",
                str(video_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout_bytes, _ = await proc.communicate()
            data = _json.loads(stdout_bytes.decode("utf-8"))
            streams = data.get("streams", [])
            if not streams:
                return False
            w = int(streams[0].get("width", 0) or 0)
            h = int(streams[0].get("height", 0) or 0)
            if w and h:
                return h > w
        except Exception:
            pass
        return False

    @staticmethod
    def _extract_json_block(text: str) -> str:
        raw = (text or "").strip()
        if not raw:
            return ""
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?", "", raw).strip()
            raw = re.sub(r"```$", "", raw).strip()
        start = raw.find("{")
        end = raw.rfind("}")
        if start >= 0 and end > start:
            return raw[start : end + 1]
        return raw

    @staticmethod
    def _normalize_short_text(value: str, max_len: int) -> str:
        text = (value or "").strip().replace("\n", "")
        return text[:max_len]

    @staticmethod
    def _sanitize_focus_text(value: str, max_len: int) -> str:
        text = (value or "").strip().replace("\n", "")
        # 避免与模板中的引号/尖括号冲突，导致模型端解析异常
        text = re.sub(r"[\"'""''<>《》]", "", text)
        text = re.sub(r"\s+", "", text)
        text = re.sub(r"[，,。.!！？?；;：:]", "", text)
        return text[:max_len]

    @staticmethod
    def _derive_title_from_script(script: str) -> str:
        text = (script or "").strip().replace("\n", " ")
        # 去掉序号前缀，尽量取第一句核心信息
        text = re.sub(r"^\s*\d+[\.、]\s*", "", text)
        text = re.split(r"[。！？!?~～\n]", text)[0]
        text = re.sub(r"\s+", "", text)
        if not text:
            return "封面标题"
        return text[:12]

    @classmethod
    def _extract_json_from_text(cls, text: str) -> tuple[str, str]:
        """从 LLM 响应文本中提取 title 和 keyword。

        策略1：从每个 { 位置开始逐字符扩展，找能完整解析的最小 JSON 对象
        策略2：正则匹配 标题：xxx / 关键词：yyy 格式
        """
        raw = (text or "").strip()
        if not raw:
            logger.warning("[Cover] _extract_json_from_text: LLM response is empty")
            return "", ""

        # 1) 从每个 { 位置开始，逐字符扩展直到找到能完整解析的 JSON
        best_data, best_len = None, 0
        pos = 0
        while True:
            start = raw.find("{", pos)
            if start < 0:
                break
            # 逐字符扩展，找能完整解析的最小 end
            for end in range(start + 1, len(raw) + 1):
                try:
                    data = json.loads(raw[start:end])
                    if "title" in data or "keyword" in data:
                        length = end - start
                        if length > best_len:
                            best_len = length
                            best_data = data
                except json.JSONDecodeError:
                    # JSON 不完整，继续扩（这是预期行为，不要 break）
                    continue
                except Exception:
                    continue
            pos = start + 1

        if best_data:
            title = cls._normalize_short_text(str(best_data.get("title") or ""), 20)
            keyword = cls._normalize_short_text(str(best_data.get("keyword") or ""), 12)
            if title:
                logger.debug("[Cover] _extract_json_from_text: JSON 提取成功 title=%r keyword=%r", title, keyword)
                return title, keyword

        # 2) 兜底：正则匹配 标题：xxx / 关键词：yyy 格式
        title_match = re.search(
            r'标题[：:]\s*["\u201c\u2018<\']?(.*?)["\u201d\u2019>]\s*(?:\n|$)|'
            r'标题[：:]\s*([^\n]{2,20})',
            raw,
            re.IGNORECASE,
        )
        kw_match = re.search(
            r'关键词[：:]\s*["\u201c\u2018<\']?(.*?)["\u201d\u2019>]\s*(?:\n|$)|'
            r'关键词[：:]\s*([^\n]{2,12})',
            raw,
            re.IGNORECASE,
        )
        title = ""
        if title_match:
            title = cls._normalize_short_text(title_match.group(1) or title_match.group(2) or "", 20)
        keyword = ""
        if kw_match:
            keyword = cls._normalize_short_text(kw_match.group(1) or kw_match.group(2) or "", 12)
        if title:
            logger.debug("[Cover] _extract_json_from_text: 正则提取 title=%r keyword=%r", title, keyword)
            return title, keyword

        logger.warning("[Cover] _extract_json_from_text: 无法从 LLM 响应提取 title/keyword，原始响应: %r", raw[:200])
        return "", ""

    @staticmethod
    def _render_template(template: str, values: dict[str, str]) -> str:
        rendered = template or ""
        for key, value in values.items():
            rendered = rendered.replace("{" + key + "}", value)
        return rendered

    def _current_llm_provider_and_model(self) -> tuple[str, str]:
        provider = str(self.model_config.get_llm_provider() or "")
        cfg = self.model_config.get_llm_config() or {}
        model = str(cfg.get("model") or "")
        return provider or "unknown", model or "unknown"

    async def _record_llm_call(self, step: str, system_prompt: str, user_prompt: str, response: str) -> None:
        provider, model = self._current_llm_provider_and_model()
        normalized_response = (response or "").strip()
        call = {
            "step": step,
            "llm_provider": provider,
            "llm_model": model,
            "system_prompt": system_prompt,
            "user_prompt": user_prompt,
            "response": normalized_response,
            "response_is_empty": not bool(normalized_response),
            "response_len": len(normalized_response),
        }
        self._llm_calls.append(call)
        logger.debug("[Cover] LLM call '%s' response (前300字): %s", step, (response or "")[:300])

    def _save_llm_calls(self, task_id: str) -> None:
        if not self._llm_calls:
            return
        try:
            path = self.fm.cover_output_dir(task_id) / "llm_calls.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            write_json(path, {"task_id": task_id, "calls": self._llm_calls})
        except Exception as exc:
            logger.warning("[Cover] failed to save llm_calls.json: %s", exc)

    async def _generate_title_and_keyword(self, script: str) -> tuple[str, str, bool, bool]:
        gen_cfg = self.prompt_cfg.get("title_keyword_generator", {}) if isinstance(self.prompt_cfg, dict) else {}
        system_prompt = str(gen_cfg.get("system") or "你是短视频封面策划师，请根据文案生成封面标题和高亮关键词。")
        user_template = str(
            gen_cfg.get("user_template")
            or "视频文案：\n{script}\n\n请输出 JSON：{\"title\":\"...\",\"keyword\":\"...\"}"
        )
        user_prompt = self._render_template(user_template, {"script": script})

        # 当模型返回空字符串时，显式重试；重试用尽后兜底并打标。
        for attempt in range(1, 4):
            try:
                result = await self.llm_service.chat_text(system_prompt, user_prompt, retries=3)
                await self._record_llm_call("title_keyword_generation", system_prompt, user_prompt, result)
                title, keyword = self._extract_json_from_text(result)
                title = self._sanitize_focus_text(title, 20)
                keyword = self._sanitize_focus_text(keyword, 12)
                if title:
                    keyword_fallback = not bool(keyword)
                    return title, self._normalize_keyword(keyword, title), False, keyword_fallback
                logger.warning("[Cover] title_keyword_generation empty title, retrying (%d/3)", attempt)
            except Exception as exc:
                logger.warning("[Cover] title_keyword_generation failed (%d/3): %s", attempt, exc)

        title = self._sanitize_focus_text(self._derive_title_from_script(script), 20)
        keyword = self._normalize_keyword("", title)
        return title, keyword, True, True

    async def _generate_keyword_if_needed(self, script: str, title: str, keyword: str) -> str:
        raw_keyword = (keyword or "").strip()
        if raw_keyword:
            return raw_keyword

        gen_cfg = self.prompt_cfg.get("keyword_extractor", {}) if isinstance(self.prompt_cfg, dict) else {}
        system_prompt = str(gen_cfg.get("system") or "请提取封面关键词。")
        user_template = str(gen_cfg.get("user_template") or "视频文案：\n{script}\n\n请输出视觉关键词：")
        if "{title}" in user_template:
            user_prompt = self._render_template(user_template, {"script": script, "title": title})
        else:
            base_prompt = self._render_template(user_template, {"script": script})
            user_prompt = f"{base_prompt}\n\n封面标题：{title}"

        try:
            result = await self.llm_service.chat_text(system_prompt, user_prompt, retries=3)
            await self._record_llm_call("keyword_extraction", system_prompt, user_prompt, result)
            value = (result or "").strip().replace("\n", "")
            for sep in ["，", "、", ",", "/", "|", " "]:
                if sep in value:
                    value = value.split(sep)[0]
                    break
            value = self._normalize_short_text(value, 12)
            return self._normalize_keyword(value, title)
        except Exception:
            return self._normalize_keyword("", title)

    async def _extract_script_visual_elements(self, script: str, enabled: bool) -> str:
        if not enabled:
            return ""
        ext_cfg = self.prompt_cfg.get("script_cover_extractor", {}) if isinstance(self.prompt_cfg, dict) else {}
        system_prompt = str(ext_cfg.get("system") or "提取视觉关键词。")
        user_template = str(ext_cfg.get("user_template") or "视频文案：\n{script}\n\n输出关键词：")
        user_prompt = self._render_template(user_template, {"script": script})
        try:
            result = await self.llm_service.chat_text(system_prompt, user_prompt, retries=3)
            await self._record_llm_call("script_visual_elements", system_prompt, user_prompt, result)
            return (result or "").strip().replace("\n", "")[:80]
        except Exception as exc:
            logger.warning("[Cover] script_visual_elements failed: %s", exc)
            return ""

    async def generate_cover(self, task_id: str, script: str, cover_cfg: dict[str, Any]) -> dict[str, Any]:
        enabled = bool(cover_cfg.get("enabled", False))
        payload: dict[str, Any] = {
            "task_id": task_id,
            "enabled": enabled,
            "status": "disabled" if not enabled else "processing",
            "updated_at": utc_now_iso(),
        }
        if not enabled:
            write_json(self.fm.cover_status_file(task_id), payload)
            return payload

        aspect_ratio = await self._resolve_cover_aspect_ratio(task_id, cover_cfg)

        # Determine model and size first (needed for both GRS and fallback)
        model = self._get_image_model(cover_cfg)
        size = self._get_image_size({**cover_cfg, "aspect_ratio": aspect_ratio})

        user_title = str(cover_cfg.get("title") or "").strip()
        user_keyword = str(cover_cfg.get("keyword") or "").strip()

        if user_title:
            title = self._sanitize_focus_text(user_title, 20)
            keyword = await self._generate_keyword_if_needed(script, title, user_keyword)
            keyword = self._sanitize_focus_text(keyword, 12)
            title_source = "user"
            keyword_source = "user" if user_keyword else "auto"
            title_generation_fallback = False
            keyword_generation_fallback = False
        else:
            title, auto_keyword, title_generation_fallback, keyword_generation_fallback = await self._generate_title_and_keyword(script)
            title = self._sanitize_focus_text(title, 20)
            keyword = self._sanitize_focus_text(user_keyword or auto_keyword, 12)
            keyword = self._normalize_keyword(keyword, title)
            title_source = "auto"
            keyword_source = "user" if user_keyword else "auto"

        use_script_cover = bool(cover_cfg.get("use_script_cover", False))
        visual_elements = await self._extract_script_visual_elements(script, use_script_cover)

        calligraphy_template = str(self.prompt_cfg.get("calligraphy_template") or "{title} {keyword}")
        t2i_template = str(self.prompt_cfg.get("t2i_template") or "{title} {keyword}")
        supplement = str(self.prompt_cfg.get("script_cover_supplement") or "")

        i2i_prompt = calligraphy_template.format(title=title, keyword=keyword)
        t2i_prompt = t2i_template.format(title=title, keyword=keyword)

        if visual_elements and supplement:
            extra = supplement.format(visual_elements=visual_elements)
            i2i_prompt += extra
            t2i_prompt += extra

        # Plate scanning (needed for both GRS i2i and fallback)
        plate_path = ""
        plate_dir = self.fm.cover_plate_dir(task_id)
        if plate_dir.exists():
            candidates = sorted(
                [
                    p
                    for p in plate_dir.iterdir()
                    if p.is_file()
                    and not p.name.startswith(".")
                    and p.suffix.lower() in _ALLOWED_IMAGE_SUFFIXES
                ]
            )
            if candidates:
                plate_path = str(candidates[0])

        output_path = self.fm.cover_output_dir(task_id) / "cover_final.png"
        final_prompt = i2i_prompt if plate_path else t2i_prompt

        # ========== GRS AI 封面优先逻辑 ==========
        grs_api_key = os.environ.get("GRS_API_KEY", "").strip()
        grs_base_url = os.environ.get("GRS_API_BASE_URL", "https://grsai.dakka.com.cn").strip().rstrip("/")
        grs_model = os.environ.get("GRS_MODEL", "nano-banana-fast").strip() or "nano-banana-fast"
        grs_image_size = os.environ.get("GRS_IMAGE_SIZE", "1K").strip() or "1K"

        if grs_api_key:
            try:
                # 准备参考图 Base64（I2I 模式）
                reference_b64 = ""
                if plate_path:
                    try:
                        reference_b64 = base64.b64encode(Path(plate_path).read_bytes()).decode("utf-8")
                    except Exception as exc:
                        logger.warning("[Cover] failed to encode plate for GRS: %s", exc)
                        plate_path = ""  # 降级到 T2I

                # 构造 ImageOptions，extra_params 传 GRS 专属参数
                grs_provider = GRSImageProvider(
                    base_url=grs_base_url,
                    api_key=grs_api_key,
                    model=grs_model,
                    image_size=grs_image_size,
                    poll_interval=5,
                    poll_timeout=120,
                )
                width, height = self._parse_size(size)
                options = ImageOptions(
                    width=width,
                    height=height,
                    timeout=300,
                    retries=3,
                    extra_params={
                        "aspect_ratio": aspect_ratio,
                        "reference_b64": reference_b64,
                    },
                )
                result = await grs_provider.generate(
                    prompt=final_prompt,
                    output_path=output_path,
                    options=options,
                )

                logger.info("[Cover] GRS generation succeeded: %s", result.path)
                payload.update({
                    "title": title,
                    "title_source": title_source,
                    "title_generation_fallback": title_generation_fallback,
                    "keyword": keyword,
                    "keyword_source": keyword_source,
                    "keyword_generation_fallback": keyword_generation_fallback,
                    "cover_provider": "grsai",
                    "grs_model": grs_model,
                    "grs_image_size": grs_image_size,
                    "grs_aspect_ratio": aspect_ratio,
                    "aspect_ratio": aspect_ratio,
                    "cover_path": str(result.path),
                    "remote_url": result.metadata.get("image_url", ""),
                    "status": "completed",
                    "updated_at": utc_now_iso(),
                })
                write_json(self.fm.cover_status_file(task_id), payload)
                self._save_llm_calls(task_id)
                return payload

            except Exception as exc:
                logger.warning("[Cover] GRS generation failed, falling back: %s", exc)
        # ========== GRS AI 结束 ==========

        cover_dir = self.fm.cover_output_dir(task_id)
        cover_dir.mkdir(parents=True, exist_ok=True)

        mode = "i2i" if plate_path else "t2i"

        if mode == "i2i":
            result = await self._generate_i2i(i2i_prompt, model, size, Path(plate_path), output_path)
        else:
            result = await self._generate_t2i(t2i_prompt, model, size, output_path)

        payload.update(
            {
                "title": title,
                "title_source": title_source,
                "title_generation_fallback": title_generation_fallback,
                "keyword": keyword,
                "keyword_source": keyword_source,
                "keyword_generation_fallback": keyword_generation_fallback,
                "frame_ms": int(cover_cfg.get("frame_ms", 30) or 30),
                "script_cover_enabled": use_script_cover,
                "script_visual_elements": visual_elements,
                "mode": mode,
                "prompt": final_prompt,
                "aspect_ratio": aspect_ratio,
                "image_model": model,
                "size": size,
                "plate_path": plate_path,
                "cover_path": str(output_path) if result.get("success") else "",
                "remote_url": result.get("remote_url", ""),
                "status": "completed" if result.get("success") else "failed",
                "error": result.get("error", ""),
                "updated_at": utc_now_iso(),
            }
        )
        write_json(self.fm.cover_status_file(task_id), payload)
        self._save_llm_calls(task_id)
        return payload
