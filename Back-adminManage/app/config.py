import base64
import hashlib
import os

# 启动时自动加载 .env（先 Back-adminManage/.env，再项目根 .env），
# 让本地密钥（DASHSCOPE_API_KEY 等）不必每次手动设置环境变量。
# load_dotenv 默认 override=False：已存在的系统环境变量优先，不会被文件覆盖。
try:
    from dotenv import load_dotenv
except ImportError:  # 未安装 python-dotenv 时静默跳过，仅依赖系统环境变量
    load_dotenv = None

if load_dotenv is not None:
    _ENV_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # Back-adminManage
    _ = load_dotenv(os.path.join(_ENV_BASE_DIR, ".env"))
    _ = load_dotenv(os.path.join(os.path.dirname(_ENV_BASE_DIR), ".env"))  # 项目根

# ---- 数据库 ----
DB_HOST = os.environ.get("DB_HOST", "127.0.0.1")
DB_PORT = int(os.environ.get("DB_PORT", "3306"))
DB_USER = os.environ.get("DB_USER", "root")
DB_PASSWORD = os.environ.get("DB_PASSWORD", "root1234567")
DB_NAME = os.environ.get("DB_NAME", "managedata_base")

DATABASE_URL = (
    f"mysql+pymysql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/"
    f"{DB_NAME}?charset=utf8mb4"
)

# ---- JWT ----
JWT_SECRET = os.environ.get("JWT_SECRET", "admin-manage-secret-key-please-change")
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_HOURS = 24

# ---- 密码可逆加密（Fernet）----
# 需求要求前端可切换显示明文密码，故采用可逆加密而非单向哈希
def _derive_fernet_key() -> str:
    return base64.urlsafe_b64encode(
        hashlib.sha256(b"admin-manage-fernet-key-v1").digest()
    ).decode()

FERNET_KEY = os.environ.get("FERNET_KEY", _derive_fernet_key())

# ---- 上传目录 ----
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")

# ---- Redis 缓存 ----
REDIS_HOST = os.environ.get("REDIS_HOST", "127.0.0.1")
REDIS_PORT = int(os.environ.get("REDIS_PORT", "6379"))
REDIS_DB = int(os.environ.get("REDIS_DB", "0"))
REDIS_PASSWORD = os.environ.get("REDIS_PASSWORD", None) or None
REDIS_DECODE_RESPONSES = True
REDIS_STATS_TTL = int(os.environ.get("REDIS_STATS_TTL", "3600"))

# ---- RAG 知识库 / 向量检索 ----
# Embedding 走 OpenAI 兼容端点（默认阿里云百炼 DashScope），可整体替换为任意兼容服务。
# 想换成本地 BGE 模型时，只要保持 embed_texts 的输出结构不变即可无侵入替换。
EMBEDDING_API_KEY = os.environ.get("DASHSCOPE_API_KEY", "")
EMBEDDING_BASE_URL = os.environ.get(
    "EMBEDDING_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
)
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "text-embedding-v3")
EMBEDDING_DIM = int(os.environ.get("EMBEDDING_DIM", "1024"))
EMBEDDING_BATCH_SIZE = int(os.environ.get("EMBEDDING_BATCH_SIZE", "10"))

# Chroma 本地持久化目录（嵌入式，零额外服务）
CHROMA_DIR = os.environ.get("CHROMA_DIR", os.path.join(BASE_DIR, "chroma_data"))
CHROMA_COLLECTION = os.environ.get("CHROMA_COLLECTION", "knowledge")

# 知识库文档原始文件目录（位于 /uploads 静态目录下，可直接下载）
KNOWLEDGE_DIR = os.environ.get("KNOWLEDGE_DIR", os.path.join(UPLOAD_DIR, "knowledge"))

# 文本切块与检索参数
CHUNK_SIZE = int(os.environ.get("CHUNK_SIZE", "500"))
CHUNK_OVERLAP = int(os.environ.get("CHUNK_OVERLAP", "80"))
RAG_TOP_K = int(os.environ.get("RAG_TOP_K", "4"))
