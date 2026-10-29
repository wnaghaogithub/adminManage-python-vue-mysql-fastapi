"""AI 助手路由（LangChain 版）：与 app/routers/agent.py 功能完全一致，两套助手并行存在。

与现有版（OpenAI 原生 SDK）的唯一区别在「模型调用层」：
    现有版：AsyncOpenAI(base_url=DeepSeek) -> chat.completions.create(stream=True)
    本版本：LangChain init_chat_model("deepseek:...") -> ChatDeepSeek.astream() 流式迭代

其余逻辑（SSE 事件契约 / RAG 检索 / 会话持久化）与现有版保持一致：
1. 会话增删改查（共用 agent_conversations 表，两套助手共享同一份会话历史）；
2. 开启 RAG 时先用最后一条用户消息检索知识库，把命中片段注入 system prompt；
3. SSE 流式返回四类事件：sources（引用来源）/ reasoning（思考过程）/ chunk（正文）/ error。

本文件额外新增 POST /title 自动命名端点，完整接入菜鸟教程三个章节的全部参数与场景，
每个参数都有注释说明（对照学习文档逐条标注「教程知识点」）：
1.《LangChain 结构化输出》      https://www.runoob.com/langchain/langchain-structured-output.html
   —— response_format（Agent 级）/ with_structured_output（模型级）/ 多字段与嵌套 Schema
2.《LangChain 输出策略》        https://www.runoob.com/langchain/langchain-structured-output-strategies.html
   —— ToolStrategy / ProviderStrategy / AutoStrategy / handle_errors / schema
3.《LangChain Middleware API》  https://www.runoob.com/langchain/langchain-middleware.html
   —— AgentMiddleware 钩子（before/after_model、wrap_model_call 等）

/chat 对话链路同样按教程「Agent 开发配置」系列章节逐条落地（搜索「教程」关键字即可定位）：
4.《LangChain 消息类型》   —— HumanMessage / AIMessage / SystemMessage / ToolMessage 四种核心消息
5.《LangChain @tool》      —— @tool 装饰器把普通函数变成模型可调用的工具
6.《LangChain 工具函数性》 —— 函数名/docstring/类型注解自动提取为工具 Schema
7.《LangChain create_agent》—— create_agent(model/tools/middleware) 创建带工具的 Agent
8.《LangChain Agent 工具调用》—— agent.astream(stream_mode="messages") 流式观察工具调用
9.《LangChain 提示词》     —— ChatPromptTemplate 提示词模板（RAG 增强提示词用它渲染）
10.《LangChain AgentState》/《对话记忆》 —— state_schema / use_checkpointer 双记忆模式对照
   （默认：前端全量传历史；开启 use_checkpointer：InMemorySaver 检查点 + thread_id 增量对话）
"""

import json
import logging
import os
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, after_model, before_model, wrap_tool_call
from langchain.agents.structured_output import ProviderStrategy, ToolStrategy
from langchain.chat_models import init_chat_model
from langchain.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage, ToolMessage
from langchain_core.prompts import ChatPromptTemplate
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command, interrupt
from openai import APIConnectionError, APIStatusError, OpenAIError
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..agent_tools import CHAT_TOOLS as _CHAT_TOOLS, DASHBOARD_METRICS, query_dashboard_metric
from ..database import get_db
from ..models import Admin, AgentConversation
from ..rag import build_context, retrieve
from .auth import get_current_admin

logger = logging.getLogger("app.agent_langchain")

router = APIRouter(prefix="/api/agent-langchain", tags=["agent-langchain"])

# ---------------------- 配置（与现有版 agent.py 完全一致）----------------------

DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")
DEEPSEEK_BASE_URL = "https://api.deepseek.com"  # DeepSeek 的 OpenAI 兼容端点
DEEPSEEK_MODEL = "deepseek-chat"

_SYSTEM_PROMPT = (
    "你叫涛涛,你的slogn:击掌，碰拳，搂脖。你是后台管理系统内置的 AI 助手，回答专业、简洁、友好，默认使用中文。\n"
    "【强制规则】当用户询问「系统里有多少用户/文章/管理员/会话」「数据统计」「运营概况」"
    "「最新业务数据」等业务统计类问题时，"
    "必须每次实时调用 get_dashboard_stats 工具查询最新数据，禁止仅依据历史对话中的旧 ToolMessage 回答。"
    "（业务数据随时变化，对话记忆里缓存的结果可能已过期——务必重新调用工具。）"
)

# ---------------------- LangChain 模型接入（教程知识点：init_chat_model）----------------------
#
# init_chat_model("提供商:模型名") 是 LangChain 推荐的统一模型入口（教程写法）：
#     init_chat_model("deepseek:deepseek-chat", temperature=0)
# "deepseek:" 前缀会路由到 langchain-deepseek 包的 ChatDeepSeek 类，
# 等价于：from langchain_deepseek import ChatDeepSeek; ChatDeepSeek(model="deepseek-chat", ...)
#
# 聊天模型：不设 temperature（与现有版行为一致），extra_body 打开思考模式。
chat_model = init_chat_model(
    DEEPSEEK_MODEL,
    model_provider="deepseek",  # 等价于 "deepseek:deepseek-chat" 的另一种写法
    api_key=DEEPSEEK_API_KEY or "missing-api-key",  # 未配 key 时占位兜底，真正校验在流式函数里
    api_base=DEEPSEEK_BASE_URL,
    extra_body={"thinking": {"type": "enabled"}},  # 与现有版一致：打开 DeepSeek 思考模式
)

# 标题模型：教程知识点——结构化输出场景建议 temperature=0（低温度让输出更稳定、更可控）。
_title_model = init_chat_model(
    DEEPSEEK_MODEL,
    model_provider="deepseek",
    api_key=DEEPSEEK_API_KEY or "missing-api-key",
    api_base=DEEPSEEK_BASE_URL,
    temperature=0,
)


# ---------------------- 工具（教程《@tool》《工具函数性》《Agent 工具调用》章节落地）----------------------
#
# 所有 @tool 工具函数集中定义在 app/agent_tools.py（工具类函数统一放一起，便于维护）：
#   一、纯计算型     ：get_current_time（查时间）/ calculator（加法）
#   二、业务集成型   ：get_dashboard_stats（连 MySQL 查用户/文章/管理员/会话统计）
#   三、带参数默认值 ：generate_password（安全随机密码，长度与符号可配）
# 教程知识点（@tool 自动提取三样东西）与各工具的设计注释见 agent_tools.py 源码。
# 后续新增工具：在 agent_tools.py 里加 @tool 函数并注册进 CHAT_TOOLS 即可，本文件无需改动。
# 工具的返回值会被 LangChain 自动包装成 ToolMessage 塞回对话（见 _to_lc_message 的说明）。


def _sse(event: str, data: dict) -> str:
    """把事件打包成 SSE 文本（event/data 两行 + 空行）。

    与现有版逐字节一致，保证前端 SSE 解析器（chatStream）不用改一行就能复用。
    """
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _to_dict(conv: AgentConversation) -> dict:
    """会话 ORM 对象 -> 前端需要的纯字典。"""
    return {"id": conv.id, "title": conv.title, "messages": conv.messages or []}


def _to_lc_message(m: dict):
    """OpenAI 风格 {role, content} 字典 -> LangChain 消息对象（教程《消息类型》章节落地）。

    LangChain 的模型接口（astream / invoke）接收的是消息对象序列，
    而不是 OpenAI 的裸字典，这是两套框架最直观的差异点。

    教程「四种核心消息类型」对照表（role -> LangChain 消息类）：
    ┌───────────────┬──────┬────────────────────────────────┬──────────────────────┐
    │ 类型          │ 角色 │ 用途                           │ 典型内容             │
    ├───────────────┼──────┼────────────────────────────────┼──────────────────────┤
    │ HumanMessage  │ 用户 │ 用户发送的消息（最常用）       │ "今天天气怎么样？"   │
    │ AIMessage     │ AI   │ 模型的回复，可能含 tool_calls  │ "今天天气晴朗 25 度" │
    │ SystemMessage │ 系统 │ 设定 AI 的角色/行为规则        │ "你是一个天气助手"   │
    │ ToolMessage   │ 工具 │ 工具执行后返回给模型的结果     │ "晴，25度，湿度60%"  │
    └───────────────┴──────┴────────────────────────────────┴──────────────────────┘

    教程：HumanMessage 的三种构造方式（等价，本项目用第 1 种）：
        msg = HumanMessage(content="你好")              # 方式1：直接传 content 字符串
        msg = HumanMessage(("user", "你好"))            # 方式2：(role, content) 元组
        msg = HumanMessage(role="user", content="你好") # 方式3：关键字参数

    ToolMessage 知识点：本项目不需要手动构造——Agent 帮我们做了。当模型发起工具调用时，
    create_agent 会自动执行 @tool 函数并把返回值包装成 ToolMessage(role="tool")
    追加到消息历史，模型再基于它生成最终回答（完整流程见 _chat_agent 处的注释）。
    """
    if m.get("role") == "user":
        return HumanMessage(content=str(m.get("content", "")))
    if m.get("role") == "system":
        return SystemMessage(content=str(m.get("content", "")))
    return AIMessage(content=str(m.get("content", "")))  # assistant 及其他角色


class ChatRequest(BaseModel):
    messages: list[dict]  # [{"role": "user", "content": "..."}]
    use_rag: bool = False  # 是否启用知识库增强检索
    # 教程《对话记忆》知识点：use_checkpointer 开启后走「检查点记忆模式」——
    # 后端用 InMemorySaver 记住 thread_id 的历史，前端只需发最新一条 user 消息（增量）；
    # 默认关闭 = 「全量历史模式」，前端把完整 messages 每次都传过来（与现有版一致）。
    use_checkpointer: bool = False
    # thread_id 来源：直接复用会话 id（与 agent_conversations 表的记录天然对齐）。
    # use_checkpointer=true 时必填，缺失时 /chat 以 error 事件拒绝。
    conversation_id: int | None = None


class ConversationUpdate(BaseModel):
    title: str
    messages: list[dict]


# ---------------------- 会话 CRUD（与现有版共用 agent_conversations 表）----------------------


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
async def delete_conversation(conv_id: int, db: Session = Depends(get_db), admin: Admin = Depends(get_current_admin)):
    """删除会话：MySQL 记录 + checkpointer 记忆一起清，避免脏记忆。

    教程《对话记忆》知识点：checkpointer 的记忆按 thread_id 独立保存，不会随
    agent_conversations 表的记录删除而消失——若不调用 adelete_thread，重建同 id
    的会话后旧记忆仍在（表现为「新会话却记得以前的对话」）。清理失败只记日志
    不阻断删除（记忆是内存态，重启也会自然清空，无需强一致）。
    """
    conv = db.query(AgentConversation).get(conv_id)
    if conv:
        db.delete(conv)
        db.commit()
    try:
        await _memory_checkpointer.adelete_thread(str(conv_id))
        logger.info("[对话Agent] 已清理会话 %s 的 checkpointer 记忆", conv_id)
    except Exception as exc:  # noqa: BLE001 - 记忆清理失败不影响会话删除
        logger.warning("清理会话 %s 的 checkpointer 记忆失败：%s", conv_id, exc)
    return {"message": "已删除"}


# ---------------------- RAG 检索（直接复用 app/rag.py，逻辑与现有版一致）----------------------


def _last_user_message(messages: list[dict]) -> str:
    """取最后一条用户消息作为检索 query。"""
    for msg in reversed(messages):
        if msg.get("role") == "user" and msg.get("content"):
            return str(msg["content"])
    return ""


# 教程《提示词》章节知识点：ChatPromptTemplate 提示词模板——
# 模板里用 {变量} 占位，调用 .format(...) 填充，把「提示词结构」和「动态内容」分离。
# 除 from_template 外还有更常用的 from_messages 多消息模板写法（见注释）：
#   prompt = ChatPromptTemplate.from_messages([
#       ("system", "你是{role}"),           # system 消息模板
#       ("human", "{question}"),            # human 消息模板
#       ("placeholder", "{history}"),       # 历史消息占位（插入消息列表）
#   ])
#   messages = prompt.invoke({"role": "天气助手", "question": "明天冷吗"}).to_messages()
_RAG_PROMPT_TEMPLATE = ChatPromptTemplate.from_template(
    "{system_prompt}\n\n"
    "下面是知识库中检索到的参考资料，请优先依据这些资料回答；"
    "若资料不足以回答该问题，请如实说明资料未覆盖，再给出你的一般性建议。\n\n"
    "===== 参考资料开始 =====\n{context}\n===== 参考资料结束 ====="
)

# 教程《提示词》知识点延伸：checkpointer 模式下 RAG 参考资料不能拼进 SystemMessage
# （每轮的 SystemMessage 会随 add_messages 写进检查点、逐轮累积重复），改为拼进
# 本轮用户消息——HumanMessage 本来就要进检查点，天然无累积问题。
# 这是「固定记忆 + 动态上下文」组合的常用写法。
_RAG_USER_TEMPLATE = ChatPromptTemplate.from_template(
    "下面是知识库中检索到的参考资料，请优先依据这些资料回答；"
    "若资料不足以回答该问题，请如实说明资料未覆盖，再给出你的一般性建议。\n\n"
    "===== 参考资料开始 =====\n{context}\n===== 参考资料结束 =====\n\n"
    "我的问题：{question}"
)


async def _retrieve_rag(messages: list[dict]) -> tuple[str, list[dict]]:
    """检索知识库，返回（拼接后的参考资料文本, 引用来源列表）。

    未命中或无有效 query 时返回（"", []），由调用方降级为普通对话。
    两种记忆模式共享这一份检索逻辑（普通模式拼 SystemMessage，checkpointer 模式拼用户消息）。
    """
    query = _last_user_message(messages)
    items = await retrieve(query)
    if not items:
        return "", []
    return build_context(items), items


# ---------------------- 对话 Agent（教程《create_agent》《Agent 工具调用》《AgentState》《对话记忆》落地）----------------------


class ChatAgentMiddleware(AgentMiddleware):
    """对话 Agent 的观测/拦截中间件（教程《中间件》《模型调用拦截》《工具调用拦截》落地）。

    与 TitleMetricsMiddleware 的区别：这里同时演示了三个钩子——
      before_model   每次模型调用前（能拿到完整 state，可注入上下文/改状态）
      after_model    每次模型调用后（可校验模型输出、记录指标）
      wrap_tool_call 拦截每次工具执行（可做权限校验、参数改写、结果包装），
                     handler(request) 继续执行原工具，不调 handler 就是「拦截拒绝」。

    教程踩坑：早期用 @before_model/@after_model/@wrap_tool_call 装饰器写在类方法里，
    但 LangChain 1.x 的 wrap_tool_call 装饰器设计是给独立函数用的——挂在类方法上会
    「装饰方法体但不会替换父类 wrap_tool_call 钩子」，导致逻辑根本没被调用。
    正确写法：直接按父类签名定义同名方法（before_model / after_model / wrap_tool_call），
    不加装饰器；before_model / after_model 走 @before_model / @after_model 装饰器没事，
    因为父类同名方法本身就是钩子（装饰器是冗余但无害）。
    """

    @before_model
    def log_before_model(self, state, runtime):
        msgs = state.get("messages", []) if hasattr(state, "get") else getattr(state, "messages", [])
        logger.info("[对话Agent] 模型调用前，消息数=%d", len(msgs))
        return None  # 返回 dict 可往 state 里注入字段（教程：before_model 注入上下文）

    @after_model
    def log_after_model(self, state, runtime):
        msgs = state.get("messages", []) if hasattr(state, "get") else getattr(state, "messages", [])
        logger.info("[对话Agent] 模型调用后，消息数=%d", len(msgs))
        return None

    # 拦截工具调用：直接以父类同名方法定义（不加装饰器），否则父类空方法会覆盖我们的逻辑。
    # 教程踩坑：astream() 是异步上下文，必须实现 awrap_tool_call（async 版本），否则报 NotImplementedError。
    async def awrap_tool_call(self, request, handler):
        logger.info("[对话Agent] 工具调用被拦截：name=%s args=%s", request.tool_call.get("name"), request.tool_call.get("args"))
        result = await handler(request)  # 继续执行原工具；不调用 handler 则相当于拒绝本次工具调用
        logger.info("[对话Agent] 工具执行完成：%s", request.tool_call.get("name"))
        return result


# ---------------------- HITL：人工介入（教程《Middleware API / wrap_tool_call / 工具调用拦截》落地）----------------------
#
# 场景：get_dashboard_stats 是查询真实业务数据的工具。直接执行存在风险，
# 通过 LangGraph 的 interrupt() 实现「调用前人工授权」——
#   1. 模型发起工具调用 → 中间件拦截 → interrupt({...}) 暂停执行；
#   2. LangGraph 把暂停点写进 checkpointer（InMemorySaver），返回 interrupt 信息；
#   3. 后端流式函数识别到 interrupt，发送 SSE `interrupt` 事件给前端；
#   4. 前端渲染授权表单（密码 + 指标选择），提交到 /chat/resume 端点；
#   5. 后端用 Command(resume={password, metric}) 继续执行 → 本中间件拿到 answer，
#      校验密码后调用 query_dashboard_metric 查询指定指标，返回 ToolMessage；
#   6. 模型基于 ToolMessage 生成最终回答，流式推送给前端。
#
# 教程《Middleware API / 工具调用拦截》核心知识点：
#   wrap_tool_call 接收 (request: ToolCallRequest, handler) 两参数：
#     - request.tool_call : {name, args, id}，模型输出的工具调用描述
#     - handler(request) : 继续执行工具节点，返回 ToolMessage
#     - 直接返回 ToolMessage 而不调 handler = 「拦截 + 自定义结果」（本中间件用这种）
#
# 为什么只挂在 _memory_agent 上（checkpointer 模式）：
#   interrupt() 的本质是「把图执行状态挂起到检查点」——必须配合 checkpointer 才能暂停/恢复。
#   _chat_agent（全量历史模式）没配 checkpointer，挂上 interrupt 会立刻报错。
#   因此：用户必须开启「对话记忆」开关（use_checkpointer=true）才能体验 HITL 授权流程，
#   这也是 checkpointer 学习价值之一——它不只是「自动记历史」，更是「承载可暂停的状态机」。

# 教程配置：HITL 授权所需密码（演示用硬编码，生产应改为从环境变量读，或对接企业 SSO）
_HITL_DB_PASSWORD = "root1234567"


class DashboardAuthMiddleware(AgentMiddleware):
    """get_dashboard_stats 的人工授权中间件：两步交互式 interrupt——先输入密码，再选指标。

    hitl_enabled 参数决定行为（构造时显式指定，不用异常探测）：
      True  （挂 _memory_agent，有 checkpointer）：正常走 interrupt() 人工授权流程
      False （挂 _chat_agent，无 checkpointer）  ：直接返回提示 ToolMessage，
              让模型告知用户「请开启对话记忆」，绝不调用 interrupt。
    """

    def __init__(self, hitl_enabled: bool = True):
        super().__init__()
        self.hitl_enabled = hitl_enabled

    # 教程踩坑三连：
    # 1. 不要用 @wrap_tool_call 装饰器写在类方法里——那是给独立函数用的。
    # 2. 类内必须直接以父类同名方法签名定义（self, request, handler），才会真正替换钩子。
    # 3. astream() 是异步上下文，必须实现 awrap_tool_call（async 版本），否则报 NotImplementedError。
    # 4. （新踩坑）绝不能用 try/except Exception 包 interrupt()——LangGraph 靠抛
    #    GraphInterrupt 异常（继承自 Exception）来暂停图执行，宽泛的 except 会把
    #    暂停信号当错误吞掉，导致有 checkpointer 也永远走不到授权流程。
    async def awrap_tool_call(self, request, handler):
        # 教程知识点：只拦截目标工具，其他工具照常执行——handler(request) 即「放行」
        if request.tool_call.get("name") != "get_dashboard_stats":
            return await handler(request)
        tool_call_id = request.tool_call.get("id")

        # 无 checkpointer 的全量历史模式：interrupt() 无法暂停图，直接提示用户开记忆
        if not self.hitl_enabled:
            return ToolMessage(
                content="查询系统业务统计需要开启「对话记忆」模式才能进行人工授权验证，请开启对话记忆开关后重新提问。",
                tool_call_id=tool_call_id,
            )

        # 教程《interrupt()》知识点：
        # interrupt(value) 是 LangGraph 提供的「图级暂停」API——调用后图在当前位置暂停，
        # value 透传给调用方（前端），调用方通过 Command(resume=<value>) 恢复执行，
        # interrupt() 返回的就是 resume 的值。每次 interrupt 对应一次前端问答，
        # 因此支持「分步问答」：在一个 wrap_tool_call 内串行调多次 interrupt，
        # 每次前端响应后就推进到下一阶段。

        # 第一步：要求输入数据库连接密码（仿 CodeBuddy 交互式问答，密码输入框嵌在对话流中）
        pw_answer = interrupt({
            "type": "input_password",
            "message": "查询系统业务统计需要验证数据库连接密码，请在下方输入密码",
            "placeholder": "数据库连接密码",
            "hint": "密码错误将无法继续查询（演示密码：root1234567）",
        })
        password = pw_answer.get("password") if isinstance(pw_answer, dict) else None
        # 校验流程：密码错误直接返回 ToolMessage（模型会基于此回复用户「密码错误」）
        if password != _HITL_DB_PASSWORD:
            logger.warning("[HITL] dashboard_auth 密码错误：answer=%s", pw_answer)
            return ToolMessage(
                content="数据库密码错误",
                tool_call_id=tool_call_id,
            )

        # 第二步：要求选择要查询的指标（密码通过后再让用户选——多选，最多 4 个）
        metric_answer = interrupt({
            "type": "select_metrics",
            "message": "密码正确，请勾选要查询的指标（可多选）",
            "options": [{"key": k, "label": v[1]} for k, v in DASHBOARD_METRICS.items()],
        })
        # 兼容两种提交形式：{metrics: ["user_count","article_count"]} 或直接单值/列表
        raw = (
            metric_answer.get("metrics")
            if isinstance(metric_answer, dict)
            else metric_answer
        )
        if isinstance(raw, str):
            metrics = [raw]
        elif isinstance(raw, list):
            metrics = raw
        else:
            metrics = []
        # 仅保留合法 key（防前端乱传），并按 DASHBOARD_METRICS 顺序输出，方便模型阅读
        valid = [m for m in DASHBOARD_METRICS.keys() if m in metrics]
        if not valid:
            logger.warning("[HITL] dashboard_auth 未选择任何指标：answer=%s", metric_answer)
            return ToolMessage(
                content="未选择任何指标，无法查询。",
                tool_call_id=tool_call_id,
            )
        # 用显式多行 + 编号 + 结尾指令三件套，避免模型只挑用户问的那一项回——
        # 之前单行「；」拼接时，模型面对「系统里有多少用户」这种问句会把其它指标丢
        parts = [query_dashboard_metric(m) for m in valid]
        body = "\n".join(f"{i + 1}. {p}" for i, p in enumerate(parts))
        result = (
            f"用户已授权查询以下 {len(parts)} 项指标：\n{body}\n\n"
            f"请在回复中向用户**逐项列出**以上每一项的具体数值，不要省略任何一项。"
        )
        logger.info("[HITL] dashboard_auth 通过，metrics=%s result=%s", valid, result)
        return ToolMessage(content=result, tool_call_id=tool_call_id)


# 教程《AgentState》知识点：Agent 的状态结构。默认 state_schema 只有 messages
# （对话历史）和 structured_response（结构化输出结果）两个字段，想加自定义字段
# （如用户画像、多轮间的草稿）时用 TypedDict 定义后传给 create_agent(state_schema=...)：
#
#   from typing import Annotated, TypedDict
#   from langgraph.graph.message import add_messages
#
#   class MyAgentState(TypedDict):
#       messages: Annotated[list, add_messages]  # add_messages：新消息追加而非覆盖
#       user_profile: str                        # 自定义字段示例
#
# 本项目业务里对话历史由 MySQL 持久化（agent_conversations 表），无需自定义状态字段。


# 教程《对话记忆》知识点（本项目已落地，与上面的「全量历史模式」形成对照）：
# checkpointer 检查点器——Agent 自动记住同一 thread_id 的历史，前端下一轮只发新消息
# 即可，无需重复传历史。三个关键要素（见下方 _memory_agent 的创建）：
#   1. checkpointer=InMemorySaver() —— 检查点器实例（教学用内存版）
#   2. config={"configurable": {"thread_id": 会话ID}} —— 调用时区分「哪个对话」的记忆
#   3. 输入只传最新一条 HumanMessage —— 历史由检查点自动带出（传全量会叠加重复）
#
# 教程《跨会话存储》延伸：InMemorySaver 纯内存、重启即失（thread 无记忆时行为=重新
# 开始，不会报错）；生产要跨重启/跨进程持久化可换 SqliteSaver / PostgresSaver，
# 或用 store 参数存跨会话的长期记忆（如用户画像）。
#
# 与全量历史模式的取舍（对照学习重点）：
#   全量历史模式（默认）：后端无状态、历史 MySQL 持久化（重启不丢、两套助手共享）、
#                        但前端每次传输 O(历史)；
#   checkpointer 模式：前端只传增量 O(1)、记忆由框架管理，但服务端有状态
#                        （InMemorySaver 重启失忆）、普通版 agent.py 看不到这份记忆。


# 对话 Agent（全量历史模式）：模块级创建一次，所有请求复用（create_agent 只是构图，开销很小）。
# 教程知识点：create_agent(model, tools, middleware) 三件套——
#   model     ：绑定了工具的对话模型（chat_model，DeepSeek 思考模式已开启）
#   tools     ：@tool 工具列表（模型按 docstring 描述自主决定何时调用）
#   middleware：ChatAgentMiddleware（观测模型调用 + 拦截工具调用）
# 注意：这里故意不传 system_prompt——因为 RAG 场景的 system prompt 是动态的，
# 改为在 _langchain_stream 里把 SystemMessage 放进输入消息（两种写法等价）。
_chat_agent = create_agent(
    model=chat_model,
    tools=_CHAT_TOOLS,
    # DashboardAuthMiddleware 同样挂载，但 hitl_enabled=False：无 checkpointer 时
    # 中间件直接返回「请开启对话记忆」提示 ToolMessage，不调 interrupt、不崩溃、不泄露数据。
    middleware=[ChatAgentMiddleware(), DashboardAuthMiddleware(hitl_enabled=False)],
)

# checkpointer 单独持有实例：删会话时要通过它清理对应 thread 的记忆（adelete_thread）。
_memory_checkpointer = InMemorySaver()

# 对话 Agent（checkpointer 记忆模式）：与 _chat_agent 的唯一差异是多了两个参数——
#   checkpointer  ：InMemorySaver 检查点器，按 thread_id 自动保存/恢复对话历史
#   system_prompt ：静态系统提示词。checkpointer 模式下不能每轮往输入里塞
#                   SystemMessage（会随检查点逐轮累积重复），改由 create_agent
#                   固定注入（教程写法）。代价是 system prompt 不能再逐轮动态变化，
#                   RAG 参考资料因此改拼进用户消息（见 _RAG_USER_TEMPLATE）。
_memory_agent = create_agent(
    model=chat_model,
    tools=_CHAT_TOOLS,
    # 教程《Middleware API》：多个中间件按注册顺序串成拦截链——
    # ChatAgentMiddleware 先做观测日志（pass-through），DashboardAuthMiddleware 再做 HITL 授权。
    # 顺序很重要：把 DashboardAuthMiddleware 放后面意味着「其他工具先被 ChatAgentMiddleware 记账」
    # 再到 DashboardAuthMiddleware 判断是否需要授权。
    middleware=[ChatAgentMiddleware(), DashboardAuthMiddleware()],
    system_prompt=_SYSTEM_PROMPT,
    checkpointer=_memory_checkpointer,
)


# ---------------------- LangChain 流式调用（对应现有版的 _deepseek_stream）----------------------


async def _langchain_stream(
    messages: list[dict],
    use_rag: bool = False,
    use_checkpointer: bool = False,
    conversation_id: int | None = None,
):
    """异步生成器：用 LangChain Agent 流式对话（教程《Agent 工具调用》《流式输出》《对话记忆》落地）。

    与现有版的差异只在模型调用方式（OpenAI SDK -> LangChain Agent），
    SSE 事件契约完全一致：sources / reasoning / chunk / error。

    两种记忆模式（教程《对话记忆》对照落地，由 use_checkpointer 切换）：
      1. 全量历史模式（默认）：前端每次传完整 messages，后端转成
         [SystemMessage, HumanMessage, AIMessage, ...] 全量喂给 _chat_agent；
      2. checkpointer 记忆模式：只把最新一条用户消息发给 _memory_agent，
         历史由 InMemorySaver 按 thread_id（= conversation_id）自动带出。

    两种流式写法对比（教程知识点）：
      1. chat_model.astream(messages)          —— 纯模型流式，无工具/Agent 能力
      2. agent.astream(input, stream_mode="messages") —— Agent 流式（本项目用这种）：
         每次产出 (消息增量, 元数据) 二元组；模型发起工具调用时，Agent 会自动
         执行工具并把 ToolMessage 塞回对话，再触发下一轮模型调用，全程无需手动干预。
    """
    if not DEEPSEEK_API_KEY:
        yield _sse("error", {"message": "未配置 DEEPSEEK_API_KEY，请设置环境变量后重启服务。"})
        return

    # checkpointer 模式必须知道「记忆挂在哪个会话上」（thread_id = 会话 id）
    if use_checkpointer and not conversation_id:
        yield _sse("error", {"message": "开启对话记忆（checkpointer）时必须传 conversation_id。"})
        return

    rag_context = ""  # 本轮 RAG 检索到的参考资料文本（两种模式共用，未命中为空串）
    if use_rag:
        try:
            rag_context, sources = await _retrieve_rag(messages)
            # 检索完成后先推送引用来源，前端据此在回答下方渲染引用卡片
            yield _sse("sources", {"items": sources})
        except Exception as exc:  # noqa: BLE001 - 检索异常降级为普通对话
            logger.warning("RAG 检索异常，降级为普通对话：%s", exc)

    try:
        if use_checkpointer:
            # ---------- 教程《对话记忆》分支：只发增量消息，历史由检查点带出 ----------
            question = _last_user_message(messages)
            if not question:
                yield _sse("error", {"message": "没有可发送的用户消息。"})
                return
            # RAG 参考资料拼进用户消息（不能拼 SystemMessage——会随检查点逐轮累积，
            # 见 _RAG_USER_TEMPLATE 处的注释）：
            content = (
                _RAG_USER_TEMPLATE.format(context=rag_context, question=question)
                if rag_context
                else question
            )
            lc_messages = [HumanMessage(content=content)]
            logger.info(
                "[对话Agent] checkpointer 模式 thread_id=%s 本轮增量=%d 字",
                conversation_id,
                len(content),
            )
            # 教程《流式输出》：stream_mode 传列表可同时订阅多种流——本项目用 ["messages", "updates"]：
            #   messages：模型的 token 增量（AIMessageChunk）
            #   updates ：图执行节点的状态更新——HITL 的 interrupt() 会在此通道产出 __interrupt__ 键
            agent_stream = _memory_agent.astream(
                {"messages": lc_messages},
                config={"configurable": {"thread_id": str(conversation_id)}},
                stream_mode=["messages", "updates"],
            )
        else:
            # ---------- 全量历史模式（与现有版行为一致）----------
            system_prompt = _SYSTEM_PROMPT
            if rag_context:
                # 教程知识点：命中资料后用 ChatPromptTemplate 渲染最终提示词
                system_prompt = _RAG_PROMPT_TEMPLATE.format(
                    system_prompt=_SYSTEM_PROMPT, context=rag_context
                )
            # 现有版传 [{"role": "system", ...}, *messages] 裸字典；
            # LangChain 版要转成消息对象序列：SystemMessage + HumanMessage/AIMessage
            lc_messages = [SystemMessage(content=system_prompt)] + [_to_lc_message(m) for m in messages]
            # 全量历史模式没挂 DashboardAuthMiddleware（HITL 需 checkpointer），仍用双通道
            # 是为了保持代码一致；updates 通道不会产出 interrupt。
            agent_stream = _chat_agent.astream(
                {"messages": lc_messages}, stream_mode=["messages", "updates"]
            )

        async for item in agent_stream:
            # stream_mode 为列表时，每项是 (通道名, payload) 二元组
            mode, payload = item
            if mode == "messages":
                chunk, _meta = payload
                if not isinstance(chunk, AIMessageChunk):
                    continue  # 跳过 ToolMessage 等非模型 token 的消息
                # 思考内容：langchain-deepseek 会把 DeepSeek 的 reasoning_content 字段
                # 放进 chunk.additional_kwargs；先流思考（reasoning 事件），再流正文（chunk 事件）。
                reasoning = (chunk.additional_kwargs or {}).get("reasoning_content")
                if reasoning:
                    yield _sse("reasoning", {"delta": reasoning})
                # 正文：AIMessageChunk.content 对应现有版的 delta.content；
                # 模型决定调用工具时，这段增量的 content 为空（只是 tool_call 片段），自动跳过。
                if chunk.content:
                    yield _sse("chunk", {"delta": chunk.content})
            elif mode == "updates":
                # 教程《HITL / interrupt()》：LangGraph 在 interrupt() 被调用时，会把暂停信息
                # 放进 updates 通道的 __interrupt__ 键（值是 Interrupt 对象元组）。
                # 我们把它转成 SSE interrupt 事件推给前端，事件 id 用于后续 /chat/resume 关联。
                if isinstance(payload, dict) and "__interrupt__" in payload:
                    interrupts = payload["__interrupt__"]
                    for intr in interrupts or ():
                        # Interrupt 对象有 .value（透传出去）+ .id（用于 resume 时定位）
                        intr_value = getattr(intr, "value", intr)
                        intr_id = getattr(intr, "id", None)
                        logger.info("[HITL] 触发 interrupt id=%s value=%s", intr_id, intr_value)
                        yield _sse("interrupt", {"id": intr_id, "value": intr_value})
                    # interrupt 触发后图已暂停，本轮流结束——前端拿到 interrupt 事件后会渲染
                    # 授权表单，提交到 /chat/resume 端点用 Command(resume=...) 继续图执行。
                    return
    except APIConnectionError:
        yield _sse("error", {"message": "无法连接模型服务，请检查网络后重试。"})
    except APIStatusError as e:
        yield _sse("error", {"message": f"模型服务异常（{e.status_code}），请稍后重试。"})
    except OpenAIError:
        # LangChain 底层仍走 openai SDK，网络/状态码异常类型与现有版一致
        yield _sse("error", {"message": "模型返回错误，请稍后重试。"})
    except Exception as exc:  # noqa: BLE001 - LangChain 自身的包装异常兜底
        logger.warning("LangChain 流式调用异常：%s", exc)
        yield _sse("error", {"message": "模型调用异常，请稍后重试。"})


# ---------------------- 结构化输出：自动生成会话标题（教程全参数接入）----------------------
#
# 教程地址：https://www.runoob.com/langchain/langchain-structured-output-strategies.html
#
# 三种策略对比（教程总结）：
# ┌──────────────────┬───────────────────────────────┬────────────────────────┬──────────┐
# │ 策略             │ 原理                          │ 模型支持               │ 响应速度 │
# ├──────────────────┼───────────────────────────────┼────────────────────────┼──────────┤
# │ ToolStrategy     │ 把 Schema 伪装成工具，模型     │ 所有支持 function      │ 较慢     │
# │                  │ "调用"这个工具来输出结构化数据 │ calling 的模型         │（多一次  │
# │                  │                               │                        │ 工具调用）│
# │ ProviderStrategy │ 使用模型原生的结构化输出能力   │ 部分模型（GPT-4o+、    │ 较快     │
# │                  │ （如 OpenAI 的 response_format）│ Claude 3+ 等）         │          │
# │ AutoStrategy     │ 自动检测模型能力，选择最佳策略 │ 自动适配               │ 自动最优 │
# └──────────────────┴───────────────────────────────┴────────────────────────┴──────────┘
#
# 策略选择指南（教程总结）：
#   不确定模型是否支持原生输出 -> AutoStrategy（直接传 Pydantic 模型）
#   需要兼容各种模型          -> ToolStrategy
#   追求极致性能              -> ProviderStrategy
#   需要错误重试              -> ToolStrategy(handle_errors=True)，只有它支持 handle_errors


class TitleSchema(BaseModel):
    """会话标题的期望输出结构（Pydantic Schema，多字段版）。

    知识点（教程《结构化输出》——输出结构复杂度由浅入深的四个层级）：
      1. 简单字段   ：BaseModel + str/int/bool + Field(description=...)
                     （教程 CourseInfo 场景：course_name/difficulty/estimated_hours/is_free）
      2. 枚举       ：Literal["技术", ...] 限定取值范围（教程 LearningPlan 的 level 字段）
      3. 列表       ：list[str]（教程 SentimentResult 的 keywords 字段）
      4. 嵌套模型   ：字段类型是另一个 BaseModel（教程 LearningPlan 的 topics: list[Topic]）

    Field(description=...) 的描述文字会被 LangChain 拼进提示词，告诉模型每个字段
    的含义与格式要求——教程原话：描述写得越清楚，结构化输出的准确率越高。
    """

    # —— 简单字段（层级 1）——
    title: str = Field(description="根据对话内容提炼的简短会话标题，10 字以内的中文短语")
    summary: str = Field(description="一句话概括这段对话的内容，30 字以内")
    # —— 枚举字段（层级 2）：Literal 限定模型只能从这几个值里选 ——
    category: Literal["技术", "业务", "闲聊", "其他"] = Field(description="对话所属类别")
    # —— 列表字段（层级 3）：模型会输出 JSON 数组 ——
    keywords: list[str] = Field(default_factory=list, description="3~5 个对话关键词")

    # —— 嵌套字段（层级 4）示例：本业务用不到，写法如下（教程 LearningPlan 场景）——
    # class Topic(BaseModel):
    #     name: str = Field(description="主题名")
    #     order: int = Field(description="学习顺序，从 1 开始")
    #     minutes: int = Field(description="预计学习分钟数")
    #
    # class LearningPlan(BaseModel):
    #     goal: str
    #     level: Literal["入门", "进阶", "高级"]
    #     total_hours: float
    #     topics: list[Topic]          # 嵌套 BaseModel 列表，模型自动按嵌套 JSON 输出


# 标题助手的系统提示词：告诉模型它的职责（create_agent 的 system_prompt 参数）
_TITLE_SYSTEM_PROMPT = "你是会话命名助手，根据给定的对话内容提炼一个简短的中文标题，不要加引号和标点。"


# ---------------------- 中间件（教程《LangChain Middleware API》知识点落地）----------------------
#
# 教程提供的全部钩子一览（本项目按需取用，其余以注释说明）：
#   钩子                      执行频率            用途（教程场景）
#   before_agent / abefore_agent   1 次（Agent 开始前） 会话初始化、注入初始状态
#   before_model / abefore_model   每次模型调用前     注入上下文（时间/用户信息等）
#   wrap_model_call / awrap_model_call 每次模型调用   拦截调用：换模型/改提示词/限工具（ModelRequest.override）
#   after_model  / aafter_model    每次模型调用后     校验输出、记录指标 ← 本项目用了这个
#   wrap_tool_call / awrap_tool_call 每次工具调用     工具权限校验、参数修改、结果包装
#   after_agent / aafter_agent     1 次（Agent 结束后） 日志记录、结果后处理
#   @dynamic_prompt                每次模型调用前     根据状态动态生成 system prompt
#
# 另：内置装饰器（@before_model 等）还支持 state_schema / tools / can_jump_to / name 参数，
# 其中 can_jump_to 可跳转到指定节点，教程用它实现「人工介入（human-in-the-loop）」流程。


class TitleMetricsMiddleware(AgentMiddleware):
    """标题 Agent 的观测中间件：每次模型调用后记录消息数，观察策略执行差异。

    教程知识点：
    - 钩子接收 (state, runtime) 两个参数：state 是 Agent 当前状态（dict，含 messages），
      runtime 是运行时上下文；
    - 返回 dict 可更新状态，返回 None 表示不改状态；
    - 异步场景把方法改成 async def 并用 aafter_model 装饰器。

    实际观察效果（与教程结论一致）：
    - ToolStrategy     ：4 条消息（human → ai 调用假工具 → tool 结果 → ai 总结）
    - ProviderStrategy ：2 条消息（human → ai 直接结构化输出，跳过工具调用）
    """

    @after_model
    def log_model_round(self, state, runtime):
        msgs = state.get("messages", []) if hasattr(state, "get") else getattr(state, "messages", [])
        logger.info("[标题Agent] 一轮模型调用结束，当前消息数=%d", len(msgs))
        return None  # 不更新状态，仅做观测（返回 dict 可写回状态）
    # 注意：uvicorn 默认只显示 WARNING 及以上日志；想看到本钩子的 INFO 输出，
    # 需在启动入口加 logging.basicConfig(level=logging.INFO) 或配置 app.agent_langchain logger。


def _build_title_agent(strategy: str = "auto"):
    """按请求参数构造结构化输出 Agent（教程核心知识点全量接入）。

    create_agent 全部参数一览（langchain 1.x 实测签名 + 教程说明，★=本项目在用）：
    ★ model            ：模型实例，用 init_chat_model 创建（本文件用 _title_model，temperature=0）
      tools            ：工具列表；可与 response_format 共存（教程 CourseRecommendation 场景：
                         模型既能调用工具查资料，又能输出结构化结果）；本业务不需要工具，不传
    ★ system_prompt    ：系统提示词，定义助手角色与输出要求
    ★ middleware       ：中间件列表，传入 AgentMiddleware 子类实例（本文件传 TitleMetricsMiddleware）
    ★ response_format  ：结构化输出定义——传 Pydantic 模型类则自动选择策略（AutoStrategy），
                         传策略对象（ToolStrategy / ProviderStrategy）则显式指定策略
      state_schema     ：自定义 Agent 状态结构（默认 messages + structured_response）；不需要可不传
      context_schema   ：把依赖（DB 连接等）通过 context 注入而不污染提示词；本业务无依赖注入需求
      checkpointer     ：会话持久化/断点恢复（跨轮记忆），需配 thread_id；本业务会话已存 MySQL，不重复引入
      store            ：跨线程长期记忆存储；同上不引入
      interrupt_before / interrupt_after：在指定节点前/后暂停（人工介入 human-in-the-loop）；
                         教程中间件章节的 can_jump_to 是另一种实现人工介入的方式；本业务无需暂停
      debug            ：True 时打印 LangGraph 执行图调试信息；排查策略执行链时可临时打开
      name             ：Agent 名字，多 Agent 编排（supervisor 模式）时用于寻址；单 Agent 不需要
      cache            ：模型调用缓存，同样输入直接复用结果；标题是低频操作，收益小不引入
      transformers     ：消息变换器，在进入模型前改写消息；本业务用不上
    """
    if strategy == "tool":
        # ---------- 教程策略一：ToolStrategy（工具调用模式）----------
        # 参数说明（教程）：
        #   schema        ：Pydantic 模型类，定义期望的输出结构（必填）
        #   handle_errors ：输出格式错误时的处理，默认 False（不重试直接抛错）；
        #                  - True           ：把错误信息反馈给模型，自动重试
        #                  - 字符串模板      ：自定义重试提示，模板中的 {error}
        #                                     占位符会被替换为实际错误信息
        # 下面演示的是字符串模板写法（True 写法见注释）：
        return create_agent(
            model=_title_model,
            response_format=ToolStrategy(
                schema=TitleSchema,
                handle_errors="格式有误，请按 {error} 修正后重新输出",
                # handle_errors=True,  # 布尔写法：使用默认错误提示自动重试
            ),
            system_prompt=_TITLE_SYSTEM_PROMPT,
            middleware=[TitleMetricsMiddleware()],  # 教程中间件：观测每轮模型调用
        )

    if strategy == "provider":
        # ---------- 教程策略二：ProviderStrategy（原生结构化输出）----------
        # 参数说明（教程）：
        #   schema：Pydantic 模型类（与 ToolStrategy 相同）
        # 注意（教程）：
        #   - 仅部分模型支持（GPT-4o 及以上、Claude 3 及以上），响应最快（无需工具调用步骤）；
        #   - 模型不支持时 LangChain 会自动降级为 ToolStrategy，不会直接报错；
        #   - 可用 _title_model.profile 查看模型能力档案，判断是否支持原生结构化输出。
        return create_agent(
            model=_title_model,
            response_format=ProviderStrategy(schema=TitleSchema),
            system_prompt=_TITLE_SYSTEM_PROMPT,
            middleware=[TitleMetricsMiddleware()],
        )

    # ---------- 教程策略三：AutoStrategy（默认，最推荐）----------
    # 知识点（教程）：response_format 直接传 Pydantic 模型类（不传策略对象），
    # LangChain 会自动检测模型能力并选择最佳策略——大多数情况下这样写就够了，
    # 只有需要错误重试（handle_errors）或明确控制策略行为时才需要显式指定前两种。
    return create_agent(
        model=_title_model,
        response_format=TitleSchema,
        system_prompt=_TITLE_SYSTEM_PROMPT,
        middleware=[TitleMetricsMiddleware()],
    )


class TitleRequest(BaseModel):
    """自动命名请求体。"""

    messages: list[dict]  # [{"role": "user"/"assistant", "content": "..."}]
    # 结构化输出策略，对应学习文档的四种写法：
    #   auto     ：AutoStrategy，response_format 直接传 Pydantic 模型（默认，最推荐）
    #   tool     ：ToolStrategy(schema=..., handle_errors=...)，支持错误重试
    #   provider ：ProviderStrategy(schema=...)，原生结构化输出，最快
    #   model    ：model.with_structured_output(Schema)，教程《结构化输出》方式②——
    #             不走 Agent，直接对模型调用；纯信息提取场景比 Agent 更简洁高效
    strategy: str = "auto"


@router.post("/title")
def generate_title(req: TitleRequest, admin: Admin = Depends(get_current_admin)):
    """自动生成会话标题：LangChain 结构化输出端点（学习文档参数全量接入）。

    替代前端现在「截取前 20 字符」的命名方式。
    故意用同步 def + agent.invoke：FastAPI 会把同步端点放进线程池执行，
    不会阻塞事件循环（agent.invoke 是同步调用，教程示例也是 invoke）。
    """
    history = [m for m in req.messages if m.get("content")]
    if not history:
        raise HTTPException(status_code=400, detail="消息为空，无法生成标题")

    # 只取最近 6 条消息作为命名素材，控制 token 消耗
    recent = history[-6:]
    lc_messages = [_to_lc_message(m) for m in recent]

    try:
        if req.strategy == "model":
            # ---------- 教程《结构化输出》方式②：模型级结构化输出（不走 Agent）----------
            # 知识点（教程原话）：「如果你的场景是'信息提取'而非'多步骤推理'，
            # 直接用 with_structured_output() 更简洁高效。」
            # 与 Agent 方式的差异：
            #   - 入参直接是消息列表，不用包 {"messages": [...]}；
            #   - 返回值就是 Pydantic 实例本身，没有 result["structured_response"] 外壳，
            #     也就拿不到 result["messages"] 执行过程（message_count 记 0）；
            #   - 没有中间件/工具/多步推理的扩展点——这些正是 Agent 方式的价值。
            structured_model = _title_model.with_structured_output(TitleSchema)
            report = structured_model.invoke(lc_messages)
            message_count = 0  # 模型级调用无执行过程消息，无法对比策略开销
            degraded = False
        else:
            # ---------- 教程《结构化输出》方式①：Agent 级（auto / tool / provider 三种策略）----------
            degraded = False
            agent = _build_title_agent(req.strategy)
            # 知识点（教程）：create_agent 的返回值是一个字典，两个关键取值——
            #   result["structured_response"]：结构化结果，是 TitleSchema 的 Pydantic 实例，
            #                                  用属性访问取字段（report.title），IDE 能自动补全；
            #   result["messages"]           ：执行过程的完整消息列表，可用于观察策略差异——
            #                                  ToolStrategy 为 4 条，ProviderStrategy 为 2 条
            #                                  （教程用它对比两种策略的开销）。
            try:
                result = agent.invoke({"messages": lc_messages})
            except Exception as exc:  # noqa: BLE001
                if req.strategy != "provider":
                    raise
                # 教程知识点（实测踩坑）：ProviderStrategy 的「不支持时自动降级」依赖
                # 模型 profile 判断——ChatDeepSeek 的 profile 声称支持 OpenAI 风格的
                # 原生 response_format，但 DeepSeek 服务端实际返回 400：
                #   "This response_format type is unavailable now"
                # 这种「profile 误报」场景 LangChain 不会自动降级，需要像这样手动
                # 捕获后回退到 ToolStrategy（教程结论：追求性能选 ProviderStrategy，
                # 但要为所用模型做真实可用性验证，失败兜底到 ToolStrategy 最稳）。
                logger.warning("ProviderStrategy 被模型拒绝（%s），已手动降级为 ToolStrategy", exc)
                result = _build_title_agent("tool").invoke({"messages": lc_messages})
                degraded = True
            report = result["structured_response"]
            message_count = len(result["messages"])
    except Exception as exc:  # noqa: BLE001
        logger.warning("生成标题失败 strategy=%s: %s", req.strategy, exc)
        raise HTTPException(status_code=500, detail="标题生成失败，请稍后重试")

    # TitleSchema 的多字段全量返回：前端只用 title，其余字段
    # （summary/category/keywords）是教程多字段 Schema 场景的落地演示，
    # 后续想做「会话分类/搜索」时可直接取用，前端无需改动。
    return {
        "title": report.title.strip()[:50],
        "summary": report.summary,
        "category": report.category,
        "keywords": report.keywords,
        "strategy": req.strategy,
        "degraded": degraded,  # provider 策略被模型拒绝降级到 tool 时为 True
        "message_count": message_count,  # 执行过程消息数，方便学习观察策略差异
    }


# ---------------------- 路由 ----------------------


@router.post("/chat")
async def chat(req: ChatRequest, admin: Admin = Depends(get_current_admin)):
    """流式对话：SSE 返回 sources（引用来源）/ reasoning / chunk / error / interrupt。

    use_rag 为 true 时先检索知识库并把命中片段注入 system prompt。
    use_checkpointer 为 true 时走检查点记忆模式（thread_id = conversation_id，只发增量）。
    HITL 中断触发会先发 interrupt 事件再结束流，前端基于此渲染授权表单。
    """
    return StreamingResponse(
        _langchain_stream(req.messages, req.use_rag, req.use_checkpointer, req.conversation_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class ResumeRequest(BaseModel):
    """HITL 授权恢复请求体：把前端的问答答案（密码 或 指标）传给后端，继续被中断的图执行。

    教程《HITL / 分步问答》：DashboardAuthMiddleware 分两步调 interrupt——
      第一次（type=input_password）：前端提交 {password: "..."}
      第二次（type=select_metrics）：前端提交 {metrics: ["user_count","article_count"]}
    后端对两次的 resume_data 形状要求不同，由 middleware 自行判定（见 DashboardAuthMiddleware）。
    """

    conversation_id: int  # thread_id = 会话 id，匹配 /chat 时用的
    resume_data: dict


async def _stream_resume(conversation_id: int, resume_data: dict):
    """HITL 恢复流：调 _memory_agent.astream(Command(resume=resume_data), ...) 继续执行。

    与 _langchain_stream 的「messages / interrupt」转换逻辑完全一致——复用同一份 SSE 序列化。
    恢复流不再做 RAG 检索（授权是模型调用流程的延伸，RAG 已在 /chat 阶段完成）。
    """
    try:
        agent_stream = _memory_agent.astream(
            Command(resume=resume_data),
            config={"configurable": {"thread_id": str(conversation_id)}},
            stream_mode=["messages", "updates"],
        )
        async for item in agent_stream:
            mode, payload = item
            if mode == "messages":
                chunk, _meta = payload
                if not isinstance(chunk, AIMessageChunk):
                    continue
                reasoning = (chunk.additional_kwargs or {}).get("reasoning_content")
                if reasoning:
                    yield _sse("reasoning", {"delta": reasoning})
                if chunk.content:
                    yield _sse("chunk", {"delta": chunk.content})
            elif mode == "updates" and isinstance(payload, dict) and "__interrupt__" in payload:
                # 恢复后又触发了新的 interrupt（极端情况：HITL 内再 HITL）——再次下发事件
                for intr in payload["__interrupt__"] or ():
                    yield _sse(
                        "interrupt",
                        {"id": getattr(intr, "id", None), "value": getattr(intr, "value", intr)},
                    )
                return
    except Exception as exc:  # noqa: BLE001 - 兜底，避免恢复失败挂住前端
        logger.warning("[HITL] 恢复失败：%s", exc)
        yield _sse("error", {"message": f"恢复执行失败：{exc}"})


@router.post("/chat/resume")
async def chat_resume(req: ResumeRequest, admin: Admin = Depends(get_current_admin)):
    """HITL 恢复端点。前端收到 interrupt 事件、用户提交授权表单后调用。

    后端用 Command(resume=resume_data) 继续被中断的图执行，返回新的 SSE 流。
    """
    return StreamingResponse(
        _stream_resume(req.conversation_id, req.resume_data),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
