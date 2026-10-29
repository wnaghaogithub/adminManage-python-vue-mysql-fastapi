"""LangChain Agent 工具集：所有 @tool 工具函数集中定义在这里。

教程《@tool》《工具函数性》《Agent 工具调用》章节落地：
    https://www.runoob.com/langchain/langchain-tool-decorator.html

工具（Tool）= 让模型能「调用外部能力」的函数（查时间、算数、查数据库……）。
教程：创建工具有三种方式——
  1. @tool 装饰器（最常用，本项目用这种）：普通函数一秒变工具；
  2. 继承 BaseTool 类：需要复杂参数校验/自定义异步实现时用；
  3. StructuredTool.from_function(func=..., name=..., description=...)：手动指定元信息时用。

教程「工具函数性」核心知识点——@tool 会从函数里自动提取三样东西：
  函数名    -> 工具名（模型据此选择要调用哪个工具）
  docstring -> 工具描述（拼进提示词，告诉模型「什么情况该调用它」——必须写清楚使用时机！）
  类型注解  -> 参数 Schema（如 a: float, b: float 自动生成 JSON Schema 传给模型）
工具的返回值会被 LangChain 自动包装成 ToolMessage 塞回对话（见 agent_langchain.py 的 _to_lc_message）。

本文件按「工具能力」分三组：
  一、纯计算型：get_current_time / calculator —— 无外部依赖
  二、业务集成型：get_dashboard_stats —— 工具里连 MySQL 查业务数据
  三、带参数/默认值型：generate_password —— 参数 Schema + 安全校验
"""

import secrets
import string
from datetime import datetime

from langchain.tools import tool

from .database import SessionLocal
from .models import Admin, AgentConversation, Article, User


# ====================== 一、纯计算型工具（无外部依赖）======================


@tool
def get_current_time() -> str:
    """获取当前的日期和时间。当用户询问现在几点、今天日期、星期几时调用此工具。"""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S %A")


@tool
def calculator(a: float, b: float) -> float:
    """精确计算两个数字相加。当用户要求加法计算（尤其是大数字）时调用，避免模型心算出错。"""
    return a + b


# ====================== 二、业务集成型工具（访问数据库）======================
#
# 前两个工具（查时间/加法）是「纯计算」型，不依赖任何外部资源。而真实项目里
# 工具最大的价值是「让模型调用你的业务系统」——查数据库、调内部 API 等。
# 本工具演示：AI 助手可以实时回答「系统里有多少用户/文章」这类运营问题。
#
# 知识点：
# 1. 工具函数不能走 FastAPI 的 Depends(get_db) 注入（它不在请求处理链路里，
#    是 LangChain Agent 在工具节点直接调用的）——所以用 SessionLocal() 手动
#    开会话，并用 try/finally 保证归还连接（与 get_db 生成器等价的手写版）。
# 2. docstring 要写清楚「哪些问题该用它」：模型是靠这段描述决定是否调用的，
#    只写「查统计数据」太含糊，列出生效关键词（多少/几条/统计）命中率更高。


@tool
def get_dashboard_stats() -> str:
    """查询后台管理系统的实时业务统计：注册用户总数、文章总数、管理员总数、AI 助手会话总数。
    当用户询问「系统里有多少用户/文章」「数据统计」「运营概况」等问题时调用此工具。"""
    db = SessionLocal()
    try:
        user_count = db.query(User).count()
        article_count = db.query(Article).count()
        admin_count = db.query(Admin).count()
        conv_count = db.query(AgentConversation).count()
        return (
            f"当前系统统计：注册用户 {user_count} 人，文章 {article_count} 篇，"
            f"管理员 {admin_count} 人，AI 助手会话 {conv_count} 个。"
        )
    finally:
        db.close()  # 工具不走 Depends 注入，必须手动归还数据库连接


# ====================== 三、带参数/默认值型工具（安全校验）======================
#
# 知识点：
# 1. 参数可以有默认值（length: int = 12）——模型不传该参数时用默认值，
#    类型注解 + 默认值会一起生成进工具的 JSON Schema（"default": 12）。
# 2. 安全工具要用 secrets 而不是 random：random 是伪随机（可预测），
#    secrets 基于系统熵源，是 Python 官方推荐的安全随机实现。
# 3. 参数校验写在函数体里（工具 Schema 只管类型，不管取值范围）——
#    越界时返回提示文本而不是抛异常，模型能把提示读回去并自动修正后重试。


@tool
def generate_password(length: int = 12, include_symbols: bool = True) -> str:
    """生成一个安全的随机密码。当用户要求「生成密码/随机密码/随机字符串」时调用此工具。
    length：密码长度，默认 12，范围 6~64；include_symbols：是否包含特殊符号，默认包含。"""
    if length < 6 or length > 64:
        return f"密码长度需在 6~64 之间，当前传入 {length}，请调整后重试。"
    chars = string.ascii_letters + string.digitssz4
    if include_symbols:
        chars += "!@#$%^&*"
    password = "".join(secrets.choice(chars) for _ in range(length))
    return f"已生成 {length} 位随机密码：{password}"


# ====================== 工具注册表 ======================
# 对话 Agent 挂载的工具列表：由 agent_langchain.py 的 create_agent(tools=...) 引用。
# 模型不一定每次都调用——只有当用户的问题匹配工具描述里的「使用时机」时才会触发
# （可问助手「现在几点了」「系统里有多少用户」「帮我生成一个16位密码」来观察工具调用）。
# 后续新增工具：在上面按分组加 @tool 函数，再往这个列表里注册即可。
CHAT_TOOLS = [get_current_time, calculator, get_dashboard_stats, generate_password]


# ====================== HITL 辅助：按指标单查数据库 ======================
# 教程《Middleware API / wrap_tool_call / 工具调用拦截》落地：
# DashboardAuthMiddleware 在用户通过授权后，会调用此函数查询「用户选中的那一个」指标
# 而不是跑完整的 get_dashboard_stats——HITL 场景的本质是「按授权范围最小化数据返回」。
#
# 指标 key -> (ORM 模型, 中文标签)。新增指标时在这里加一行、HITL 中间件里加单选项即可。
DASHBOARD_METRICS = {
    "user_count": (User, "注册用户"),
    "article_count": (Article, "文章"),
    "admin_count": (Admin, "管理员"),
    "conv_count": (AgentConversation, "AI 助手会话"),
}


def query_dashboard_metric(metric_key: str) -> str:
    """按指标 key 单查一条，返回形如「注册用户：32 个」。

    HITL 授权通过后调用：不在本函数里做权限校验（已由 DashboardAuthMiddleware 拦截层完成），
    职责单一——只查一个指标。
    """
    if metric_key not in DASHBOARD_METRICS:
        return f"未知指标 {metric_key}，可选：{', '.join(DASHBOARD_METRICS.keys())}"
    model_cls, label = DASHBOARD_METRICS[metric_key]
    db = SessionLocal()
    try:
        n = db.query(model_cls).count()
        return f"{label}：{n} 个"
    finally:
        db.close()
