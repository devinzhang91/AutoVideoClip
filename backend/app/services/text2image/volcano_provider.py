from __future__ import annotations

import asyncio
import base64
import logging
from pathlib import Path
from typing import Any

import httpx

from app.services.text2image.base import BaseImageProvider
from app.services.text2image.schemas import ImageOptions, ImageResult

logger = logging.getLogger(__name__)


class VolcanoImageProvider(BaseImageProvider):
    """Volcano Engine (ByteDance) text-to-image provider."""

    name = "volcano"

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://ark.cn-beijing.volces.com/api/v3",
        model: str = "doubao-seedream-4-5-251128",
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model

        if not self.api_key:
            logger.warning("[Text2Image] Volcano API key is empty!")

    def _get_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {
            "Content-Type": "application/json",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def generate(
        self,
        prompt: str,
        output_path: Path,
        options: ImageOptions | None = None,
    ) -> ImageResult:
        """Generate image using Volcano Engine API.

        Supports doubao-seedream models.
        """
        opts = options or ImageOptions()
        timeout = opts.timeout
        retries = opts.retries

        # Build size string - Volcano requires specific format
        # Minimum pixel requirement: 3,686,400 pixels (e.g., 1440x2560)
        MIN_PIXELS = 3686400
        width = opts.width or 1536
        height = opts.height or 2730

        # Ensure minimum pixel requirement
        current_pixels = width * height
        if current_pixels < MIN_PIXELS:
            # Scale up to meet minimum while maintaining aspect ratio
            scale = (MIN_PIXELS / current_pixels) ** 0.5
            width = int(width * scale)
            height = int(height * scale)
            logger.warning(
                "[Text2Image] Size too small (%d pixels), scaling up to %dx%d (%d pixels)",
                current_pixels, width, height, width * height
            )

        size_str = f"{width}x{height}"

        payload: dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
            "size": size_str,  # size is required for Volcano API
        }

        # Add optional parameters
        if opts.negative_prompt:
            payload["negative_prompt"] = opts.negative_prompt
        if opts.seed is not None:
            payload["seed"] = opts.seed

        # Merge extra params
        if opts.extra_params:
            payload.update(opts.extra_params)

        logger.info(
            "[Text2Image] Volcano request: model=%s size=%s payload_keys=%s",
            self.model,
            size_str,
            list(payload.keys()),
        )

        last_error = "unknown"
        for attempt in range(retries):
            try:
                timeout_config = httpx.Timeout(
                    connect=10.0,
                    read=float(timeout),
                    write=30.0,
                    pool=5.0,
                )

                async with httpx.AsyncClient(timeout=timeout_config) as client:
                    response = await client.post(
                        f"{self.base_url}/images/generations",
                        headers=self._get_headers(),
                        json=payload,
                    )
                    response.raise_for_status()
                    data = response.json()

                # Extract image data
                image_data = await self._extract_image_data(data)

                # Save to file
                output_path.parent.mkdir(parents=True, exist_ok=True)
                output_path.write_bytes(image_data)

                logger.info(
                    "[Text2Image] Volcano success: saved to %s (%d bytes)",
                    output_path,
                    len(image_data),
                )

                return ImageResult(
                    path=output_path,
                    provider=self.name,
                    model=self.model,
                    prompt=prompt,
                    width=width,
                    height=height,
                    seed=opts.seed,
                    metadata={
                        "response": data,
                    },
                )

            except httpx.HTTPStatusError as exc:
                # Log detailed error response for 4xx errors
                response_text = ""
                try:
                    response_text = exc.response.text[:500]
                except Exception:
                    pass
                last_error = f"{type(exc).__name__}: {str(exc)[:200]} | Response: {response_text}"
                logger.warning(
                    "[Text2Image] Volcano attempt %d/%d failed: %s | Payload: model=%s size=%s",
                    attempt + 1,
                    retries,
                    last_error,
                    payload.get("model"),
                    payload.get("size"),
                )
                if attempt < retries - 1:
                    wait_time = min(2 ** attempt, 30)
                    await asyncio.sleep(wait_time)
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
                logger.warning(
                    "[Text2Image] Volcano attempt %d/%d failed: %s",
                    attempt + 1,
                    retries,
                    last_error,
                )
                if attempt < retries - 1:
                    wait_time = min(2 ** attempt, 30)
                    await asyncio.sleep(wait_time)

        raise RuntimeError(f"Volcano image generation failed after {retries} retries: {last_error}")

    async def _extract_image_data(self, data: dict[str, Any]) -> bytes:
        """Extract image bytes from API response.

        Supports both base64-encoded images and URL-based responses.
        """
        # Handle different response formats
        if "data" in data and len(data["data"]) > 0:
            image_item = data["data"][0]
            # Check for base64 encoded image
            if "b64_json" in image_item:
                return base64.b64decode(image_item["b64_json"])
            # Check for URL and download
            if "url" in image_item:
                image_url = image_item["url"]
                logger.info("[Text2Image] Downloading image from URL: %s", image_url)
                timeout = httpx.Timeout(connect=10.0, read=60.0, write=10.0, pool=5.0)
                async with httpx.AsyncClient(timeout=timeout) as client:
                    response = await client.get(image_url)
                    response.raise_for_status()
                    return response.content

        # Direct base64 in response (legacy format)
        if "image" in data:
            return base64.b64decode(data["image"])

        raise ValueError(f"Cannot extract image data from response: {data.keys()}")
