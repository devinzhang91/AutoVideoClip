from __future__ import annotations

from typing import Any


# Fields that should be converted from milliseconds to seconds
MS_TO_SEC_FIELDS = {
    "start_time", "end_time",  # ASR segment timestamps
    "start", "end",            # Time range timestamps
    "clip_start_time",         # Clip start time in original timeline
}

# Root keys where the API returns structures whose timestamps are stored in ms on disk.
# Config values such as config.videos[].duration are already seconds and must not be converted.
TIME_ROOT_KEYS = {
    "asr_results",
    "llm_correction",
    "subtitle_alignment",
    "llm_clipping",
    "llm_chapters",
    "result",
}


def _should_convert(path: str, key: str, value: Any) -> bool:
    if not isinstance(value, (int, float)):
        return False
    if key not in MS_TO_SEC_FIELDS:
        return False
    root_key = path.split(".", 1)[0] if path else ""
    return root_key in TIME_ROOT_KEYS


def convert_ms_to_sec(data: Any, path: str = "") -> Any:
    """Recursively convert millisecond timestamps to seconds for frontend display.
    
    Args:
        data: The data to convert (dict, list, or value)
        path: Current path in the data structure (for context-aware conversion)
    
    Returns:
        Converted data with time fields in seconds
    """
    if isinstance(data, dict):
        result = {}
        for key, value in data.items():
            new_path = f"{path}.{key}" if path else key
            
            if isinstance(value, (dict, list)):
                # Recursively process nested structures
                result[key] = convert_ms_to_sec(value, new_path)
            elif _should_convert(path, key, value):
                # Convert milliseconds to seconds
                result[key] = value / 1000.0
            else:
                result[key] = value
        return result
    elif isinstance(data, list):
        return [convert_ms_to_sec(item, path) for item in data]
    else:
        return data


def convert_artifacts_for_frontend(artifacts: dict[str, Any]) -> dict[str, Any]:
    """Convert all time fields in artifacts from milliseconds to seconds.
    
    Args:
        artifacts: Dictionary containing various artifact data
    
    Returns:
        Converted artifacts with time fields in seconds
    """
    result = {}
    for key, value in artifacts.items():
        result[key] = convert_ms_to_sec(value, key)
    return result


def convert_result_for_frontend(result: dict[str, Any]) -> dict[str, Any]:
    """Convert result data from milliseconds to seconds for frontend display.
    
    Args:
        result: Result dictionary from task processing
    
    Returns:
        Converted result with time fields in seconds
    """
    return convert_ms_to_sec(result, "result")
