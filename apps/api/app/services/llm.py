import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlparse

import httpx

from app.core.config import Settings
from app.services.ui_compiler import maybe_build_demo_ui_widget_block

ProviderKind = Literal["openai-compatible", "mock"]


@dataclass(slots=True)
class LLMUsage:
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


@dataclass(slots=True)
class LLMToolCall:
    name: str
    arguments: str
    id: str = ""


@dataclass(slots=True)
class LLMStreamChunk:
    delta: str | None = None
    usage: LLMUsage | None = None
    finish_reason: str | None = None
    model: str | None = None
    tool_calls: list[LLMToolCall] | None = None


class LLMError(Exception):
    """Raised when the upstream LLM provider fails or returns invalid data."""


def resolve_provider(settings: Settings) -> ProviderKind:
    """Use OpenAI-compatible upstream when LLM_API_KEY is configured, else explicit mock stream."""
    return "openai-compatible" if settings.llm_api_key.strip() else "mock"


def estimate_tokens(text: str) -> int:
    """Rough deterministic token count fallback when upstream omits usage metadata."""
    normalized = text.strip()
    if not normalized:
        return 0
    return max(1, (len(normalized) + 3) // 4)


def estimate_messages_tokens(messages: list[dict[str, Any]]) -> int:
    total = 0
    for item in messages:
        content = item.get("content")
        if isinstance(content, str):
            total += estimate_tokens(content) + 4
        elif item.get("tool_calls"):
            total += estimate_tokens(json.dumps(item["tool_calls"], ensure_ascii=False)) + 4
        else:
            total += 4
    return total


async def _stream_mock_completion(
    messages: list[dict[str, Any]],
    model: str,
    rag_enabled: bool,
    citations: list[dict] | None = None,
) -> AsyncIterator[LLMStreamChunk]:
    """Emit deterministic simulated SSE chunks when no LLM_API_KEY is configured."""
    user_messages = [
        str(item.get("content") or "") for item in messages if item.get("role") == "user"
    ]
    latest_prompt = user_messages[-1] if user_messages else ""
    history_turns = len(user_messages)

    if rag_enabled and citations:
        top = citations[0]
        citation_summary = (
            f"已通过 pgvector 召回 {len(citations)} 条知识库片段，"
            f"最相关来源 [1] {top['filename']}（片段 #{top['chunk_index']}，相似度 {top['score']:.2f}）：\n"
            f"「{top['preview']}」\n"
        )
    elif rag_enabled:
        citation_summary = "当前已开启知识库检索，但知识库中暂未命中相关文档片段（请先在「知识库」标签页上传文档）。\n"
    else:
        citation_summary = "当前处于纯对话模式，未触发知识库检索。\n"

    demo_widget = maybe_build_demo_ui_widget_block(latest_prompt)
    reply = (
        f"[本地模拟流 · 未配置 LLM_API_KEY]\n"
        f"已收到你的第 {history_turns} 条提问：「{latest_prompt}」。\n"
        f"{citation_summary}"
        f"后端已通过 SSE 分片推送这段回复，结束后会自动把消息与 Token 用量写入 PostgreSQL。"
        f"{demo_widget}"
    )

    chunk_size = 10
    for idx in range(0, len(reply), chunk_size):
        yield LLMStreamChunk(delta=reply[idx : idx + chunk_size], model=model)
        await asyncio.sleep(0.01)

    prompt_tokens = estimate_messages_tokens(messages)
    completion_tokens = estimate_tokens(reply)
    yield LLMStreamChunk(
        usage=LLMUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        ),
        finish_reason="stop",
        model=model,
    )


async def _stream_openai_compatible(
    messages: list[dict[str, Any]],
    model: str,
    settings: Settings,
    tools: list[dict[str, Any]] | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> AsyncIterator[LLMStreamChunk]:
    """Stream tokens from an OpenAI-compatible /chat/completions endpoint."""
    endpoint = f"{settings.llm_api_base.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.llm_api_key.strip()}",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if settings.llm_max_output_tokens > 0:
        payload["max_tokens"] = settings.llm_max_output_tokens
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    owns_client = http_client is None
    is_local_host = urlparse(endpoint).hostname in {"localhost", "127.0.0.1", "::1", "host.docker.internal"}
    client = http_client or httpx.AsyncClient(
        timeout=httpx.Timeout(settings.llm_timeout_seconds, connect=10.0),
        trust_env=not is_local_host,
    )

    collected_parts: list[str] = []
    tool_call_buffers: dict[int, dict[str, str]] = {}
    observed_usage: LLMUsage | None = None
    observed_model = model
    finish_reason: str | None = None

    try:
        async with client.stream("POST", endpoint, headers=headers, json=payload) as response:
            if response.status_code >= 400:
                detail = f"上游大模型返回错误（HTTP {response.status_code}）。"
                try:
                    raw_body = await response.aread()
                    error_json = json.loads(raw_body.decode("utf-8", errors="ignore"))
                    upstream_msg = error_json.get("error", {}).get("message")
                    if isinstance(upstream_msg, str) and upstream_msg.strip():
                        detail = f"上游大模型错误（HTTP {response.status_code}）：{upstream_msg.strip()[:200]}"
                except Exception:
                    pass
                raise LLMError(detail)

            async for raw_line in response.aiter_lines():
                line = raw_line.strip()
                if not line or line.startswith(":") or not line.startswith("data:"):
                    continue

                data_str = line[len("data:") :].strip()
                if data_str == "[DONE]":
                    break

                try:
                    event_data = json.loads(data_str)
                except json.JSONDecodeError:
                    continue

                if isinstance(event_data.get("model"), str):
                    observed_model = event_data["model"]

                usage_raw = event_data.get("usage")
                if isinstance(usage_raw, dict):
                    prompt_tokens = int(usage_raw.get("prompt_tokens") or 0)
                    completion_tokens = int(usage_raw.get("completion_tokens") or 0)
                    total_tokens = int(
                        usage_raw.get("total_tokens") or (prompt_tokens + completion_tokens)
                    )
                    observed_usage = LLMUsage(
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        total_tokens=total_tokens,
                    )

                choices = event_data.get("choices")
                if not isinstance(choices, list) or not choices:
                    continue

                first_choice = choices[0]
                if not isinstance(first_choice, dict):
                    continue

                if isinstance(first_choice.get("finish_reason"), str):
                    finish_reason = first_choice["finish_reason"]

                delta_obj = first_choice.get("delta")
                if isinstance(delta_obj, dict):
                    delta_text = delta_obj.get("content")
                    if isinstance(delta_text, str) and delta_text:
                        collected_parts.append(delta_text)
                        yield LLMStreamChunk(delta=delta_text, model=observed_model)

                    delta_tool_calls = delta_obj.get("tool_calls")
                    if isinstance(delta_tool_calls, list):
                        for tc in delta_tool_calls:
                            if not isinstance(tc, dict):
                                continue
                            idx = int(tc.get("index", 0))
                            buf = tool_call_buffers.setdefault(
                                idx, {"id": "", "name": "", "arguments": ""}
                            )
                            if isinstance(tc.get("id"), str) and tc["id"]:
                                buf["id"] = tc["id"]
                            fn = tc.get("function")
                            if isinstance(fn, dict):
                                if isinstance(fn.get("name"), str):
                                    buf["name"] += fn["name"]
                                if isinstance(fn.get("arguments"), str):
                                    buf["arguments"] += fn["arguments"]
    except LLMError:
        raise
    except httpx.TimeoutException:
        raise LLMError("请求上游大模型超时，请稍后重试。") from None
    except httpx.HTTPError as exc:
        raise LLMError(f"连接上游大模型失败（{exc.__class__.__name__}）。") from None
    finally:
        if owns_client:
            await client.aclose()

    assembled_tool_calls = [
        LLMToolCall(
            id=buf["id"] or f"call_{idx}",
            name=buf["name"].strip(),
            arguments=buf["arguments"],
        )
        for idx, buf in sorted(tool_call_buffers.items())
        if buf["name"].strip()
    ]

    if observed_usage is None:
        prompt_tokens = estimate_messages_tokens(messages)
        completion_tokens = estimate_tokens("".join(collected_parts))
        observed_usage = LLMUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        )

    yield LLMStreamChunk(
        usage=observed_usage,
        finish_reason=finish_reason or ("tool_calls" if assembled_tool_calls else "stop"),
        model=observed_model,
        tool_calls=assembled_tool_calls or None,
    )


async def stream_chat_completion(
    *,
    messages: list[dict[str, Any]],
    model: str,
    settings: Settings,
    rag_enabled: bool = False,
    citations: list[dict] | None = None,
    tools: list[dict[str, Any]] | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> AsyncIterator[LLMStreamChunk]:
    """Stream assistant tokens from either OpenAI-compatible upstream or local mock provider."""
    provider = resolve_provider(settings)
    if provider == "mock":
        async for chunk in _stream_mock_completion(messages, model, rag_enabled, citations):
            yield chunk
        return

    async for chunk in _stream_openai_compatible(
        messages=messages,
        model=model,
        settings=settings,
        tools=tools,
        http_client=http_client,
    ):
        yield chunk


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    """Parse a JSON object from raw LLM text, tolerating fenced ```json code blocks."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            parsed = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError:
            return None
    return parsed if isinstance(parsed, dict) else None


async def complete_json(
    *,
    messages: list[dict[str, str]],
    model: str,
    settings: Settings,
    temperature: float = 0.0,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any] | None:
    """Call an OpenAI-compatible /chat/completions endpoint non-streaming and parse a JSON object."""
    if resolve_provider(settings) == "mock":
        return None

    endpoint = f"{settings.llm_api_base.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.llm_api_key.strip()}",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "stream": False,
        "response_format": {"type": "json_object"},
    }

    owns_client = http_client is None
    is_local_host = urlparse(endpoint).hostname in {"localhost", "127.0.0.1", "::1", "host.docker.internal"}
    client = http_client or httpx.AsyncClient(
        timeout=httpx.Timeout(min(settings.llm_timeout_seconds, 30.0), connect=10.0),
        trust_env=not is_local_host,
    )
    try:
        response = await client.post(endpoint, headers=headers, json=payload)
        if response.status_code >= 400:
            raise LLMError(f"上游大模型 JSON 调用失败（HTTP {response.status_code}）。")
        data = response.json()
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            return None
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            return None
        return _extract_json_object(content)
    except LLMError:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise LLMError(f"连接上游大模型失败（{exc.__class__.__name__}）。") from None
    finally:
        if owns_client:
            await client.aclose()
