# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 项目概览

前后端分离的后台管理系统。四个页面模块：**用户管理**、**文章列表**、**AI 助手**、**知识库**。

| 目录 | 技术栈 |
|---|---|
| `Front-adminManage/` | Vue 3 + Vite + Element Plus + Vue Router + Pinia + Axios |
| `Back-adminManage/` | Python + FastAPI + SQLAlchemy + PyMySQL |

依赖服务：MySQL 8.0（库 `managedata_base`）、Redis（用户统计卡片缓存）、DeepSeek API（AI 助手）、阿里云百炼 DashScope Embedding API（知识库向量化）。均为 Windows 开发环境。

向量库为嵌入式 Chroma（本地目录 `Back-adminManage/chroma_data/`，零额外服务）。

## 常用命令

后端（在 `Back-adminManage/` 下，虚拟环境名为 `venv`）：

```bash
venv\Scripts\activate                         # 激活虚拟环境（Windows）
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000   # 启动，Swagger: http://127.0.0.1:8000/docs
python -m scripts.init_db                      # 建库建表 + 写种子数据（幂等，重复执行跳过已有数据）
```

前端（在 `Front-adminManage/` 下）：

```bash
npm install        # 依赖慢可加 --registry=https://registry.npmmirror.com
npm run dev        # 开发服务 http://localhost:5173（Vite 代理 /api、/uploads 到 8000）
npm run build      # 生产构建
```

**没有单元测试，也没有配置 linter。** 唯一可用的是 `Front-adminManage/e2e-test.mjs`：Puppeteer 端到端脚本，硬编码本机 Chrome 路径，需前后端已启动后 `node e2e-test.mjs` 运行。

默认登录账号：`admin / admin123`（见 `scripts/init_db.py`）。

## 架构

### 后端分层（`Back-adminManage/app/`）

`main.py` 只做装配：创建 `FastAPI`、加 CORS、`include_router` 各路由模块、挂载 `/uploads` 静态目录。业务逻辑按以下层组织：

- `config.py` — 全部配置集中于此，均支持环境变量覆盖（`DB_*`、`JWT_SECRET`、`FERNET_KEY`、`REDIS_*`）。
- `database.py` — SQLAlchemy engine / `SessionLocal` / `DeclarativeBase`，提供 `get_db` 依赖。
- `models.py` — 表模型：`User`、`Admin`、`Article`、`AgentConversation`、`KnowledgeDocument`。
- `schemas.py` — Pydantic 请求/响应模型（ORM 序列化用 `ConfigDict(from_attributes=True)`）。
- `security.py` — 密码加解密、脱敏、管理员哈希、JWT 签发/校验。
- `rag.py` — RAG 核心服务：解析 → 切块 → 向量化 → Chroma 检索。
- `routers/` — 一个业务域一个文件：`auth.py`、`users.py`、`articles.py`、`agent.py`、`knowledge.py`、`agent_langchain.py`。每个 router 定义自己的 `prefix`，在 `main.py` 里挂载。

**鉴权模式**：无状态 JWT。登录返回 token，前端存 localStorage 并随 `Authorization: Bearer <token>` 发送。除登录外所有接口通过 `Depends(get_current_admin)` 校验（定义在 `routers/auth.py`）。`logout` 是空实现，退出完全由前端清 token 完成。

**两种密码存储，勿混淆**（这是有意的，不是待修 bug）：

- **用户表 `users.password`** 用 Fernet **可逆加密**，因为产品要求前端能切换显示明文密码（`decrypt_password` 还原后由前端脱敏展示）。不要"优化"成哈希，否则明文展示功能失效。
- **管理员表 `admins.password_hash`** 用 PBKDF2 **单向哈希**（`security.py` 的 `hash_password`）。

**Redis 缓存**（`redis_client.py`）：cache-aside 模式，只缓存用户统计卡片（`/api/users/stats`）。所有 Redis 异常捕获后降级为直连数据库，Redis 挂了不影响主流程。用户增/删/改后调用 `invalidate_users_stats()` 清缓存。注意 `protocol=2` 是为兼容 Windows 版 Redis 5.0（不支持 RESP3/HELLO）。

### 前端结构（`Front-adminManage/src/`）

- `api/` — 每个域一个文件，全部经 `request.js` 的 axios 实例（`baseURL: '/api'`）发起。`request.js` 拦截器统一注入 token、统一处理 401（登录页的 401 = 登录失败，其余 = 过期跳转登录）和错误提示。
- `stores/user.js` — Pinia 存 token/username，同步读写 localStorage。
- `router/index.js` — 路由 + 全局守卫（`meta.requiresAuth` 控制未登录跳 `/login`）。布局页 `/` 下四个子路由 `/users`、`/articles`、`/agent`、`/knowledge`。
- `views/` — 每个路由一个组件：`Login.vue`、`Layout.vue`（侧边栏 + 顶栏壳）、`UserManage.vue`、`ArticleManage.vue`、`agent/AgentChat.vue`、`knowledge/KnowledgeManage.vue`（知识库管理，含同目录下的 `DocumentPreviewDialog.vue` 预览弹窗与 `KnowledgeSearch.vue` 检索测试面板）。

### AI 助手（`agent` 模块）

DeepSeek 纯文本流式对话，会话持久化到 MySQL `agent_conversations`（`messages` 为 JSON 列存完整历史）。后端 `routers/agent.py` 单文件收敛，前端 `api/agent.js` + `views/agent/AgentChat.vue` 单组件。详细设计见 `docs/Agent智能助手技术方案.md`，两个关键点：

1. **SSE 用 fetch 而非 EventSource**（因为要 POST + 带 token）：`fetch` + `res.body.getReader()` + `TextDecoder`，按 `\n\n` 切分 `chunk`/`error` 事件。后端用 OpenAI 官方 SDK（`AsyncOpenAI`，`base_url` 指向 DeepSeek）流式调用；API key 从环境变量 `DEEPSEEK_API_KEY` 注入（无默认值，未设置时聊天接口返回友好错误）。
2. **逐字更新的 Vue 响应式陷阱**：必须从 reactive 数组取回代理对象再改 `content`（`conv.messages[i].content += delta`）。若持有 push 前的原始对象引用，修改绕过代理、不触发响应式，会表现为"一次性返回"。

**LangChain 学习版（`routers/agent_langchain.py`）**：与 `agent.py` 功能契约完全一致的并行实现（同 SSE 事件、同会话持久化），但模型调用层换成 LangChain 1.x——`init_chat_model` + `create_agent` + `@tool` 工具（查时间/加法计算）+ 中间件（`before_model`/`after_model`/`wrap_tool_call`）+ 结构化输出（`ToolStrategy`/`ProviderStrategy`，`/title` 自动命名）+ `ChatPromptTemplate`（RAG 提示词）。代码内含大量「教程」注释，章节与代码位置对照、API 注释、实现步骤与踩坑记录见 `docs/LangChain版AI助手技术方案.md`。依赖 `langchain`/`langchain-deepseek`（requirements.txt 已加），同样读 `DEEPSEEK_API_KEY`。另有 `use_checkpointer` 开关的「检查点记忆模式」（`_memory_agent` + `InMemorySaver`，thread_id=会话id、只发增量消息、删会话同步 `adelete_thread`），与默认全量历史模式对照学习。

## 知识库 / RAG

向量存 Chroma（`chroma_data/`），MySQL 只存元数据（`knowledge_documents`）。上传即返回，后台异步解析 + 切块 + 向量化入库；对话时 `rag.retrieve()` 命中片段注入 prompt 并经 `sources` 事件回传，检索异常一律降级为普通对话。文档预览走 `GET /api/knowledge/documents/{id}/content`（实时解析源文件，返回全文 + 切片 + 原文地址）。

详细设计见 `docs/RAG知识库技术方案.md`（`rag.py` 的解析/切块/向量化/检索、前后端实现、开发步骤与排障）。

## 环境变量（`app/config.py` 默认值）

| 变量 | 默认 | 说明 |
|---|---|---|
| `DB_HOST` / `DB_PORT` / `DB_USER` / `DB_PASSWORD` / `DB_NAME` | `127.0.0.1` / `3306` / `root` / `root1234567` / `managedata_base` | 数据库连接 |
| `JWT_SECRET` | 内置占位值 | 生产需覆盖 |
| `REDIS_HOST` / `REDIS_PORT` | `127.0.0.1` / `6379` | Redis |
| `DEEPSEEK_API_KEY` | 无默认值（必须自行设置） | AI 助手，见 `routers/agent.py` |
| `DASHSCOPE_API_KEY` | 无默认值 | 知识库向量化 |
