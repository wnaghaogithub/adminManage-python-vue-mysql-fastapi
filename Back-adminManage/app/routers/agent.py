"""AI 助手路由：DeepSeek 流式对话 + 会话持久化（MySQL）+ 可选 RAG 知识库增强。

原则：越简单越好。本文件只做三件事——
1. 会话增删改查（存 agent_conversations 表，messages 用 JSON 列存完整历史）；
2. 开启 RAG 时先用最后一条用户消息检索知识库，把命中片段注入 system prompt；
3. 把消息列表转发 DeepSeek，增量以 SSE 事件流式返回。

SSE 事件：sources（引用来源）/ reasoning（思考过程增量）/ chunk（正文增量）/ error。

RAG 降级：检索或向量化异常时 retrieve() 返回空列表，此处照常走普通对话，不中断流式响应。
"""

import json
import logging
import os

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from openai import APIConnectionError, APIStatusError, AsyncOpenAI, OpenAIError
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Admin, AgentConversation
from ..rag import build_context, retrieve
from .auth import get_current_admin

logger = logging.getLogger("app.agent")

router = APIRouter(prefix="/api/agent", tags=["agent"])

# ---------------------- 配置（收敛在本文件，避免污染 app/config.py）----------------------

DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")  # 从环境变量注入，不硬编码
DEEPSEEK_BASE_URL = "https://api.deepseek.com"  # DeepSeek 的 OpenAI 兼容端点
DEEPSEEK_MODEL = "deepseek-chat"

# OpenAI 官方 SDK 客户端：base_url 指向 DeepSeek，复用 openai 的 chat.completions 能力。
# 新版 SDK 构造时要求非空 api_key，未配置 key 时用占位符兜底；真正的空 key 校验在 _deepseek_stream 里做。
client = AsyncOpenAI(api_key=DEEPSEEK_API_KEY or "missing-api-key", base_url=DEEPSEEK_BASE_URL)

_SYSTEM_PROMPT = "你叫涛涛,你的slogn:击掌，碰拳，搂脖。你是后台管理系统内置的 AI 助手，回答专业、简洁、友好，默认使用中文。"


# ---------------------- 工具 ----------------------


def _sse(event: str, data: dict) -> str:
    """把事件打包成 SSE 文本（event/data 两行 + 空行）。"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _to_dict(conv: AgentConversation) -> dict:
    """会话 ORM 对象 -> 前端需要的纯字典。"""
    return {"id": conv.id, "title": conv.title, "messages": conv.messages or []}


class ChatRequest(BaseModel):
    messages: list[dict]  # [{"role": "user", "content": "..."}]
    use_rag: bool = False  # 是否启用知识库增强检索


class ConversationUpdate(BaseModel):
    title: str
    messages: list[dict]


# ---------------------- 会话 CRUD ----------------------


@router.get("/conversations")
def list_conversations(db: Session = Depends(get_db), admin: Admin = Depends(get_current_admin)):
    """会话列表（按最近更新倒序，含完整消息）。"""
    convs = db.query(AgentConversation).order_by(AgentConversation.update_time.desc()).all()
    return [_to_dict(c) for c in convs]


@router.post("/conversations")
def create_conversation(db: Session = Depends(get_db), admin: Admin = Depends(get_current_admin)):
    """新建一个空会话。"""
    conv = AgentConversation(title="新对话", messages=[])
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return _to_dict(conv)


@router.put("/conversations/{conv_id}")
def save_conversation(
    conv_id: int, req: ConversationUpdate, db: Session = Depends(get_db), admin: Admin = Depends(get_current_admin)
):
    """保存会话的标题与完整消息（前端每轮对话结束后调用）。"""
    conv = db.query(AgentConversation).get(conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="会话不存在")
    conv.title = req.title
    conv.messages = req.messages
    db.commit()
    return {"message": "已保存"}


@router.delete("/conversations/{conv_id}")
def delete_conversation(conv_id: int, db: Session = Depends(get_db), admin: Admin = Depends(get_current_admin)):
    """删除会话。"""
    conv = db.query(AgentConversation).get(conv_id)
    if conv:
        db.delete(conv)
        db.commit()
    return {"message": "已删除"}


# ---------------------- RAG 检索 ----------------------


def _last_user_message(messages: list[dict]) -> str:
    """取最后一条用户消息作为检索 query。"""
    for msg in reversed(messages):
        if msg.get("role") == "user" and msg.get("content"):
            return str(msg["content"])
    return ""


async def _build_system_prompt(messages: list[dict]) -> tuple[str, list[dict]]:
    """开启 RAG 时检索知识库，返回（增强后的 system prompt, 引用来源列表）。

    检索失败或未命中时返回（原始 prompt, []），由调用方降级为普通对话。
    """
    query = _last_user_message(messages)
    items = await retrieve(query)
    if not items:
        return _SYSTEM_PROMPT, []

    context = build_context(items)
    prompt = (
        f"{_SYSTEM_PROMPT}\n\n"
        "下面是知识库中检索到的参考资料，请优先依据这些资料回答；"
        "若资料不足以回答该问题，请如实说明资料未覆盖，再给出你的一般性建议。\n\n"
        f"===== 参考资料开始 =====\n{context}\n===== 参考资料结束 ====="
    )
    return prompt, items


# ---------------------- DeepSeek 流式调用 ----------------------


async def _deepseek_stream(messages: list[dict], use_rag: bool = False):
    """异步生成器：用 OpenAI SDK 调用 DeepSeek，逐个产出 SSE 文本（sources / reasoning / chunk / error）。"""
    if not DEEPSEEK_API_KEY:
        yield _sse("error", {"message": "未配置 DEEPSEEK_API_KEY，请设置环境变量后重启服务。"})
        return

    system_prompt = _SYSTEM_PROMPT
    if use_rag:
        try:
            system_prompt, sources = await _build_system_prompt(messages)
            # 检索完成后先推送引用来源，前端据此在回答下方渲染引用卡片
            yield _sse("sources", {"items": sources})
        except Exception as exc:  # noqa: BLE001 - 检索异常降级为普通对话
            logger.warning("RAG 检索异常，降级为普通对话：%s", exc)

    try:
        stream = await client.chat.completions.create(
            model=DEEPSEEK_MODEL,
            messages=[{"role": "system", "content": system_prompt}, *messages],
            stream=True,
            extra_body={"thinking": {"type": "enabled"}},  # 打开思考模式（reasoning_effort 非 DeepSeek 参数，已移除）
        )
        async for chunk in stream:
            for choice in chunk.choices or []:
                delta = choice.delta
                # 思考内容与正文是两个字段：先流 reasoning_content，再流 content
                reasoning = getattr(delta, "reasoning_content", None)
                if reasoning:
                    yield _sse("reasoning", {"delta": reasoning})
                content = getattr(delta, "content", None)
                if content:
                    yield _sse("chunk", {"delta": content})
    except APIConnectionError:
        yield _sse("error", {"message": "无法连接模型服务，请检查网络后重试。"})
    except APIStatusError as e:
        yield _sse("error", {"message": f"模型服务异常（{e.status_code}），请稍后重试。"})
    except OpenAIError:
        yield _sse("error", {"message": "模型返回错误，请稍后重试。"})


# ---------------------- 路由 ----------------------


@router.post("/chat")
async def chat(req: ChatRequest, admin: Admin = Depends(get_current_admin)):
    """流式对话：SSE 返回 sources（引用来源）/ reasoning / chunk / error。

    use_rag 为 true 时先检索知识库并把命中片段注入 system prompt。
    """

    return StreamingResponse(
        _deepseek_stream(req.messages, req.use_rag),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
