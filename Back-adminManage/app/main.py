import logging
import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .config import CHROMA_DIR, EMBEDDING_API_KEY, KNOWLEDGE_DIR, UPLOAD_DIR
from .routers import agent, agent_langchain, articles, auth, knowledge, users

app = FastAPI(title="Admin Manage API", version="1.0.0")

logger = logging.getLogger("app.main")

if not EMBEDDING_API_KEY:
    logger.warning(
        "未配置 DASHSCOPE_API_KEY：知识库上传后的向量化与检索都将失败。"
        "请在 Back-adminManage/.env 中配置（可复制 .env.example 为 .env）后重启服务。"
    )

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(articles.router)
app.include_router(agent.router)
app.include_router(agent_langchain.router)
app.include_router(knowledge.router)

os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(KNOWLEDGE_DIR, exist_ok=True)
os.makedirs(CHROMA_DIR, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")


@app.get("/api/health")
def health():
    return {"status": "ok"}
