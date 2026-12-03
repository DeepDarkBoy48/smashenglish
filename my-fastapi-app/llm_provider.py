"""大模型适配层：业务代码只调用 generate_json / generate_text，不直接依赖任何厂商 SDK。

两个后端，按模型名自动路由：
- gemini-*        → Google GenAI 原生 SDK（原生 response_schema、Google 搜索、思考档位）
- 其他（deepseek-*、gpt-* 等）→ OpenAI Chat Completions 兼容协议（DeepSeek 原生兼容）

环境变量：
- DEEPSEEK_API_KEY 或 LLM_API_KEY：OpenAI 兼容后端的 Key；LLM_BASE_URL 默认 https://api.deepseek.com
- GEMINI_API_KEY：Gemini 后端的 Key（不配则 Gemini 模型不可选）
"""
import json
import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Type, TypeVar

from dotenv import load_dotenv
from pydantic import BaseModel, ValidationError

try:
    load_dotenv()
except Exception as e:
    print(f"Warning: Could not load .env file: {e}")

T = TypeVar("T", bound=BaseModel)

OPENAI_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.deepseek.com")
OPENAI_API_KEY = os.getenv("DEEPSEEK_API_KEY") or os.getenv("LLM_API_KEY")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
REQUEST_TIMEOUT = float(os.getenv("LLM_TIMEOUT_SECONDS", "120"))
JSON_MAX_TOKENS = int(os.getenv("LLM_JSON_MAX_TOKENS", "16000"))

PROVIDER_OPENAI = "openai"
PROVIDER_GEMINI = "gemini"

if not OPENAI_API_KEY and not GEMINI_API_KEY:
    print("Warning: neither DEEPSEEK_API_KEY nor GEMINI_API_KEY is set. AI features will fail.")


class LLMError(Exception):
    """模型调用或结果解析失败。"""


@dataclass
class ChatMessage:
    role: str  # 'user' | 'assistant'
    content: str


@dataclass
class TextResult:
    text: str
    citations: List[dict] = field(default_factory=list)  # [{'title':..., 'url':...}]


def provider_for(model: str) -> str:
    return PROVIDER_GEMINI if model.lower().startswith("gemini") else PROVIDER_OPENAI


def configured_providers() -> set:
    """服务端配置了 Key 的后端；用户自带 Key 时不受此限制。"""
    providers = set()
    if OPENAI_API_KEY:
        providers.add(PROVIDER_OPENAI)
    if GEMINI_API_KEY:
        providers.add(PROVIDER_GEMINI)
    return providers


def _schema_instruction(schema: Type[BaseModel]) -> str:
    schema_json = json.dumps(schema.model_json_schema(), ensure_ascii=False)
    return (
        "\n\n**输出格式 (json)**：只输出一个 JSON 对象，不要 Markdown 代码块，不要额外文字。"
        "字段名、类型、必填项和枚举取值必须严格符合下面的 JSON Schema：\n"
        f"{schema_json}"
    )


def _strip_code_fence(text: str) -> str:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    return text.strip()


# ---------------------------------------------------------------------------
# OpenAI 兼容后端（DeepSeek）
# ---------------------------------------------------------------------------

class OpenAICompatBackend:
    def __init__(self):
        self._default = None

    def client(self, user_api_key: Optional[str]):
        from openai import AsyncOpenAI

        if user_api_key:
            return AsyncOpenAI(api_key=user_api_key, base_url=OPENAI_BASE_URL, timeout=REQUEST_TIMEOUT)
        if self._default is None:
            if not OPENAI_API_KEY:
                raise LLMError("服务端未配置 DEEPSEEK_API_KEY。")
            self._default = AsyncOpenAI(api_key=OPENAI_API_KEY, base_url=OPENAI_BASE_URL, timeout=REQUEST_TIMEOUT)
        return self._default

    @staticmethod
    def thinking_body(thinking_level: str) -> dict:
        """minimal → 关闭思考；low → low；medium/high → high；default → 厂商默认。"""
        if thinking_level == "minimal":
            return {"thinking": {"type": "disabled"}}
        if thinking_level == "low":
            return {"thinking": {"type": "enabled"}, "reasoning_effort": "low"}
        if thinking_level in ("medium", "high"):
            return {"thinking": {"type": "enabled"}, "reasoning_effort": "high"}
        return {}

    @staticmethod
    def citations(message) -> List[dict]:
        """DeepSeek 联网引用在 message.annotations（url_citation）里。"""
        raw = message.model_dump() if hasattr(message, "model_dump") else {}
        result, seen = [], set()
        for item in raw.get("annotations") or []:
            if not isinstance(item, dict):
                continue
            cite = item.get("url_citation") or item
            url = cite.get("url")
            if url and url not in seen:
                seen.add(url)
                result.append({"title": cite.get("title") or url, "url": url})
        return result

    async def raw_json(self, *, model, system, prompt, schema, thinking_level, user_api_key, web_search) -> str:
        # DeepSeek 只支持 json_object，且联网搜索时不能开 JSON 模式：Schema 写进提示词，由调用方校验
        extra_body = self.thinking_body(thinking_level)
        kwargs = {
            "model": model,
            "max_tokens": JSON_MAX_TOKENS,
            "messages": [
                {"role": "system", "content": (system or "你是一个严格按要求输出 JSON 的助手。") + _schema_instruction(schema)},
                {"role": "user", "content": prompt},
            ],
        }
        if web_search:
            extra_body["tools"] = [{"type": "deepseek_web_search"}]
        else:
            kwargs["response_format"] = {"type": "json_object"}
        response = await self.client(user_api_key).chat.completions.create(**kwargs, extra_body=extra_body or None)
        return response.choices[0].message.content or ""

    async def text(self, *, model, system, messages, thinking_level, user_api_key, web_search) -> TextResult:
        payload = [{"role": "system", "content": system}] if system else []
        payload += [{"role": m.role, "content": m.content} for m in messages]
        extra_body = self.thinking_body(thinking_level)
        if web_search:
            extra_body["tools"] = [{"type": "deepseek_web_search"}]
        response = await self.client(user_api_key).chat.completions.create(
            model=model, messages=payload, extra_body=extra_body or None
        )
        message = response.choices[0].message
        return TextResult(text=message.content or "", citations=self.citations(message))


# ---------------------------------------------------------------------------
# Gemini 原生后端
# ---------------------------------------------------------------------------

class GeminiBackend:
    def __init__(self):
        self._default = None

    def client(self, user_api_key: Optional[str]):
        from google import genai

        if user_api_key:
            return genai.Client(api_key=user_api_key)
        if self._default is None:
            if not GEMINI_API_KEY:
                raise LLMError("服务端未配置 GEMINI_API_KEY。")
            self._default = genai.Client(api_key=GEMINI_API_KEY)
        return self._default

    @staticmethod
    def thinking_config(thinking_level: str):
        from google.genai import types

        if thinking_level == "default":
            return None
        return types.ThinkingConfig(thinking_level=thinking_level)

    @staticmethod
    def citations(response) -> List[dict]:
        result, seen = [], set()
        for candidate in getattr(response, "candidates", None) or []:
            metadata = getattr(candidate, "grounding_metadata", None)
            for chunk in getattr(metadata, "grounding_chunks", None) or []:
                web = getattr(chunk, "web", None)
                url = getattr(web, "uri", None)
                if url and url not in seen:
                    seen.add(url)
                    result.append({"title": getattr(web, "title", None) or url, "url": url})
        return result

    def _config(self, *, system, thinking_level, web_search, schema=None):
        from google.genai import types

        kwargs = {"thinking_config": self.thinking_config(thinking_level)}
        if system:
            kwargs["system_instruction"] = system
        if web_search:
            kwargs["tools"] = [types.Tool(google_search=types.GoogleSearch())]
        if schema is not None:
            kwargs["response_mime_type"] = "application/json"
            kwargs["response_schema"] = schema
        return types.GenerateContentConfig(**kwargs)

    async def raw_json(self, *, model, system, prompt, schema, thinking_level, user_api_key, web_search) -> str:
        # Gemini 原生 response_schema 强约束，返回文本仍交给调用方统一校验
        response = await self.client(user_api_key).aio.models.generate_content(
            model=model,
            contents=prompt,
            config=self._config(system=system, thinking_level=thinking_level, web_search=web_search, schema=schema),
        )
        return response.text or ""

    async def text(self, *, model, system, messages, thinking_level, user_api_key, web_search) -> TextResult:
        from google.genai import types

        contents = [
            types.Content(role="model" if m.role == "assistant" else "user", parts=[types.Part(text=m.content)])
            for m in messages
        ]
        response = await self.client(user_api_key).aio.models.generate_content(
            model=model,
            contents=contents,
            config=self._config(system=system, thinking_level=thinking_level, web_search=web_search),
        )
        return TextResult(text=response.text or "", citations=self.citations(response))


_BACKENDS: Dict[str, object] = {
    PROVIDER_OPENAI: OpenAICompatBackend(),
    PROVIDER_GEMINI: GeminiBackend(),
}


def _backend(model: str):
    return _BACKENDS[provider_for(model)]


# ---------------------------------------------------------------------------
# 对外接口
# ---------------------------------------------------------------------------

async def generate_json(
    *,
    model: str,
    prompt: str,
    schema: Type[T],
    thinking_level: str = "minimal",
    system: Optional[str] = None,
    user_api_key: Optional[str] = None,
    web_search: bool = False,
    retries: int = 1,
) -> T:
    """结构化输出：返回经 Pydantic 校验的 schema 实例；格式不合格时重试。"""
    backend = _backend(model)
    last_error: Optional[Exception] = None
    for _ in range(retries + 1):
        try:
            content = _strip_code_fence(await backend.raw_json(
                model=model, system=system, prompt=prompt, schema=schema,
                thinking_level=thinking_level, user_api_key=user_api_key, web_search=web_search,
            ))
            if not content:
                raise LLMError("模型返回了空内容")
            return schema.model_validate_json(content)
        except (ValidationError, json.JSONDecodeError) as e:
            last_error = e
            print(f"LLM JSON parse failed ({model}), retrying: {e}")
        except LLMError as e:
            if "空内容" not in str(e):
                raise
            last_error = e
        except Exception as e:  # 网络、鉴权、额度不足等不重试
            raise LLMError(str(e)) from e
    raise LLMError(f"模型输出无法解析为 {schema.__name__}: {last_error}")


async def generate_text(
    *,
    model: str,
    messages: List[ChatMessage],
    thinking_level: str = "minimal",
    system: Optional[str] = None,
    user_api_key: Optional[str] = None,
    web_search: bool = False,
) -> TextResult:
    try:
        return await _backend(model).text(
            model=model, system=system, messages=messages,
            thinking_level=thinking_level, user_api_key=user_api_key, web_search=web_search,
        )
    except LLMError:
        raise
    except Exception as e:
        raise LLMError(str(e)) from e
