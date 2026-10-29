# RAG 知识库技术方案

> 后台管理系统的知识库（检索增强生成，Retrieval-Augmented Generation）模块：把上传的 PDF / Word / TXT / Markdown 文档解析、切块、向量化后存入本地向量库，AI 助手回答时先检索相关片段、再注入 prompt，让回答"有据可依"。
>
> 原则：**越简单越好** —— 嵌入式向量库（零额外服务）、复用已有 `openai` SDK 调 embedding、解析异常一律降级、前后端各一个业务文件。

## 一、RAG 到底做了什么

大模型本身不知道你私有的文档。RAG 的做法是：**在提问时，先把"最相关的原文片段"从知识库里捞出来，和问题一起丢给模型**。

整体是一条"离线建库 + 在线检索"的双链路：

```
上传阶段（离线，一次性）：文件 → 解析成纯文本 → 切成小片段 → 每片算一个向量 → 存进 Chroma
问答阶段（在线，每次提问）：问题 → 算向量 → 在 Chroma 里找最像的 N 片 → 拼进 system prompt → 交给 DeepSeek
```

一句话区分两条链路：**上传链路负责"读进库"，问答链路负责"查出来用"**，二者通过 Chroma 里的向量衔接。

## 二、引入的工具与依赖

| 依赖 | 用途 | 说明 |
|---|---|---|
| `chromadb` | 本地向量库 | 嵌入式 `PersistentClient`，数据落盘到 `Back-adminManage/chroma_data/`，**不需要额外起服务** |
| `pypdf` | PDF 解析 | 逐页 `extract_text()` |
| `python-docx` | Word(.docx) 解析 | 逐段落取 `paragraph.text` |
| `openai`（官方 SDK） | 文本向量化 | 复用 AI 助手已有的 SDK，`base_url` 指向阿里云百炼 DashScope 的 OpenAI 兼容端点 |

- 向量模型：`text-embedding-v3`，**输出维度 1024**，与 Chroma 集合保持一致。
- 相似度：Chroma 集合配置 `hnsw:space = cosine`，距离经 `1 - distance` 换算为相似度。
- 想换成本地 BGE 模型：只需保持 `embed_texts(texts) -> list[list[float]]` 的输入输出结构不变，即可无侵入替换（见 `app/rag.py` 头部注释）。

> 为什么选 Chroma 而不是 Milvus/pgvector：项目目标是"零运维"。Chroma 嵌入式进程内运行、随文件夹持久化，开发机上 `pip install` 后开箱即用。

## 三、总体流程

### 3.1 上传 / 建库链路

```
前端选择文件
   → POST /api/knowledge/documents（FormData）
   → 后端落盘到 uploads/knowledge/{uuid}.{ext}，写一条 knowledge_documents 记录（status=processing）
   → 立即返回，前端拿到 processing 状态
   → FastAPI BackgroundTasks 后台执行：
         parse_document()  解析为纯文本
         split_text()      切块
         embed_texts()     批量向量化
         index_document()  写入 Chroma（先删旧向量保证幂等）
         status = ready / failed(+error)
   → 前端轮询 GET /documents，看到不再有 processing 即停止
```

### 3.2 问答 / 检索链路

```
用户提问
   → POST /api/agent/chat（use_rag = true）
   → 取最后一条用户消息作为检索 query
   → retrieve()：query 向量化 → Chroma top-k → [{content, filename, doc_id, score}]
   → 命中则 build_context() 拼成"参考资料"，注入 system prompt
   → 先推 SSE 事件 sources（引用来源）给前端
   → 再调用 DeepSeek 流式产出正文（chunk / reasoning 事件）
```

关键设计：**检索失败或未命中都返回空列表**，对话照常以普通模式进行，绝不因为知识库问题中断回答（降级优先）。

## 四、后端设计

### 4.1 文件职责

| 文件 | 职责 |
|---|---|
| `app/rag.py` | RAG 核心服务：解析 / 切块 / 向量化 / Chroma 增删查。**唯一对外暴露** `parse_document`、`split_text`、`embed_texts`、`index_document`、`delete_document_vectors`、`retrieve`、`build_context` |
| `app/routers/knowledge.py` | HTTP 编排层：上传 / 列表 / 预览 / 删除 / 重建索引 / 检索测试。只做参数校验与状态流转，真正的算法全在 `rag.py` |
| `app/routers/agent.py` | 对话接口，`use_rag=true` 时调用 `retrieve` + `build_context` 注入 prompt，并经 `sources` 事件回传引用 |
| `app/models.py` | `KnowledgeDocument` 表模型 |
| `app/config.py` | 向量化 / Chroma / 切块 / 检索相关配置 |

### 4.2 数据模型 `knowledge_documents`

| 字段 | 类型 | 说明 |
|---|---|---|
| id | BIGINT 主键 | 文档 id |
| filename | VARCHAR(255) | 原始文件名（展示 + 来源标注） |
| file_path | VARCHAR(500) | 落盘相对路径 `/uploads/knowledge/xxx`，可直接静态访问 |
| file_type | VARCHAR(20) | `pdf` / `docx` / `txt` / `md` |
| size | INT | 字节数 |
| chunk_count | INT | 切片数量 |
| status | VARCHAR(20) | `processing` / `ready` / `failed` |
| error | VARCHAR(500) | 失败原因 |
| create_time / update_time | DATETIME | 时间戳 |

> **MySQL 只存元数据，切片文本与向量都在 Chroma**（`metadata` 里冗余存 `doc_id` / `filename` / `chunk_index`）。这样删除/检索时以 `doc_id` 过滤即可，无需回查数据库。

### 4.3 核心算法（`app/rag.py`）

**解析 `parse_document(path, file_type)`**
- `pdf → _parse_pdf` / `docx → _parse_docx` / 其余 → `_parse_text`（UTF-8，`errors=ignore`）。
- 结果为空白时抛 `ValueError("文档内容为空或无法提取文本...")`，由后台任务写入 `status=failed`。

**切块 `split_text(text)`（段落优先的策略）**
1. 归一化：`\r\n → \n`、压缩连续空格/制表符、把 3 个以上换行压成 2 个。
2. 按空行切段落；若整篇没有空行，退化为按行切。
3. 超长段落按 `chunk_size` 硬切，步进为 `chunk_size - overlap`（保留重叠）。
4. 相邻小段落合并到接近 `chunk_size`，新块**携带上一块尾部 `overlap` 个字符**，保留跨块上下文。

**向量化 `embed_texts(texts)`**
- 懒加载 `AsyncOpenAI` 客户端（`api_key` 从 `DASHSCOPE_API_KEY` 读）。
- 按 `EMBEDDING_BATCH_SIZE`（默认 10）分批调用，按 `index` 排序后返回与输入等长的向量列表。

**写入 / 检索**
- `index_document()`：`id` 形如 `doc{id}_c{i}`，先用 `delete_document_vectors()` 清旧向量再 `upsert`，保证重建幂等。
- `retrieve()`：`collection.count()==0` 直接返回空；否则 query 向量化 + `query(n_results=top_k, include=[documents, metadatas, distances])`，把 cosine 距离换算成 `score = 1 - distance`。
- **整个 `retrieve` 用 try/except 包裹**：任何异常都 `return []` 并告警，绝不上抛。
- `build_context(items)`：拼成 `[资料1] 来源：xxx\n内容...` 的文本块。

### 4.4 接口一览

均需 JWT 鉴权（`Authorization: Bearer <token>`）。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/knowledge/documents` | 文档列表（按 id 倒序） |
| POST | `/api/knowledge/documents` | 上传文档，落盘 + 建记录 + 提交后台索引，201 返回 |
| GET | `/api/knowledge/documents/{id}/content` | **文档预览**：实时解析源文件，返回全文 + 切片 + 原文地址 |
| POST | `/api/knowledge/documents/{id}/reindex` | 重建单篇索引 |
| POST | `/api/knowledge/reindex-all` | 重建全部索引 |
| DELETE | `/api/knowledge/documents/{id}` | 删除记录 + Chroma 向量 + 磁盘文件 |
| POST | `/api/knowledge/search` | 检索测试，返回命中片段与相似度 |

**预览接口返回结构**（`GET .../content`）：

```json
{
  "id": 1,
  "filename": "红烧肉做法.pdf",
  "file_type": "pdf",
  "url": "/uploads/knowledge/xxxx.pdf",
  "content": "解析出的全文……",
  "chunks": ["切片1……", "切片2……"],
  "chunk_count": 12
}
```

> 注意：预览**不读 Chroma**（向量库中只有切片文本、没有全文），而是按需重新解析磁盘原文件，这样能同时给出"全文 + 切片"，且与索引时的解析结果一致。源文件丢失时返回 404，解析失败返回 400 并带原因。

### 4.5 为什么用 BackgroundTasks

解析 + 向量化要调用外部 embedding 接口，耗时可能十几秒；若同步执行，上传接口会长时间阻塞。因此上传只做"落盘 + 建记录"，索引放进 `BackgroundTasks` 后台执行。

- 后台任务内**新建独立 DB session**（`SessionLocal()`），不复用请求 session（请求结束后 session 已关闭）。
- 任务内所有异常被捕获，写进 `status=failed` + `error`，不向上抛出。
- 前端通过轮询列表感知进度。

## 五、前端设计

### 5.1 文件职责

| 文件 | 职责 |
|---|---|
| `src/api/knowledge.js` | 知识库接口封装（axios 实例，`baseURL: /api`） |
| `src/views/knowledge/KnowledgeManage.vue` | 知识库管理页：上传（按钮 + 拖拽）、统计卡片、文档列表、预览入口、轮询刷新 |
| `src/views/knowledge/DocumentPreviewDialog.vue` | 文档预览弹窗：解析文本 / 切片 / 原文 三页签 |
| `src/views/knowledge/KnowledgeSearch.vue` | 检索测试面板：输入问题查看命中片段与相似度 |

### 5.2 接口封装

```js
listDocuments()                       // GET  /knowledge/documents
uploadDocument(file, onProgress)      // POST /knowledge/documents（FormData，超时 120s）
deleteDocument(id)                    // DELETE
reindexDocument(id) / reindexAll()    // 重建索引
searchKnowledge(query, topK)          // POST /knowledge/search
getDocumentContent(id)                // GET  .../content（解析较慢，超时 30s）
```

### 5.3 管理页交互

- **上传**：`el-upload` 自定义 `http-request`，前端先做扩展名（`.pdf/.docx/.txt/.md/.markdown`）与大小（≤20MB）校验。
- **进度感知**：`syncPoll()` 检查列表里是否还有 `processing`，有则每 3s 拉一次列表，全部就绪后自动停表（`onBeforeUnmount` 里清理定时器）。
- **操作列**：预览 / 重建 / 删除；`failed` 状态额外显示警告图标 + 悬浮提示 `error` 原因。
- **删除**：`ElMessageBox.confirm` 二次确认（提示会一并清理向量，不可恢复）。

### 5.4 预览弹窗（本次新增）

点击列表「预览」→ 打开 `DocumentPreviewDialog`，三个页签：

| 页签 | 内容 | 实现 |
|---|---|---|
| 解析文本 | AI 实际"读"到的纯文本 | 打开时调 `getDocumentContent(id)`，`<pre>` 展示，可滚动 |
| 切片 (n) | 检索的最小单位，含编号与字数 | 渲染 `chunks` 数组，方便核对切块质量 |
| 原文 | 原始文件 | PDF / TXT / MD 用 `<iframe :src="url">` 由浏览器原生渲染；docx 无法直接渲染，提示改用「下载原文」 |

- 弹窗打开（`@open`）时才发请求，避免列表加载即产生 N 个解析请求；每次打开重置 `activeTab` 与缓存。
- 右上角「下载原文」直接指向静态地址 `/uploads/knowledge/xxx`（Vite 已把 `/uploads` 代理到后端）。
- 让用户能同时看到"原文 / 解析结果 / 切片结果"，是排查"上传了却检索不到"问题时最直接的手段。

## 六、配置项（`app/config.py`）

| 变量 | 默认 | 说明 |
|---|---|---|
| `DASHSCOPE_API_KEY` | 无默认值 | 百炼 embedding key，未配置时向量化直接报错 |
| `EMBEDDING_BASE_URL` | `https://dashscope.aliyuncs.com/compatible-mode/v1` | OpenAI 兼容端点 |
| `EMBEDDING_MODEL` | `text-embedding-v3` | 向量模型 |
| `EMBEDDING_DIM` | `1024` | 向量维度 |
| `EMBEDDING_BATCH_SIZE` | `10` | 每批向量化条数 |
| `CHROMA_DIR` | `Back-adminManage/chroma_data` | 向量库持久化目录 |
| `CHROMA_COLLECTION` | `knowledge` | 集合名 |
| `KNOWLEDGE_DIR` | `uploads/knowledge` | 原始文件目录（在 `/uploads` 静态目录下，可直接下载） |
| `CHUNK_SIZE` | `500` | 切片目标长度（字符） |
| `CHUNK_OVERLAP` | `80` | 相邻切片重叠长度 |
| `RAG_TOP_K` | `4` | 每次检索返回条数 |

## 七、如何应用：一次完整的功能开发步骤

以"新增一种可上传格式（如 csv）"为例，标准改动路径：

1. **允许上传**：`app/routers/knowledge.py` 的 `_ALLOWED_EXT` 加 `.csv`；前端 `KnowledgeManage.vue` 的 `acceptExt` / `allowExt` 同步加。
2. **支持解析**：在 `app/rag.py` 加 `_parse_csv()`，并在 `parse_document()` 的类型分支里接上。
3. **无需改动切块 / 向量化 / 检索**：只要 `parse_document` 输出纯文本，后续链路自动兼容（这正是分层的意义）。
4. **前端类型样式**：`KnowledgeManage.vue` 与 `DocumentPreviewDialog.vue` 的 `.ext-xxx` 徽标样式补一个即可。
5. **验证**：上传一个样例 → 列表状态变 `ready` → 用「预览」确认解析与切片 → 在「检索测试」输入关键词看能否命中。

### 7.1 本地运行

**不推荐**临时 `set` 环境变量（终端一关就丢，重启后检索会静默降级）。推荐用 `.env`：

```powershell
# 1) 首次：复制模板并填入自己的百炼 Key（.env 已被 .gitignore 忽略）
cd Back-adminManage
Copy-Item .env.example .env
# 编辑 .env，填 DASHSCOPE_API_KEY=sk-xxxx

# 2) 启动后端（Back-adminManage/，虚拟环境 venv）
venv\Scripts\activate
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# 3) 前端（Front-adminManage/）
npm run dev                          # http://localhost:5173
```

- `app/config.py` 启动时自动加载 `Back-adminManage/.env`（其次项目根 `.env`），`override=False`，已存在的系统环境变量优先。
- 未配置 `DASHSCOPE_API_KEY` 时，`main.py` 启动会打印明确告警，检索会降级为普通对话。
- `chroma_data/` 与 `uploads/knowledge/` 都会自动创建（`main.py` 启动时 `os.makedirs`）。

## 八、常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 状态一直 `processing` | 后台任务还在跑 embedding（网络慢）或进程被重启 | 稍等；长时间不动点「重建」重试 |
| 状态 `failed` | 扫描版 PDF / 加密文件提取不到文本；或 `DASHSCOPE_API_KEY` 未配置 | 看 `error` 字段；扫描件需先 OCR；补 key 后「重建」 |
| 上传成功但检索不到 | 切片质量差 / 用词差异大 / top_k 太小 | 用「预览」核对解析文本与切片；换关键词；调大 `RAG_TOP_K` |
| 对话完全没引用 | embedding 或 Chroma 异常，`retrieve` 已降级为空 | 看后端日志 `知识库检索失败，降级为普通对话` |
| 换 embedding 模型后检索错乱 | 维度变化但旧向量未清 | 换模型后需「重建全部索引」，必要时删除 `chroma_data/` 重来 |

## 九、扩展点

- **换向量模型**：保持 `embed_texts` 出入参结构，替换其内部实现（如接本地 BGE / ONNX）。
- **换向量库**：`rag.py` 的 Chroma 调用集中在 `_get_collection` / `index_document` / `delete_document_vectors` / `retrieve` 四处，替换为 pgvector 等只需改这几处。
- **重排序（Rerank）**：在 `retrieve()` 拿到候选后接一次 rerank，再 `build_context`，即可提升精度。
- **引用溯源**：`sources` 事件已把 `doc_id` / `filename` / `score` 传到前端，可进一步点开定位到原文位置（对应「预览」能力）。
- **同步/增量更新**：目前是"上传即建库、删除即清库"的全量思路；如需外部数据源同步，可在 `_index_document_task` 外层加个调度。
