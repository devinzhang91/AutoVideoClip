from __future__ import annotations

import json
from typing import Any


def _safe_dump(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, indent=2)


def build_prompt(template: dict[str, Any], **kwargs: Any) -> tuple[str, str, dict | None]:
    system_prompt = template.get("system_prompt", "")
    user_prompt_template = template.get("user_prompt_template", "")
    values = {k: _safe_dump(v) for k, v in kwargs.items()}
    user_prompt = user_prompt_template.format(**values)

    # Prepare response_format for providers that support structured response parsing.
    # Always use the top-level json_schema as the source of truth.
    response_format = template.get("response_format")
    if isinstance(response_format, dict):
        top_schema = template.get("json_schema") or {}
        rf_js = response_format.get("json_schema")
        if isinstance(rf_js, dict):
            # Always populate/overwrite schema from top-level json_schema
            rf_js["schema"] = top_schema
            response_format["json_schema"] = rf_js
        else:
            # If response_format lacks json_schema, create it from top-level
            response_format["json_schema"] = {
                "name": rf_js.get("name", "result") if isinstance(rf_js, dict) else "result",
                "schema": top_schema,
                "strict": True
            }

    return system_prompt, user_prompt, response_format
