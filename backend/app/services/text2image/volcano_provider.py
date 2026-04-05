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

        payload: dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
        }

        # Add optional parameters
        if opts.width and opts.height:
            payload["size"] = f"{opts.width}x{opts.height}"
        if opts.negative_prompt:
            payload["negative_prompt"] = opts.negative_prompt
        if opts.seed is not None:
            payload["seed"] = opts.seed

        # Merge extra params
        if opts.extra_params:
            payload.update(opts.extra_params)

        logger.info(
            "[Text2Image] Volcano request: model=%s size=%sx%s",
            self.model,
            opts.width,
            opts.height,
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
                image_data = self._extract_image_data(data)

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
                    width=opts.width,
                    height=opts.height,
                    seed=opts.seed,
                    metadata={
                        "response": data,
                    },
                )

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

    def _extract_image_data(self, data: dict[str, Any]) -> bytes:
        """Extract image bytes from API response."""
        # Handle different response formats
        if "data" in data and len(data["data"]) > 0:
            image_item = data["data"][0]
            # Check for base64 encoded image
            if "b64_json" in image_item:
                return base64.b64decode(image_item["b64_json"])
            # Check for URL (download if needed)
            if "url" in image_item:
                # For URL-based responses, we'd need to download
                raise NotImplementedError("URL-based image responses not yet implemented")

        # Direct base64 in response
        if "image" in data:
            return base64.b64decode(data["image"])

        raise ValueError(f"Cannot extract image data from response: {data.keys()}")
