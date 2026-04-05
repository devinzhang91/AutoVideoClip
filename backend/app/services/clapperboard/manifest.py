"""Manifest manager for clapperboard."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from app.utils.file_manager import TaskFileManager
from app.utils.json_loader import read_json, write_json

logger = logging.getLogger(__name__)


class ManifestManager:
    """Manage clapperboard manifest files."""

    def __init__(self, fm: TaskFileManager) -> None:
        self.fm = fm

    def write(self, task_id: str) -> None:
        """Write manifest file for task."""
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
        """Get complete bundle of clapperboard data."""
        safe_read = lambda p: read_json(p) if p.exists() else {}

        return {
            "config": safe_read(self.fm.clapperboard_config_file(task_id)),
            "status": safe_read(self.fm.clapperboard_status_file(task_id)),
            "scenes": safe_read(self.fm.clapperboard_scenes_file(task_id)),
            "scene_prompts": safe_read(self.fm.clapperboard_prompts_file(task_id)),
            "scene_video_prompts": safe_read(self.fm.clapperboard_video_prompts_file(task_id)),
            "scene_alignment": safe_read(self.fm.clapperboard_alignment_file(task_id)),
            "scene_images": safe_read(self.fm.clapperboard_images_file(task_id)),
            "scene_videos": safe_read(self.fm.clapperboard_videos_file(task_id)),
            "cover": safe_read(self.fm.clapperboard_cover_file(task_id)),
            "manifest": safe_read(self.fm.clapperboard_manifest_file(task_id)),
        }
