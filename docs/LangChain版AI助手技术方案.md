# LangChain 版 AI 助手（agent-langchain）技术方案

> 与现有 AI 助手（`agent.py`，OpenAI 原生 SDK）**功能契约完全一致**的并行实现，唯一区别在模型调用层换成 LangChain 1.x：`init_chat_model` 统一模型入口、`create_agent` Agent API、`@tool` 工具调用、中间件钩子、结构化输出策略、`ChatPromptTemplate` 提示词模板。
>
> 定位是**学习版**：源码内按菜鸟教程章节逐条标注「教程知识点」注释（搜「教程」关键字定位），章节↔代码对照见第四节。

## 一、功能概览

- **流式对话**：SSE 逐字输出，支持 DeepSeek 思考模式（`reasoning` 事件）与停止生成。
- **工具调用**：模型自主决定调用 `get_current_time`（查时间）/ `calculator`（加法）/ `get_dashboard_stats`（连 MySQL 查业务统计）/ `generate_password`（生成安全随机密码），全程 Agent 自动编排。
- **HITL 人工介入（HITL 教程落地）**：调用 `get_dashboard_stats` 时自动触发 LangGraph `interrupt()` 暂停——前端弹出授权表单（密码 + 选指标），提交后用 `Command(resume=...)` 继续图执行，按用户授权范围返回单条指标。**仅在「对话记忆（checkpointer）」模式下生效**，因为 `interrupt()` 必须配合检查点才能暂停/恢复。
- **RAG 知识库增强（可选）**：`use_rag` 开启后检索知识库注入提示词，`sources` 事件回传引用。
- **自动命名（新增）**：`POST /title` 结构化输出，一次生成 `title / summary / category / keywords` 四字段，替代「截前 20 字」。
- **会话共享**：与现有版共用 `agent_conversations` 表，两套助手看到同一份会话历史。

## 二、文件结构

| 层 | 文件 | 职责 |
|---|---|---|
| 后端 | `app/routers/agent_langchain.py` | 全部逻辑单文件收敛：会话 CRUD + Agent + 中间件 + 流式转发 + `/title` + **`/chat/resume`（HITL 恢复端点）** |
| 后端 | `app/agent_tools.py` | **工具集独立模块**：全部 `@tool` 函数按「纯计算 / 业务集成（连 MySQL）/ 带默认值参数」三组集中定义，路由文件只导入 `CHAT_TOOLS`；另含 `DASHBOARD_METRICS` + `query_dashboard_metric` 给 HITL 中间件做按指标单查 |
| 后端 | `app/main.py` | `include_router` 挂载（`/api/agent-langchain` 前缀） |
| 后端 | `app/rag.py`（复用） | `retrieve()` / `build_context()` 检索与拼接，不改动 |
| 前端 | `src/api/agentLangchain.js` | 会话 CRUD（axios）+ `generateTitle` + 流式请求（fetch + SSE 解析） |
| 前端 | `src/views/AI助手langchain/AgentLangchainChat.vue` | 聊天界面（结构复制自 `AgentChat.vue`） |
| 前端 | `src/router/index.js` + `Layout.vue` | 路由 `/agent-langchain` 与侧边栏菜单项 |

## 三、依赖

`requirements.txt` 新增两行（其余与现有版共用）：

```txt
langchain>=1.0            # init_chat_model / create_agent / 结构化输出策略 / 中间件
langchain-deepseek>=1.0   # ChatDeepSeek 集成；reasoning_content 思考流在 additional_kwargs
```

- 底层网络仍走 `openai` SDK（DeepSeek 为 OpenAI 兼容端点），异常类型 `APIConnectionError` / `APIStatusError` / `OpenAIError` 与现有版一致。
- 环境变量复用 `DEEPSEEK_API_KEY`（无默认值，未设置时 `/chat` 返回友好错误）。

## 四、教程章节 ↔ 代码位置对照表

> 对照菜鸟教程 LangChain 系列，把每章 API 落到真实业务代码里。学习路径：先看下表，再按章节号跳进 `agent_langchain.py` 源码（搜「教程」关键字定位注释）。

| # | 教程章节 | 核心知识点 | 代码位置 |
|---|---|---|---|
| 1 | [结构化输出](https://www.runoob.com/langchain/langchain-structured-output.html) | `with_structured_output`（模型级）、`response_format`（Agent 级）、多字段/嵌套 Schema | `TitleSchema`（Pydantic Schema 定义） |
| 2 | [输出策略](https://www.runoob.com/langchain/langchain-structured-output-strategies.html) | `ToolStrategy` / `ProviderStrategy` / `AutoStrategy`、`handle_errors`、`schema` 参数 | `/title` 端点的 strategy 分支 |
| 3 | [Middleware API](https://www.runoob.com/langchain/langchain-middleware.html) | `AgentMiddleware` 子类、钩子注册 | `TitleMetricsMiddleware`、`ChatAgentMiddleware` |
| 4 | [消息类型](https://www.runoob.com/langchain/langchain-messages.html) | 四种消息：`HumanMessage` / `AIMessage` / `SystemMessage` / `ToolMessage` | `_to_lc_message`（含对照表 + 三种构造方式注释） |
| 5 | [@tool](https://www.runoob.com/langchain/langchain-tool.html) | `@tool` 装饰器、`BaseTool` 子类、`StructuredTool.from_function` 三种创建方式 | `agent_tools.py` 全部四个工具（含连 MySQL 的业务集成型、带默认值参数型） |
| 6 | [工具函数性](https://www.runoob.com/langchain/langchain-tool-functionality.html) | 函数名→工具名、docstring→描述、类型注解→参数 Schema | 同上两个工具的注释块 |
| 7 | [create_agent](https://www.runoob.com/langchain/langchain-create-agent.html) | `create_agent(model, tools, middleware)` | `_chat_agent`（模块级单例） |
| 8 | [Agent 工具调用](https://www.runoob.com/langchain/langchain-agent-tool-calls.html) | `agent.astream(stream_mode="messages")` 流式观察工具调用 | `_langchain_stream` |
| 9 | [提示词](https://www.runoob.com/langchain/langchain-prompt-template.html) | `ChatPromptTemplate.from_template` / `from_messages` | `_RAG_PROMPT_TEMPLATE`（RAG 增强提示词渲染） |
| 10 | [AgentState](https://www.runoob.com/langchain/langchain-agent-state.html) / [对话记忆](https://www.runoob.com/langchain/langchain-agent-memory.html) | `state_schema` 自定义状态、`checkpointer` 记忆、跨会话 store | `_memory_agent` / `_memory_checkpointer`（use_checkpointer 开关，双模式对照） |

### 与原版 `agent.py` 的关系

| | `agent.py`（生产版） | `agent_langchain.py`（学习版） |
|---|---|---|
| 模型调用 | OpenAI SDK `AsyncOpenAI(base_url=DeepSeek)` | `init_chat_model` / `create_agent` |
| 工具 | 无 | 四个 `@tool` 工具（查时间 / 加法 / 查业务统计 / 生成密码），集中在 `agent_tools.py` |
| 结构化输出 | 无 | `/title` 四种输出策略 |
| 拦截观测 | 无 | `before_model` / `after_model` / `wrap_tool_call` |

验证工具触发：前端问「现在几点了」，模型会自主调用 `get_current_time`；后端日志（INFO 级）可看到 `ChatAgentMiddleware` 的工具拦截记录。

## 五、API 注释

均需 JWT 鉴权（`Authorization: Bearer <token>`），前缀 `/api/agent-langchain`。Swagger：http://127.0.0.1:8000/docs。

### 5.1 会话 CRUD（与现有版 `/api/agent/*` 同构，仅前缀不同）

| 方法 | 路径 | 请求体 | 说明 |
|---|---|---|---|
| GET | `/conversations` | — | 会话列表（含完整消息，按最近更新倒序） |
| POST | `/conversations` | — | 新建空会话 `{id, title: "新对话", messages: []}` |
| PUT | `/conversations/{id}` | `{title, messages}` | 每轮对话结束后落库 |
| DELETE | `/conversations/{id}` | — | 删除会话（不存在也不报错） |

### 5.2 流式对话 `POST /chat`

请求体：

```json
{
  "messages": [{ "role": "user", "content": "现在几点了？" }],
  "use_rag": false,
  "use_checkpointer": false,
  "conversation_id": null
}
```

> `messages` 的含义随模式变化：全量历史模式（默认）传完整历史；checkpointer 模式（`use_checkpointer: true`）只传最新一条 user 消息，此时 `conversation_id` 必填（thread_id 来源，缺失时返回 `error` 事件）。

### 5.3 两种记忆模式对照（教程《对话记忆》落地）

后端双 Agent 并存，由 `use_checkpointer` 分流，前端「对话记忆」开关切换：

| | 全量历史模式（默认） | checkpointer 记忆模式 |
|---|---|---|
| Agent | `_chat_agent`（无状态） | `_memory_agent`（`InMemorySaver`） |
| 前端每次发送 | 完整 messages（O(历史)） | 最新一条 user 消息 + `conversation_id`（O(1)） |
| 历史维护 | 前端 + MySQL `agent_conversations` | 框架按 `thread_id`（=会话 id）自动记忆 |
| system prompt | 动态注入输入消息（RAG 可逐轮变化） | `create_agent(system_prompt=...)` 静态设定 |
| RAG 参考资料 | 拼 SystemMessage | 拼进本轮用户消息（避免随检查点累积） |
| 重启后 | 不丢（MySQL 持久化） | 失忆（InMemorySaver 纯内存，thread 无记忆=重新开始） |
| 删会话 | 删 MySQL 记录即可 | 删记录 + `adelete_thread(thread_id)` 同步清记忆 |
| 与普通版 `agent.py` 共享历史 | 是（同一张表） | 否（记忆在检查点里，普通版看不到） |

两种模式可在同一会话内切换，但注意：checkpointer 的记忆从该 thread 的检查点续（不含此前全量模式轮次的内容差异说明——全量模式的消息没有写进检查点）。

响应 `text/event-stream`（`Cache-Control: no-cache`），事件契约与现有版**逐字节一致**，前端 SSE 解析器原样复制：

| event | data | 说明 |
|---|---|---|
| `sources` | `{ "items": [...] }` | RAG 命中片段（检索完成后、正文前推送） |
| `reasoning` | `{ "delta": "..." }` | DeepSeek 思考过程增量（`additional_kwargs.reasoning_content`） |
| `chunk` | `{ "delta": "..." }` | 正文增量；模型调用工具时该段为空，自动跳过 |
| `interrupt` | `{ "id": "...", "value": {...} }` | **HITL 暂停事件**：模型调用受授权保护的工具时 `interrupt()` 触发；事件发完本 SSE 流结束，前端基于 `value` 渲染授权表单后调 `/chat/resume` 继续 |
| `error` | `{ "message": "..." }` | 上游 / 网络 / LangChain 包装异常 |

### 5.4 HITL 恢复 `POST /chat/resume`

收到 `/chat` 的 `interrupt` 事件后，前端把授权表单答案提交到此端点继续被中断的图执行。

请求体：

```json
{
  "conversation_id": 42,
  "resume_data": { "password": "root1234567", "metric": "user_count" }
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `conversation_id` | 是 | 与 `/chat` 时同一 `thread_id`（=会话 id），定位检查点暂停点 |
| `resume_data` | 是 | 传给 `interrupt()` 的恢复值——本项目 `DashboardAuthMiddleware` 期望 `{password, metric}` 字典 |

响应：同样 SSE 流（事件契约同 `5.3`：`reasoning` / `chunk` / `sources` / `error` / `interrupt`），从 `interrupt` 暂停点继续执行。极端情况：恢复后又触发新 interrupt（如 HITL 内再 HITL），会再次发 `interrupt` 事件。

### 5.5 自动命名 `POST /title`

请求体：

```json
{
  "messages": [{ "role": "user", "content": "..." }],
  "strategy": "auto"
}
```

`strategy` 四种取值对应教程全部写法：

| 取值 | 对应写法 | 特点 |
|---|---|---|
| `auto` | `response_format=TitleSchema`（AutoStrategy） | 默认推荐，自动检测模型能力 |
| `tool` | `ToolStrategy(schema, handle_errors)` | 兼容性最好，支持错误重试（本项目传自定义模板 `"格式有误，请按 {error} 修正后重新输出"`） |
| `provider` | `ProviderStrategy(schema)` | 原生结构化输出最快，但 DeepSeek 实测不支持，自动降级 `tool` |
| `model` | `model.with_structured_output(Schema)` | 模型级，不走 Agent；纯信息提取场景最简洁 |

响应：

```json
{
  "title": "加法计算问题",
  "summary": "用户请求计算两个大数之和",
  "category": "技术",
  "keywords": ["计算", "加法"],
  "strategy": "auto",
  "degraded": false,
  "message_count": 4
}
```

> `title` 前端取用；其余字段是教程多字段 Schema 的落地演示。`degraded` = provider 被拒降级到 tool；`message_count` = 执行过程消息数（Tool=4 / Provider=2 / model=0），方便学习观察策略差异。

## 六、实现步骤（从零复刻）

1. **装依赖注册路由**：`requirements.txt` 加 `langchain` / `langchain-deepseek`，pip 安装；`main.py` 挂载 router。
2. **建模型**：`init_chat_model("deepseek-chat", model_provider="deepseek", api_base=..., extra_body={"thinking": {"type": "enabled"}})`；标题模型另建一个 `temperature=0` 实例。
3. **写工具**：在 `app/agent_tools.py` 里定义 `@tool` 函数（查时间 / 加法 / 查业务统计 / 生成密码），docstring 写清「什么情况调用」，注册进 `CHAT_TOOLS`。
4. **建 Agent**：`create_agent(model, tools, middleware=[ChatAgentMiddleware()])`，模块级创建一次全局复用。**不传 `system_prompt`**（RAG 提示词动态，改为放进输入消息）。
5. **消息转换**：`_to_lc_message()` 把 OpenAI 风格 `{role, content}` 字典转成 `HumanMessage` / `AIMessage` / `SystemMessage`。
6. **流式转发**：`_langchain_stream()` 里 `agent.astream({"messages": [...]}, stream_mode="messages")`，过滤非 `AIMessageChunk`，思考走 `reasoning` 事件、正文走 `chunk` 事件。
7. **记忆 Agent（可选）**：`_memory_agent = create_agent(..., system_prompt=..., checkpointer=InMemorySaver())`；`use_checkpointer` 开启时只发最新 `HumanMessage` + `config={"configurable": {"thread_id": 会话id}}`；删会话端点同步 `adelete_thread`。
8. **RAG 复用**：`_retrieve_rag()` 调 `rag.retrieve()` + `build_context()`，全量模式用 `ChatPromptTemplate` 渲染进 SystemMessage、checkpointer 模式拼进用户消息；异常降级普通对话。
9. **会话 CRUD**：复制现有版四个端点，改前缀即可（共用表）。
10. **`/title` 端点**：`TitleSchema`（Pydantic 多字段）+ `_build_title_agent(strategy)` 三分支 + `model` 分支；provider 失败手动回退 tool。
11. **前端**：复制 `AgentChat.vue` → `AgentLangchainChat.vue`，API 层换 `agentLangchain.js`；路由与侧边栏菜单各加一项；「对话记忆」开关开启时 `chatStream` 只传最新一条消息 + `conversationId`。
12. **HITL 授权流程（可选）**：在 `agent_tools.py` 加 `DASHBOARD_METRICS` + `query_dashboard_metric(key)`；在 `agent_langchain.py` 加 `DashboardAuthMiddleware.awrap_tool_call`，命中 `get_dashboard_stats` 时 `interrupt({type, message, metrics, required_fields})`；`/chat` 流式订阅 `stream_mode=["messages","updates"]`，从 `updates` 通道的 `__interrupt__` 键抓 `Interrupt` 对象转 SSE `interrupt` 事件；新增 `POST /chat/resume` 接 `{conversation_id, resume_data}`，调 `_memory_agent.astream(Command(resume=...), config={"configurable":{"thread_id":conversation_id}}, stream_mode=["messages","updates"])` 继续流。前端 `agentLangchain.js` 解析 `interrupt` 事件 + 新增 `resumeStream`；`AgentLangchainChat.vue` 渲染授权表单（密码 + 4 个指标单选），提交后调 `resumeStream` 把 chunks 继续追加到中断时的 assistant 消息。

## 七、关键实现与踩坑（实测）

1. **`stream_mode="messages"` 混入 ToolMessage**：除模型 token 增量外还会产出工具节点的完整 `ToolMessage`（裸返回值如 `"2026-09-16 22:58:17"`）。必须 `isinstance(chunk, AIMessageChunk)` 过滤，否则工具裸文本混进正文。
2. **`wrap_tool_call` 的拦截签名**是 `(request: ToolCallRequest, handler)`：`request.tool_call` 是含 `name`/`args`/`id` 的字典；`handler(request)` 继续执行原工具，不调用 `handler` 即拦截拒绝。
3. **全量历史与 checkpointer 不能混用在同一请求**：若前端既传完整 messages 又开 `InMemorySaver`，同一 `thread_id` 的历史会「存一份 + 再发一份」叠加重复。本项目的解法是双 Agent 分流（`use_checkpointer` 开关），checkpointer 模式只发最新一条 `HumanMessage`。
4. **checkpointer 模式下 SystemMessage 会随检查点累积**：每轮往输入里塞 SystemMessage，`add_messages` 会把它逐轮追加进检查点（越滚越多）。解法：system prompt 改由 `create_agent(system_prompt=...)` 静态注入；RAG 参考资料等逐轮变化的上下文拼进本轮用户消息（`_RAG_USER_TEMPLATE`）。
5. **checkpointer 的记忆不随会话记录删除**：删 `agent_conversations` 行后检查点里的 thread 记忆仍在，同 id 新会话会「记得」旧对话——删会话端点必须同步 `await _memory_checkpointer.adelete_thread(str(conv_id))`（实测 InMemorySaver 支持，异步方法）。
6. **InMemorySaver 重启即失**：thread 无记忆时行为 = 重新开始，不报错；生产持久化换 `SqliteSaver`/`PostgresSaver`。教学演示正好可对照观察「重启失忆」。
7. **`@wrap_tool_call` 装饰器写在类方法上是错的**：装饰器是给独立函数设计的，挂到类方法上**不会替换父类 `wrap_tool_call` 钩子**，导致中间件逻辑「写了但没生效」（实测：模型调用工具时父类空方法被调用，`logger.info` 根本没打）。正确写法：直接定义 `async def awrap_tool_call(self, request, handler)`（或同步 `def wrap_tool_call`），与父类同名同签名，**不加装饰器**。
8. **`astream()` 必须配 `awrap_tool_call`（async 版本）**：只定义同步 `wrap_tool_call` 而用异步 `astream()`，LangGraph 会抛 `NotImplementedError: Asynchronous implementation of awrap_tool_call is not available`。同步 / 异步选哪种取决于调用上下文：本项目 SSE 全部 async，所以中间件必须 async。
9. **`interrupt()` 必须配 checkpointer**：`interrupt(value)` 本质是「图执行状态挂起到检查点」，没有 checkpointer 直接报错（`LangGraph runtime error: Checkpointer is required for interrupt`）。本项目的解法：仅在 `_memory_agent`（挂了 `InMemorySaver`）上挂 `DashboardAuthMiddleware`，`_chat_agent`（无 checkpointer）走全量历史模式时不触发 HITL，前端由「对话记忆」开关控制。
10. **ProviderStrategy 的 profile 误报**：ChatDeepSeek 的 profile 声称支持原生 `response_format`，但 DeepSeek 服务端实际返回 400 `"This response_format type is unavailable now"`，LangChain 不会自动降级——需手动捕获回退 ToolStrategy（`degraded: true` 告知前端）。
11. **动态 system prompt 两种等价写法**：`create_agent(system_prompt=...)` 与输入消息里放 `SystemMessage` 等价；二者同时用会出现两条系统消息。全量模式选后者（RAG 动态），checkpointer 模式被迫选前者（见第 4 条）。
12. **思考流先于正文**：langchain-deepseek 把 `reasoning_content` 放在 `chunk.additional_kwargs`，先流 `reasoning` 再流 `chunk`，与现有版时序一致；开启思考模式后工具调用同样可用。
13. **`/title` 故意用同步 `def` + `agent.invoke`**：FastAPI 自动放线程池，不阻塞事件循环。
14. **日志观测**：中间件钩子是 INFO 级，uvicorn 默认不显示；启动入口加 `logging.basicConfig(level=logging.INFO)` 后可见 `[对话Agent]` / `[标题Agent]` 前缀日志（checkpointer 模式还会打印 thread_id 与本轮增量字数）。

## 八、相关文档

- 现有版设计（SSE 契约 / 前端响应式陷阱）：[`docs/Agent智能助手技术方案.md`](./Agent智能助手技术方案.md)
- RAG 检索细节：[`docs/RAG知识库技术方案.md`](./RAG知识库技术方案.md)
