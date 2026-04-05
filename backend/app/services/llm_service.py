from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any

import httpx

from app.core.model_config import ModelConfig

logger = logging.getLogger(__name__)
_JSON_RE = re.compile(r"\{[\s\S]*\}")

# 尝试导入 tiktoken 进行精确的 token 计数
try:
    import tiktoken
    TIKTOKEN_AVAILABLE = True
except ImportError:
    TIKTOKEN_AVAILABLE = False


def estimate_tokens(text: str, model: str = "gpt-3.5-turbo") -> int:
    """估算文本的 token 数量
    
    如果 tiktoken 可用，使用 tiktoken 精确计算
    否则使用简单估算：中文字符 ≈ 1.5 tokens，英文单词 ≈ 1.3 tokens
    """
    if TIKTOKEN_AVAILABLE:
        try:
            # 尝试使用 gpt-3.5-turbo 的编码器（通用）
            encoder = tiktoken.encoding_for_model("gpt-3.5-turbo")
            return len(encoder.encode(text))
        except Exception:
            pass
    
    # 简单估算方法
    # 中文字符：每个约 1.5 tokens
    # 英文单词：每个约 1.3 tokens
    # 数字和标点：每个约 0.5 tokens
    
    chinese_chars = len(re.findall(r'[\u4e00-\u9fff]', text))
    english_words = len(re.findall(r'[a-zA-Z]+', text))
    other_chars = len(text) - chinese_chars - sum(len(w) for w in re.findall(r'[a-zA-Z]+', text))
    
    return int(chinese_chars * 1.5 + english_words * 1.3 + other_chars * 0.5)


def count_tokens_in_messages(messages: list[dict], model: str = "gpt-3.5-turbo") -> int:
    """计算消息列表的总 token 数"""
    total = 0
    for msg in messages:
        # 每条消息有 4 个基础 token（角色分隔等）
        total += 4
        content = msg.get("content", "")
        if content:
            total += estimate_tokens(content, model)
    # 最后有 3 个 token 用于 assistant 提示
    total += 3
    return total


class LLMService:
    def __init__(self, llm_config: dict[str, Any] | ModelConfig | None = None) -> None:
        # Handle different input types for backward compatibility
        if llm_config is None:
            model_config = ModelConfig()
        elif isinstance(llm_config, ModelConfig):
            model_config = llm_config
        else:
            # Legacy dict config - still supported for backward compatibility
            providers = llm_config.get("providers", {})
            active_provider = llm_config.get("active_provider", "ollama")
            provider = providers.get(active_provider) or providers.get("ollama", {})

            self.provider_name = active_provider
            self.api_style = provider.get("api_style", "chat_completions")
            self.base_url = provider.get("base_url", "http://localhost:11434/v1").rstrip("/")
            self.model = provider.get("model", "qwen2.5:14b")
            self.timeout = int(provider.get("timeout", 120))
            self.temperature = provider.get("temperature")
            self.max_tokens = int(provider.get("max_tokens", 4096))
            # Some providers/endpoints reject response_format (e.g. Volcano /responses).
            # Keep it opt-in to prevent 400 InvalidParameter errors.
            self.supports_response_format = bool(provider.get("supports_response_format", False))
            self.api_key = provider.get("api_key") or os.getenv(provider.get("api_key_env", ""), "")
            self.extra_body = provider.get("extra_body", {})
            return

        # Use ModelConfig
        provider_name = model_config.get_llm_provider()
        llm_provider_config = model_config.get_llm_config()

        self.provider_name = provider_name
        self.base_url = llm_provider_config.get("base_url", "http://localhost:11434/v1").rstrip("/")
        self.model = llm_provider_config.get("model", "qwen2.5:14b")
        self.timeout = int(llm_provider_config.get("timeout", 120))
        self.temperature = llm_provider_config.get("temperature")
        self.max_tokens = int(llm_provider_config.get("max_tokens", 4096))
        # Some providers/endpoints reject response_format (e.g. Volcano /responses).
        # Keep it opt-in to prevent 400 InvalidParameter errors.
        self.supports_response_format = bool(llm_provider_config.get("supports_response_format", False))
        self.api_key = llm_provider_config.get("api_key", "")
        self.extra_body = {}

        # Set api_style based on provider
        if provider_name == "volcano":
            self.api_style = "responses"
        else:
            self.api_style = "chat_completions"

        # Validation: Log warning if API key is empty for non-ollama providers
        if not self.api_key and provider_name != "ollama":
            logger.warning("[LLM] API Key is empty for provider '%s'! Check your configuration.", provider_name)

        # Validation: Log error if model is empty
        if not self.model:
            logger.error("[LLM] Model is empty! Check your configuration.")

    def _extract_json(self, text: str) -> dict[str, Any]:
        text = text.strip()
        # 尝试直接解析
        if text.startswith("{"):
            try:
                return json.loads(text)
            except json.JSONDecodeError as e:
                # 可能是截断的 JSON，尝试修复
                logger.warning("[LLM] JSON parse failed, trying to fix truncated JSON: %s", str(e)[:100])
                fixed = self._fix_truncated_json(text)
                if fixed:
                    return json.loads(fixed)
                raise
        match = _JSON_RE.search(text)
        if not match:
            raise ValueError("llm output is not valid json")
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError as e:
            fixed = self._fix_truncated_json(match.group(0))
            if fixed:
                return json.loads(fixed)
            raise

    def _fix_truncated_json(self, text: str) -> str | None:
        """尝试修复被截断的 JSON"""
        # 1. 尝试补全缺少的闭合括号
        open_braces = text.count('{') - text.count('}')
        open_brackets = text.count('[') - text.count(']')
        
        fixed = text
        # 补全字符串引号（简单处理）
        if fixed.count('"') % 2 == 1:
            fixed = fixed.rsplit('"', 1)[0] + '"'
        
        # 补全括号和方括号
        fixed += '}' * open_braces
        fixed += ']' * open_brackets
        
        try:
            json.loads(fixed)
            logger.info("[LLM] Successfully fixed truncated JSON")
            return fixed
        except json.JSONDecodeError:
            return None

    async def chat_json(self, system_prompt: str, user_prompt: str, retries: int = 3, response_format: dict | None = None) -> dict[str, Any]:
        headers: dict[str, str] = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        # 脱敏显示URL（只显示域名部分）
        base_url_display = self.base_url.replace("https://", "").replace("http://", "").split("/")[0]
        
        # 验证关键配置
        if not self.api_key:
            logger.error("[LLM] API Key is empty! Check your configuration.")
        if not self.model:
            logger.error("[LLM] Model is empty! Check your configuration.")
        
        logger.info("[LLM] Request: provider=%s model=%s url=%s api_style=%s",
            self.provider_name, self.model, base_url_display, self.api_style)
        last_error = "unknown"
        for attempt in range(retries):
            try:
                if self.api_style == "responses":
                    payload = {
                        "model": self.model,
                        "input": f"[SYSTEM]\n{system_prompt}\n\n[USER]\n{user_prompt}",
                        "max_output_tokens": self.max_tokens,
                    }
                    # In responses mode, only send response_format when endpoint explicitly supports it.
                    if response_format and self.supports_response_format:
                        payload["response_format"] = response_format
                    if self.extra_body:
                        payload["extra_body"] = self.extra_body
                    url = f"{self.base_url}/responses"
                    # 计算输入 token（responses 格式）
                    input_text = f"{system_prompt}\n\n{user_prompt}"
                    input_tokens = estimate_tokens(input_text, self.model)
                else:
                    messages = [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ]
                    payload = {
                        "model": self.model,
                        "messages": messages,
                        "max_tokens": self.max_tokens,
                    }
                    # Only send response_format to endpoints that support it.
                    if response_format and self.supports_response_format:
                        payload["response_format"] = response_format
                    elif self.supports_response_format:
                        payload["response_format"] = {"type": "json_object"}
                    if self.temperature is not None:
                        payload["temperature"] = float(self.temperature)
                    url = f"{self.base_url}/chat/completions"
                    # 计算输入 token（chat_completions 格式）
                    input_tokens = count_tokens_in_messages(messages, self.model)
                
                # 记录输入 token 数量
                logger.info("[LLM] Input tokens: %d (est.) | Model: %s", input_tokens, self.model)

                # 精细超时控制：连接10s，读取使用配置超时，写入30s，池获取5s
                timeout_config = httpx.Timeout(
                    connect=10.0,
                    read=float(self.timeout),
                    write=30.0,
                    pool=5.0
                )
                async with httpx.AsyncClient(timeout=timeout_config) as client:
                    # 调试：打印请求信息（不打印敏感内容）
                    headers_display = {k: "***" if "auth" in k.lower() or k.lower() == "authorization" else v 
                                      for k, v in headers.items()}
                    logger.debug("[LLM] POST %s headers=%s payload_keys=%s", 
                                url, headers_display, list(payload.keys()))
                    response = await client.post(url, headers=headers, json=payload)
                response.raise_for_status()
                data = response.json()
                content = ""
                if self.api_style == "responses":
                    content = data.get("output_text", "")
                    if not content:
                        output_items = data.get("output", [])
                        for item in output_items:
                            for part in item.get("content", []):
                                if part.get("type") in {"output_text", "text"} and part.get("text"):
                                    content += part["text"]
                else:
                    content = data["choices"][0]["message"]["content"]
                result = self._extract_json(content)
                response_request_id = response.headers.get("x-request-id", "")
                
                # 计算输出 token 数量
                output_tokens = estimate_tokens(content, self.model)
                logger.info("[LLM] Output tokens: %d (est.) | Response length: %d chars", output_tokens, len(content))
                logger.info("[LLM] Total tokens: %d (est.) | Input: %d | Output: %d", 
                           input_tokens + output_tokens, input_tokens, output_tokens)
                
                logger.debug("[LLM] Response: status=%d request_id=%s len=%d", response.status_code, response_request_id, len(content))
                return result
            except Exception as exc:
                request_id = ""
                response = getattr(exc, "response", None)
                response_status = None
                response_text = ""
                exc_type = type(exc).__name__
                
                # 如果是 JSON 解析错误，记录原始内容以便调试
                if exc_type == "JSONDecodeError" and 'content' in locals():
                    content_preview = content[:500] + "..." if len(content) > 500 else content
                    logger.error("[LLM] Raw content that failed JSON parsing: %s", content_preview)
                
                if response is not None:
                    request_id = response.headers.get("x-request-id", "")
                    response_status = response.status_code
                    try:
                        response_text = response.text
                    except Exception:  # pragma: no cover - best effort read
                        response_text = "<unreadable response body>"
                
                # 构建详细的错误信息
                error_parts = [f"{exc_type}"]
                if str(exc):
                    error_parts.append(str(exc)[:200])
                if request_id:
                    error_parts.append(f"request_id={request_id}")
                
                last_error = " | ".join(error_parts)
                
                # 构建日志消息
                log_parts = [f"attempt={attempt+1}/{retries}"]
                if response_status is not None:
                    log_parts.append(f"status={response_status}")
                else:
                    log_parts.append("no_response")
                if response_text:
                    log_parts.append(f"body={response_text[:300]}")
                
                logger.warning(
                    "[LLM] Request failed (%s): %s",
                    " ".join(log_parts),
                    last_error,
                )
                
                # 退避重试：如果不是最后一次尝试，则等待后重试
                if attempt < retries - 1:
                    # 指数退避：2^attempt * 1秒，最多30秒
                    wait_time = min(2 ** attempt, 30)
                    logger.info("[LLM] Retrying in %ds...", wait_time)
                    await asyncio.sleep(wait_time)

        # 最终失败，提供诊断建议
        base_url_display = self.base_url.replace("https://", "").replace("http://", "").split("/")[0]
        logger.error(
            "[LLM] Failed after %d retries. Provider=%s, Model=%s, URL=%s",
            retries, self.provider_name, self.model, base_url_display
        )
        
        # 根据错误类型提供建议
        suggestions = []
        if "connection" in last_error.lower() or "connect" in last_error.lower():
            suggestions.append("检查网络连接和防火墙设置")
        if "timeout" in last_error.lower():
            suggestions.append(f"增加超时时间 (当前={self.timeout}s)")
        if "401" in last_error or "403" in last_error or "auth" in last_error.lower():
            suggestions.append("检查 API Key 是否正确")
        if "404" in last_error or "not found" in last_error.lower():
            suggestions.append("检查模型名称是否正确")
        
        if suggestions:
            logger.error("[LLM] 建议: %s", "; ".join(suggestions))
        
        raise RuntimeError(f"llm call failed after {retries} retries: {last_error}")

    async def chat_text(self, system_prompt: str, user_prompt: str, retries: int = 3) -> str:
        """调用 LLM 返回纯文本内容（用于标题、关键词等非 JSON 场景）"""
        headers: dict[str, str] = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        last_error = "unknown"
        for attempt in range(retries):
            try:
                if self.api_style == "responses":
                    payload: dict[str, Any] = {
                        "model": self.model,
                        "input": f"[SYSTEM]\n{system_prompt}\n\n[USER]\n{user_prompt}",
                        "max_output_tokens": min(self.max_tokens, 2048),
                    }
                    if self.extra_body:
                        payload["extra_body"] = self.extra_body
                    url = f"{self.base_url}/responses"
                else:
                    payload = {
                        "model": self.model,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        "max_tokens": min(256, self.max_tokens),
                    }
                    if self.temperature is not None:
                        payload["temperature"] = float(self.temperature)
                    url = f"{self.base_url}/chat/completions"
                timeout_config = httpx.Timeout(connect=10.0, read=float(self.timeout), write=30.0, pool=5.0)
                async with httpx.AsyncClient(timeout=timeout_config) as client:
                    response = await client.post(url, headers=headers, json=payload)
                response.raise_for_status()
                data = response.json()
                if self.api_style == "responses":
                    content = data.get("output_text", "")
                    if not content:
                        for item in data.get("output", []):
                            for part in item.get("content", []):
                                if part.get("type") in {"output_text", "text"} and part.get("text"):
                                    content += part["text"]
                else:
                    content = data["choices"][0]["message"]["content"]
                return content.strip()
            except Exception as exc:
                last_error = str(exc)
                if attempt < retries - 1:
                    await asyncio.sleep(min(2 ** attempt, 30))
        raise RuntimeError(f"llm chat_text failed after {retries} retries: {last_error}")
