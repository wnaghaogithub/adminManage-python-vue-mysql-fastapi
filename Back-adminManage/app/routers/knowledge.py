"""知识库路由：文档上传 / 列表 / 删除 / 重建索引 / 检索测试。

索引（解析 + 切块 + 向量化 + 入 Chroma）放在 FastAPI BackgroundTasks 中执行，
接口立即返回 "processing" 状态，前端轮询列表获取进度。后台任务内新建 DB session，
不复用请求 session（请求结束后 session 已关闭）。

原则：越简单越好，本文件只做编排，真正的解析/切块/向量化/检索逻辑都在 app/rag.py。
"""

import logging
import os
import shutil
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..config import EMBEDDING_API_KEY, KNOWLEDGE_DIR, RAG_TOP_K
from ..database import SessionLocal, get_db
from ..models import Admin, KnowledgeDocument
from ..rag import (
    collection_count,
    delete_document_vectors,
    embed_texts,
    index_document,
    parse_document,
    retrieve,
    split_text,
)
from .auth import get_current_admin

logger = logging.getLogger("app.knowledge")

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])

# 允许上传的文档类型（扩展名 -> 是否支持）
_ALLOWED_EXT = {".pdf", ".docx", ".txt", ".md", ".markdown"}


class SearchRequest(BaseModel):
    query: str
    top_k: int = 0  # 0 表示使用配置默认值


def _to_out(doc: KnowledgeDocument) -> dict:
    """ORM -> 前端字典；url 为可直接访问的静态地址。"""
    return {
        "id": doc.id,
        "filename": doc.filename,
        "url": doc.file_path,
        "file_type": doc.file_type,
        "size": doc.size,
        "chunk_count": doc.chunk_count,
        "status": doc.status,
        "error": doc.error,
        "create_time": doc.create_time,
        "update_time": doc.update_time,
    }


def _disk_path(file_path: str) -> str:
    """静态 URL 路径 -> 磁盘实际路径（文件名由后端生成，basename 安全）。"""
    return os.path.join(KNOWLEDGE_DIR, os.path.basename(file_path or ""))


async def _index_document_task(doc_id: int) -> None:
    """后台索引任务：解析 -> 切块 -> 向量化 -> 写入 Chroma -> 更新状态。

    任何异常都写入 status=failed + error，不向上抛出。
    """
    with SessionLocal() as db:
        doc = db.query(KnowledgeDocument).get(doc_id)
        if not doc:
            return
        try:
            text = parse_document(_disk_path(doc.file_path), doc.file_type)
            chunks = split_text(text)
            if not chunks:
                raise ValueError("未能从文档中切分出有效内容")
            vectors = await embed_texts(chunks)
            if len(vectors) != len(chunks):
                raise ValueError("向量化结果数量与切片数量不一致")
            index_document(doc.id, doc.filename, chunks, vectors)
            doc.chunk_count = len(chunks)
            doc.status = "ready"
            doc.error = ""
            logger.info("文档索引完成 doc_id=%s chunks=%s", doc.id, len(chunks))
        except Exception as exc:  # noqa: BLE001 - 后台任务需吞掉异常并记录状态
            doc.status = "failed"
            doc.error = str(exc)[:480]
            logger.warning("文档索引失败 doc_id=%s: %s", doc.id, exc)
        db.commit()


@router.get("/documents")
def list_documents(db: Session = Depends(get_db), _: Admin = Depends(get_current_admin)):
    """文档列表（按上传时间倒序）。"""
    docs = db.query(KnowledgeDocument).order_by(KnowledgeDocument.id.desc()).all()
    return [_to_out(d) for d in docs]


@router.get("/status")
def knowledge_status(_: Admin = Depends(get_current_admin)):
    """知识库运行状态：向量化 Key 是否就绪、向量库切片数量。"""
    return {
        "embedding_ready": bool(EMBEDDING_API_KEY),
        "collection_count": collection_count(),
        "top_k": RAG_TOP_K,
    }


@router.get("/documents/{doc_id}/content")
def get_document_content(
    doc_id: int,
    db: Session = Depends(get_db),
    _: Admin = Depends(get_current_admin),
):
    """文档预览：实时解析源文件，返回全文、切片列表与原文地址。

    不读 Chroma（向量库里只有切片文本、没有全文），而是按需重新解析磁盘原文件，
    保证预览内容与索引时的解析结果一致。PDF 由前端用 iframe 直接渲染原文，
    这里返回的 url 即静态可访问地址。
    """
    doc = db.query(KnowledgeDocument).get(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")

    path = _disk_path(doc.file_path)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="源文件已丢失，请重新上传或重建索引")

    try:
        text = parse_document(path, doc.file_type)
        chunks = split_text(text)
    except Exception as exc:  # noqa: BLE001 - 解析失败返回 400 由前端提示
        raise HTTPException(status_code=400, detail=f"文档解析失败：{exc}") from exc

    return {
        "id": doc.id,
        "filename": doc.filename,
        "file_type": doc.file_type,
        "url": doc.file_path,
        "content": text,
        "chunks": chunks,
        "chunk_count": len(chunks),
    }


@router.post("/documents", status_code=201)
async def upload_document(
    background: BackgroundTasks,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    _: Admin = Depends(get_current_admin),
):
    """上传文档：落盘 -> 建记录（processing）-> 提交后台索引任务。"""
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in _ALLOWED_EXT:
        raise HTTPException(status_code=400, detail="仅支持 PDF / Word / TXT / Markdown 文档")

    os.makedirs(KNOWLEDGE_DIR, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{ext}"
    with open(os.path.join(KNOWLEDGE_DIR, stored_name), "wb") as out:
        shutil.copyfileobj(file.file, out)

    doc = KnowledgeDocument(
        filename=file.filename or stored_name,
        file_path=f"/uploads/knowledge/{stored_name}",
        file_type=ext.lstrip("."),
        size=os.path.getsize(os.path.join(KNOWLEDGE_DIR, stored_name)),
        status="processing",
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    background.add_task(_index_document_task, doc.id)
    return _to_out(doc)


@router.post("/documents/{doc_id}/reindex")
def reindex_document(
    doc_id: int,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    _: Admin = Depends(get_current_admin),
):
    """对单篇文档重建索引（先清向量再重新写入，幂等）。"""
    doc = db.query(KnowledgeDocument).get(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")
    doc.status = "processing"
    doc.error = ""
    db.commit()
    background.add_task(_index_document_task, doc.id)
    return _to_out(doc)


@router.post("/reindex-all")
def reindex_all(
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    _: Admin = Depends(get_current_admin),
):
    """重建全部文档索引。"""
    docs = db.query(KnowledgeDocument).all()
    for doc in docs:
        doc.status = "processing"
        doc.error = ""
    db.commit()
    for doc in docs:
        background.add_task(_index_document_task, doc.id)
    return {"message": f"已提交 {len(docs)} 篇文档重建索引", "total": len(docs)}


@router.delete("/documents/{doc_id}")
def delete_document(
    doc_id: int,
    db: Session = Depends(get_db),
    _: Admin = Depends(get_current_admin),
):
    """删除文档：同步清理 Chroma 向量与磁盘文件。"""
    doc = db.query(KnowledgeDocument).get(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")
    delete_document_vectors(doc_id)
    try:
        os.remove(_disk_path(doc.file_path))
    except OSError as exc:
        logger.warning("删除文档文件失败 doc_id=%s: %s", doc_id, exc)
    db.delete(doc)
    db.commit()
    return {"message": "删除成功"}


@router.post("/search")
async def search_knowledge(
    payload: SearchRequest,
    _: Admin = Depends(get_current_admin),
):
    """检索测试：返回命中的知识片段、来源与相似度。"""
    items = await retrieve(payload.query, top_k=payload.top_k or RAG_TOP_K)
    return {"items": items}
