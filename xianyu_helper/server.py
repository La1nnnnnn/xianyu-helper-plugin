"""FastAPI 服务：OpenAI 兼容的 /v1/chat/completions + 健康检查 + 决策查询。"""

from __future__ import annotations

import hmac
import time
import uuid
from typing import Any, Optional

from fastapi import FastAPI, Header, HTTPException
from loguru import logger
from pydantic import BaseModel, ConfigDict

from . import __version__
from .config import AppConfig, load_config
from .pipeline import Decision, Pipeline


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="allow")

    role: str = "user"
    content: Any = ""


class ChatCompletionRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str = ""
    messages: list[ChatMessage] = []
    max_tokens: Optional[int] = None
    temperature: Optional[float] = None
    stream: Optional[bool] = None


def _completion_response(model: str, content: str) -> dict:
    return {
        "id": "chatcmpl-" + uuid.uuid4().hex[:24],
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model or "xianyu-guard",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }


def create_app(cfg: Optional[AppConfig] = None, pipeline: Optional[Pipeline] = None) -> FastAPI:
    cfg = cfg or load_config()
    pipe = pipeline or Pipeline(cfg)
    app = FastAPI(title="xianyu助手插件", version=__version__)
    app.state.cfg = cfg
    app.state.pipeline = pipe

    def check_auth(authorization: Optional[str]) -> None:
        token = (cfg.server.auth_token or "").strip()
        if not token:
            return
        expected = "Bearer " + token
        if not authorization or not hmac.compare_digest(authorization.strip(), expected):
            raise HTTPException(status_code=401, detail="invalid api key")

    @app.get("/health")
    def health() -> dict:
        return {
            "status": "ok",
            "version": __version__,
            "llm_configured": bool(pipe.llm.available()),
            "model": cfg.llm.model,
        }

    @app.get("/v1/models")
    def models(authorization: Optional[str] = Header(default=None)) -> dict:
        check_auth(authorization)
        return {"object": "list", "data": [{"id": "xianyu-guard", "object": "model", "owned_by": "local"}]}

    @app.post("/v1/chat/completions")
    def chat_completions(req: ChatCompletionRequest, authorization: Optional[str] = Header(default=None)) -> dict:
        check_auth(authorization)
        if req.stream is True:
            raise HTTPException(
                status_code=400,
                detail="stream=true is not supported: xianyu助手插件 only returns non-streaming chat.completion responses",
            )
        messages = [m.model_dump() for m in req.messages]
        try:
            dec = pipe.handle_chat(messages)
        except Exception as exc:  # 最后一道保险：任何意外都返回兜底话术，不让 super-butler 重试 / 空回
            logger.exception("处理对话异常: {}", exc)
            dec = Decision(
                text=cfg.fallback.general[: max(20, cfg.super_butler_compat.max_chars)],
                capability="general",
                action="fallback",
                reason="unhandled:%s" % type(exc).__name__,
            )
        return _completion_response(cfg.llm.model or req.model, dec.text)

    @app.get("/decisions")
    def decisions(limit: int = 20, authorization: Optional[str] = Header(default=None)) -> dict:
        check_auth(authorization)
        return {"items": pipe.state.recent_decisions(max(1, min(int(limit or 20), 200)))}

    return app
