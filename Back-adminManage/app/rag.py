"""RAG 知识库核心服务：文档解析 -> 切块 -> 向量化 -> Chroma 增删查。

对外只暴露 parse_document / split_text / embed_texts / index_document /
delete_document_vectors / retrieve，路由层与 agent 模块均只依赖这些函数。

向量化统一走 OpenAI 兼容的 embeddings 接口（默认阿里云百炼 DashScope
text-embedding-v3），复用项目已有的 openai SDK；若要换成本地 BGE 模型，
只需保持 embed_texts 的输入输出结构不变，即可无侵入替换。
"""

from __future__ import annotations

import logging
import os
import re

from openai import AsyncOpenAI

from .config import (
    CHROMA_COLLECTION,
    CHROMA_DIR,
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    EMBEDDING_API_KEY,
    EMBEDDING_BASE_URL,
    EMBEDDING_BATCH_SIZE,
    EMBEDDING_MODEL,
    RAG_TOP_K,
)

logger = logging.getLogger("app.rag")

# 支持解析的文件类型 -> 扩展名映射
SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md", ".markdown"}

_client: AsyncOpenAI | None = None
_collection = None


# --------------------------------------------------------------------------- #
# 解析：把上传的文件转成纯文本
# --------------------------------------------------------------------------- #
def _parse_pdf(path: str) -> str:
    from pypdf import PdfReader

    reader = PdfReader(path)
    pages = [(page.extract_text() or "") for page in reader.pages]
    return "\n\n".join(p.strip() for p in pages if p.strip())


def _parse_docx(path: str) -> str:
    from docx import Document

    document = Document(path)
    paragraphs = [p.text.strip() for p in document.paragraphs if p.text.strip()]
    return "\n\n".join(paragraphs)


def _parse_text(path: str) -> str:
    with open(path, "r", encoding="utf-8", errors="ignore") as fp:
        return fp.read()


def parse_document(path: str, file_type: str) -> str:
    """按文件类型解析为纯文本。file_type 为不含点的扩展名（pdf/docx/txt/md）。"""
    ext = (file_type or "").lower().lstrip(".")
    if ext == "pdf":
        text = _parse_pdf(path)
    elif ext in ("docx", "doc"):
        text = _parse_docx(path)
    else:
        text = _parse_text(path)

    if not text or not text.strip():
        raise ValueError("文档内容为空或无法提取文本，请确认文件不是扫描件/加密文件")
    return text


# --------------------------------------------------------------------------- #
# 切块：段落优先，超长段落硬切，相邻块保留重叠
# --------------------------------------------------------------------------- #
def split_text(
    text: str,
    chunk_size: int = CHUNK_SIZE,
    overlap: int = CHUNK_OVERLAP,
) -> list[str]:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        return []

    # 1) 按空行切成段落；若整篇没有空行则退化为按行
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if len(paragraphs) <= 1:
        paragraphs = [line.strip() for line in text.split("\n") if line.strip()]

    # 2) 超长段落按 chunk_size 硬切，步进退掉 overlap
    units: list[str] = []
    step = max(chunk_size - overlap, 1)
    for para in paragraphs:
        if len(para) <= chunk_size:
            units.append(para)
            continue
        for start in range(0, len(para), step):
            units.append(para[start:start + chunk_size])
            if start + chunk_size >= len(para):
                break

    # 3) 相邻小段落合并到接近 chunk_size，新块携带上一块尾部以保留上下文
    chunks: list[str] = []
    buf = ""
    for unit in units:
        if not buf:
            buf = unit
        elif len(buf) + len(unit) + 1 <= chunk_size:
            buf = f"{buf}\n{unit}"
        else:
            chunks.append(buf)
            tail = buf[-overlap:] if overlap > 0 else ""
            buf = f"{tail}\n{unit}" if tail else unit
    if buf:
        chunks.append(buf)
    return chunks


# --------------------------------------------------------------------------- #
# 向量化：复用 openai SDK 调 OpenAI 兼容 embeddings，批量提交
# --------------------------------------------------------------------------- #
def _get_client() -> AsyncOpenAI:
    global _client
    if _client is None:
        if not EMBEDDING_API_KEY:
            raise RuntimeError(
                "未配置 DASHSCOPE_API_KEY 环境变量，无法进行文本向量化"
            )
        _client = AsyncOpenAI(
            api_key=EMBEDDING_API_KEY,
            base_url=EMBEDDING_BASE_URL,
        )
    return _client


async def embed_texts(texts: list[str]) -> list[list[float]]:
    """批量向量化：按 EMBEDDING_BATCH_SIZE 分批调用，返回与输入等长的向量列表。"""
    if not texts:
        return []
    client = _get_client()
    vectors: list[list[float]] = []
    for i in range(0, len(texts), EMBEDDING_BATCH_SIZE):
        batch = texts[i:i + EMBEDDING_BATCH_SIZE]
        resp = await client.embeddings.create(model=EMBEDDING_MODEL, input=batch)
        ordered = sorted(resp.data, key=lambda item: item.index)
        vectors.extend([item.embedding for item in ordered])
    return vectors


# --------------------------------------------------------------------------- #
# Chroma：懒加载 PersistentClient，显式传入向量，不走默认 embedding function
# --------------------------------------------------------------------------- #
def _get_collection():
    global _collection
    if _collection is None:
        import chromadb

        os.makedirs(CHROMA_DIR, exist_ok=True)
        client = chromadb.PersistentClient(path=CHROMA_DIR)
        _collection = client.get_or_create_collection(
            name=CHROMA_COLLECTION,
            metadata={"hnsw:space": "cosine"},
        )
    return _collection


def index_document(
    doc_id: int,
    filename: str,
    chunks: list[str],
    vectors: list[list[float]],
) -> None:
    """写入文档切片向量；写入前先清空该文档旧切片，保证重建幂等。"""
    if not chunks:
        return
    delete_document_vectors(doc_id)
    collection = _get_collection()
    ids = [f"doc{doc_id}_c{i}" for i in range(len(chunks))]
    metadatas = [
        {"doc_id": int(doc_id), "filename": filename, "chunk_index": i}
        for i in range(len(chunks))
    ]
    collection.upsert(
        ids=ids,
        documents=chunks,
        embeddings=vectors,
        metadatas=metadatas,
    )


def delete_document_vectors(doc_id: int) -> None:
    """删除某文档的全部向量，异常不抛出（避免影响主流程）。"""
    try:
        collection = _get_collection()
        collection.delete(where={"doc_id": int(doc_id)})
    except Exception as exc:  # noqa: BLE001 - 清理失败仅告警，不阻断
        logger.warning("删除文档向量失败 doc_id=%s: %s", doc_id, exc)


def collection_count() -> int:
    """当前向量库切片总数，异常时返回 0。"""
    try:
        return int(_get_collection().count())
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取向量库数量失败: %s", exc)
        return 0


# --------------------------------------------------------------------------- #
# 检索：异常一律返回空列表，由调用方降级为普通对话
# --------------------------------------------------------------------------- #
async def retrieve(query: str, top_k: int = RAG_TOP_K) -> list[dict]:
    """返回 [{content, filename, doc_id, score}]；任何异常都返回空列表。"""
    query = (query or "").strip()
    if not query:
        return []
    try:
        collection = _get_collection()
        if collection.count() == 0:
            return []
        vectors = await embed_texts([query])
        if not vectors:
            return []
        result = collection.query(
            query_embeddings=vectors,
            n_results=top_k,
            include=["documents", "metadatas", "distances"],
        )
    except Exception as exc:  # noqa: BLE001 - 检索失败必须降级，不中断对话
        logger.warning("知识库检索失败，降级为普通对话：%s", exc)
        return []

    documents = (result.get("documents") or [[]])[0]
    metadatas = (result.get("metadatas") or [[]])[0]
    distances = (result.get("distances") or [[]])[0]

    items: list[dict] = []
    for doc, meta, dist in zip(documents, metadatas, distances):
        meta = meta or {}
        items.append(
            {
                "content": doc or "",
                "filename": meta.get("filename", ""),
                "doc_id": meta.get("doc_id"),
                # cosine 距离 -> 相似度
                "score": round(1 - float(dist), 4),
            }
        )
    return items


def build_context(items: list[dict]) -> str:
    """把检索命中片段拼成可注入 system prompt 的参考资料文本。"""
    if not items:
        return ""
    lines = []
    for idx, item in enumerate(items, start=1):
        lines.append(f"[资料{idx}] 来源：{item.get('filename', '未知')}\n{item.get('content', '')}")
    return "\n\n".join(lines)
