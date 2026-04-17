# GRS AI 封面生成实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在封面生成流程中优先调用 GRS AI，失败时自动降级到现有 Text2ImageService

**Architecture:** 新增 `GRSImageProvider` 遵循 `BaseImageProvider` 接口；在 `CoverOrchestratorService.generate_cover` 中优先调用 GRS，失败后走现有降级逻辑。GRS 配置独立于 `model_state.json`，通过 `.env` 环境变量控制。

**Tech Stack:** Python 3.11+, httpx, BaseImageProvider 模式

---

## 文件变更总览

| 操作 | 文件 |
|------|------|
| 新增 | `backend/app/services/text2image/grs_provider.py` |
| 修改 | `backend/app/services/cover_orchestrator_service.py` |
| 修改 | `.env` |

---

## Task 1: 新增 GRSImageProvider

**文件:**
- 新增: `backend/app/services/text2image/grs_provider.py`
- 参考: `backend/app/services/text2image/comfyui_provider.py`（同类 Provider 实现）

- [ ] **Step 1: 创建 `grs_provider.py`，实现 GRSImageProvider 类**

```python
# backend/app/services/text2image/grs_provider.py
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

import httpx

from app.services.text2image.base import BaseImageProvider
from app.services.text2image.schemas import ImageOptions, ImageResult

logger = logging.getLogger(__name__)


class GRSImageProvider(BaseImageProvider):
    """GRS AI text-to-image provider via HTTP API.

    Uses polling (webHook="-1") to get task id, then polls /v1/draw/result
    every 5 seconds until status == "succeeded" or timeout (120s).

    Supports reference image via urls field (URL or Base64 data URL).
    """

    name = "grsai"

    def __init__(
        self,
        base_url: str = "https://grsai.dakka.com.cn",
        api_key: str = "",
        model: str = "nano-banana-fast",
        image_size: str = "1K",
        poll_interval: int = 5,
        poll_timeout: int = 120,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.image_size = image_size
        self.poll_interval = poll_interval
        self.poll_timeout = poll_timeout
        logger.info(
            "[GRS] Initialized: base_url=%s model=%s image_size=%s",
            self.base_url, self.model, self.image_size,
        )

    def _build_payload(
        self,
        prompt: str,
        aspect_ratio: str,
        reference_b64: str | None,
    ) -> dict[str, Any]:
        """Build request body for /v1/draw/nano-banana."""
        urls: list[str] = []
        if reference_b64:
            urls.append(f"data:image/png;base64,{reference_b64}")

        return {
            "model": self.model,
            "prompt": prompt,
            "aspectRatio": aspect_ratio,
            "imageSize": self.image_size,
            "urls": urls or None,
            "webHook": "-1",
            "shutProgress": True,
        }

    async def generate(
        self,
        prompt: str,
        output_path: Path,
        options: ImageOptions | None = None,
    ) -> ImageResult:
        """Generate image using GRS AI API with polling."""
        opts = options or ImageOptions()
        retries = opts.retries

        # Extract GRS-specific params from extra_params
        extra = opts.extra_params
        aspect_ratio = extra.get("aspect_ratio", "16:9")
        reference_b64 = extra.get("reference_b64", "")

        payload = self._build_payload(prompt, aspect_ratio, reference_b64)

        logger.info(
            "[GRS] Generating: aspect_ratio=%s image_size=%s has_ref=%s (timeout=%ds)",
            aspect_ratio, self.image_size, bool(reference_b64), self.poll_timeout,
        )

        last_error = "unknown"
        for attempt in range(retries):
            try:
                task_id = await self._submit(prompt, payload)
                image_url = await self._poll_result(task_id)
                await self._download_image(image_url, output_path)

                logger.info(
                    "[GRS] Success: %s (%d bytes)",
                    output_path, output_path.stat().st_size,
                )
                return ImageResult(
                    path=output_path,
                    provider=self.name,
                    model=self.model,
                    prompt=prompt,
                    width=opts.width,
                    height=opts.height,
                    metadata={"task_id": task_id, "image_url": image_url},
                )
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
                logger.warning(
                    "[GRS] Attempt %d/%d failed: %s",
                    attempt + 1, retries, last_error,
                )
                if attempt < retries - 1:
                    wait_time = min(2 ** attempt, 30)
                    await asyncio.sleep(wait_time)

        raise RuntimeError(f"GRS image generation failed after {retries} retries: {last_error}")

    async def _submit(self, prompt: str, payload: dict[str, Any]) -> str:
        """POST /v1/draw/nano-banana, return task id."""
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{self.base_url}/v1/draw/nano-banana",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()

        task_id = data.get("id") or data.get("data", {}).get("id")
        if not task_id:
            raise RuntimeError(f"No task id in GRS response: {data}")
        logger.info("[GRS] Task submitted: id=%s", task_id)
        return str(task_id)

    async def _poll_result(self, task_id: str) -> str:
        """Poll /v1/draw/result every 5s until succeeded or failed."""
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        start_time = asyncio.get_event_loop().time()

        async with httpx.AsyncClient(timeout=30.0) as client:
            while True:
                elapsed = asyncio.get_event_loop().time() - start_time
                if elapsed > self.poll_timeout:
                    raise TimeoutError(f"GRS polling timed out after {self.poll_timeout}s (id={task_id})")

                resp = await client.post(
                    f"{self.base_url}/v1/draw/result",
                    headers=headers,
                    json={"id": task_id},
                )
                resp.raise_for_status()
                data = resp.json()

                # Support both direct response and wrapped {code, data} format
                result = data.get("data", data)
                status = result.get("status", "")
                progress = result.get("progress", 0)

                if status == "succeeded":
                    results = result.get("results", [])
                    if not results:
                        raise RuntimeError(f"GRS succeeded but no results: {result}")
                    image_url = results[0].get("url", "")
                    if not image_url:
                        raise RuntimeError(f"GRS succeeded but no url in results: {result}")
                    return image_url

                if status == "failed":
                    failure_reason = result.get("failure_reason", "")
                    error_msg = result.get("error", "")
                    raise RuntimeError(
                        f"GRS task failed (id={task_id}): reason={failure_reason} error={error_msg}"
                    )

                logger.debug("[GRS] Polling id=%s progress=%d status=%s", task_id, progress, status)
                await asyncio.sleep(self.poll_interval)

    async def _download_image(self, url: str, output_path: Path) -> None:
        """Download generated image from URL to output_path."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            output_path.write_bytes(resp.content)
```

- [ ] **Step 2: 运行语法检查**

Run: `cd /Users/zhangyoujin/Documents/projects/ai_video_editor && python -m py_compile backend/app/services/text2image/grs_provider.py`
Expected: 无输出（成功）

- [ ] **Step 3: 提交**

```bash
git add backend/app/services/text2image/grs_provider.py
git commit -m "feat: 新增 GRSImageProvider，实现 GRS AI 文生图/图生图接口"
```

---

## Task 2: 修改 `.env` 添加 GRS 配置项

**文件:**
- 修改: `.env`（在文件末尾追加配置）

- [ ] **Step 1: 在 `.env` 末尾追加 GRS 配置**

```bash
# -----------------------------------------------------------------------------
# GRS AI 封面专用配置（可选，不填则跳过 GRS，走现有逻辑）
# -----------------------------------------------------------------------------
GRS_API_BASE_URL=https://grsai.dakka.com.cn
# GRS_API_KEY=your-apikey-here          # 取消注释并填入你的 API key
GRS_MODEL=nano-banana-fast              # 可选，默认 nano-banana-fast
GRS_IMAGE_SIZE=1K                       # 可选，默认 1K
```

- [ ] **Step 2: 提交**

```bash
git add .env
git commit -m "feat: 新增 GRS AI 封面配置项"
```

---

## Task 3: 修改 `CoverOrchestratorService` 集成 GRS 调用

**文件:**
- 修改: `backend/app/services/cover_orchestrator_service.py`

需要修改的区域：在 `generate_cover` 方法中，封面生成调用前新增 GRS 优先逻辑。

- [ ] **Step 1: 在 `cover_orchestrator_service.py` 顶部 import 区域添加**

```python
# 在现有 import 区域添加（不需要新增文件引入）
# 已有: import httpx, logging, base64 等
# 新增 GRS 相关导入（延迟导入避免循环依赖）
```

在 `generate_cover` 方法开头（`cover_dir.mkdir` 之前），插入以下 GRS 调用逻辑：

```python
# ========== GRS AI 封面优先逻辑 ==========
grs_api_key = os.environ.get("GRS_API_KEY", "").strip()
grs_base_url = os.environ.get("GRS_API_BASE_URL", "https://grsai.dakka.com.cn").strip().rstrip("/")
grs_model = os.environ.get("GRS_MODEL", "nano-banana-fast").strip() or "nano-banana-fast"
grs_image_size = os.environ.get("GRS_IMAGE_SIZE", "1K").strip() or "1K"

if grs_api_key:
    try:
        # 推断 aspectRatio
        aspect_ratio = "9:16" if self._is_vertical_video(task_id) else "16:9"

        # 准备参考图 Base64（I2I 模式）
        reference_b64 = ""
        if plate_path:
            try:
                reference_b64 = base64.b64encode(Path(plate_path).read_bytes()).decode("utf-8")
            except Exception as exc:
                logger.warning("[Cover] failed to encode plate for GRS: %s", exc)
                plate_path = ""  # 降级到 T2I

        # 构造 ImageOptions，extra_params 传 GRS 专属参数
        from app.services.text2image.schemas import ImageOptions
        from app.services.text2image.grs_provider import GRSImageProvider

        grs_provider = GRSImageProvider(
            base_url=grs_base_url,
            api_key=grs_api_key,
            model=grs_model,
            image_size=grs_image_size,
            poll_interval=5,
            poll_timeout=120,
        )
        options = ImageOptions(
            width=1080,
            height=1920,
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
            "cover_provider": "grsai",
            "grs_model": grs_model,
            "grs_image_size": grs_image_size,
            "grs_aspect_ratio": aspect_ratio,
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
```

**注意**：上述代码插入到 `generate_cover` 方法中，在 `cover_dir = self.fm.cover_output_dir(task_id)` 之前。

同时需要添加 `_is_vertical_video` 方法：

```python
async def _is_vertical_video(self, task_id: str) -> bool:
    """根据任务第一个视频的宽高判断是否为竖版视频。"""
    import json
    try:
        status_file = self.fm.task_status_file(task_id)
        if not status_file.exists():
            return False
        with open(status_file, "r", encoding="utf-8") as f:
            status = json.load(f)
        videos = status.get("videos", [])
        if not videos:
            return False
        first = videos[0]
        width = first.get("width", 0)
        height = first.get("height", 0)
        if width and height:
            return height > width
        return False
    except Exception:
        return False
```

- [ ] **Step 2: 语法检查**

Run: `cd /Users/zhangyoujin/Documents/projects/ai_video_editor && python -m py_compile backend/app/services/cover_orchestrator_service.py`
Expected: 无输出（成功）

- [ ] **Step 3: 提交**

```bash
git add backend/app/services/cover_orchestrator_service.py
git commit -m "feat: 封面生成优先调用 GRS AI，失败后降级到 Text2ImageService"
```

---

## Task 4: 验证测试

**文件:**
- 参考: `test/test_cover.py`

- [ ] **Step 1: 确认测试可以运行（不依赖真实 GRS API）**

```bash
cd /Users/zhangyoujin/Documents/projects/ai_video_editor
python -c "
from app.services.text2image.grs_provider import GRSImageProvider
from app.services.text2image.base import BaseImageProvider
from pathlib import Path
# 验证 GRSImageProvider 正确继承 BaseImageProvider
assert issubclass(GRSImageProvider, BaseImageProvider)
# 验证实例化
p = GRSImageProvider(api_key='test')
assert p.name == 'grsai'
assert p.model == 'nano-banana-fast'
print('GRSImageProvider 基础检查通过')
"
```

- [ ] **Step 2: 提交测试验证**

```bash
git add -A && git commit -m "test: 验证 GRSImageProvider 基本结构"
```

---

## 变更汇总

| 文件 | 操作 |
|------|------|
| `backend/app/services/text2image/grs_provider.py` | 新增（~180行） |
| `backend/app/services/cover_orchestrator_service.py` | 修改：插入 GRS 调用逻辑 + `_is_vertical_video` 方法 |
| `.env` | 修改：追加 GRS 配置项 |

## 测试检查清单

- [ ] 无 GRS_API_KEY 配置时，封面走现有逻辑（ComfyUI/Volcano）
- [ ] 配置 GRS_API_KEY，无底片时走 T2I，调用 GRS 成功
- [ ] 配置 GRS_API_KEY，有底片时走 I2I，调用 GRS 成功
- [ ] GRS API 失败时正确降级到 Text2ImageService
- [ ] 竖版视频用 `9:16`，横版用 `16:9`
- [ ] cover/status.json 正确记录 `cover_provider: "grsai"` 等字段
