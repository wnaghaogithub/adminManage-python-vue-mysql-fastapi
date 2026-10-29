# AI 智能助手（Agent）技术方案

> 后台管理系统内置的 DeepSeek 纯文本对话助手：会话持久化到 MySQL，回答流式逐字输出。原则：**越简单越好**，前端单组件、后端单路由文件，不引入多余三方包。

## 一、功能概览

- **左侧会话列表**：新建 / 切换 / 删除，记录存 MySQL，刷新不丢。
- **右侧聊天区**：流式逐字输出、思考动画、生成中可停止。
- **多轮上下文**：完整历史随每次请求传给 DeepSeek，由前端维护、后端无状态。
- **知识库增强（可选）**：开启后回答自动检索并引用上传文档。

## 二、文件结构

| 层 | 文件 | 职责 |
|---|---|---|
| 后端 | `app/routers/agent.py` | 会话 CRUD + DeepSeek 流式转发（单文件收敛） |
| 后端 | `app/models.py` | 新增 `AgentConversation` 表模型 |
| 前端 | `src/api/agent.js` | 会话 CRUD（axios）+ 流式请求（fetch） |
| 前端 | `src/views/agent/AgentChat.vue` | 聊天界面（左侧列表 + 右侧对话） |

## 三、数据模型

`agent_conversations` 表（一条记录 = 一个会话）：

| 字段 | 类型 | 说明 |
|---|---|---|
| id | BIGINT 主键 | 会话 id |
| title | VARCHAR(100) | 标题，取首条消息前 20 字 |
| messages | JSON | 完整历史 `[{role, content}]` |
| create_time | DATETIME | 创建时间 |
| update_time | DATETIME | 更新时间 |

由 `scripts/init_db.py` 的 `create_all` 自动建表，无种子数据。

## 四、接口

均需 JWT 鉴权（与用户管理一致，`Authorization: Bearer <token>`）。

### 4.1 会话 CRUD

| 方法 | 路径 | 请求体 | 说明 |
|---|---|---|---|
| GET | `/api/agent/conversations` | — | 会话列表（含消息，按最近更新倒序） |
| POST | `/api/agent/conversations` | — | 新建空会话，返回 `{id, title, messages}` |
| PUT | `/api/agent/conversations/{id}` | `{title, messages}` | 保存标题与完整消息（每轮对话后调用） |
| DELETE | `/api/agent/conversations/{id}` | — | 删除会话 |

### 4.2 流式对话

`POST /api/agent/chat`，请求体 `{ "messages": [{"role": "user", "content": "..."}] }`，响应 `text/event-stream`，请求体可带 `use_rag`：

| event | data | 含义 |
|---|---|---|
| `chunk` | `{ "delta": "正文增量" }` | 模型输出的正文增量 |
| `reasoning` | 思考过程增量（可选） |
| `sources` | RAG 引用片段列表 |
| `error` | `{ "message": "错误信息" }` | 上游 / 网络出错 |

## 五、交互流程

1. **进入页面**：`GET /conversations` 拉列表 → 有则选第一个，无则 `POST` 新建。
2. **发送消息**：前端 push `user` 消息 + 空的 `assistant` 占位 → `POST /chat` 流式 → 把增量逐字拼到占位消息。
3. **每轮结束**：`PUT /conversations/{id}` 落库（标题 + 完整消息）。
4. **新建会话**：已存在空会话（无消息）则直接切过去复用，否则才 `POST` 新建，避免反复新建空会话。

## 六、关键实现

- **SSE 解析**：POST 场景不能用 `EventSource`，用 `fetch` + `res.body.getReader()` + `TextDecoder` 按 `\n\n` 切分事件。
- **逐字更新（重要）**：必须从 reactive 数组取回代理对象再改 `content`（`conv.messages[i].content += delta`）。若持有 push 前的原始对象引用，修改会绕过 Vue 代理、不触发响应式，表现为「一次性返回」。
- **思考动画**：`assistant` 占位消息 `content` 为空时显示三点跳动动画，首个增量到达即切换为正文。
- **停止生成**：`AbortController` 中止 fetch；后端 OpenAI SDK 的流式随连接断开而终止。

## 七、依赖

- 后端新增 `openai`（官方 SDK）：`base_url` 指向 DeepSeek，异步流式调用 `chat.completions`。
- 前端无新增依赖（SCSS 由 `sass` 编译）。

## 八、RAG 知识库增强

对话侧的增强逻辑（本节）依赖知识库模块：开启 `use_rag` 后，用最后一条用户消息检索知识库，命中片段经 `sources` 事件回传前端、并注入 system prompt。

- **检索入口**：`routers/agent.py` 的 `_build_system_prompt()` 调 `rag.retrieve()` + `rag.build_context()`。
- **降级原则**：检索异常或未命中原样返回普通 prompt，`sources` 推空列表，对话不中断。
- **引用回传**：命中后先推 `sources` 事件，前端据此在回答下方渲染引用卡片。

> 知识库的完整设计（解析 / 切块 / 向量化 / Chroma 检索 / 前后端实现 / 预览能力 / 开发步骤与排障）见 **[`docs/RAG知识库技术方案.md`](./RAG知识库技术方案.md)**。
