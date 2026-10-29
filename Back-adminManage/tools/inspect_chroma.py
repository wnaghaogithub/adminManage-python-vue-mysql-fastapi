#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Chroma 知识库查看工具（只读，不改动任何数据）。

直接在终端里读嵌入式向量库目录（app.config.CHROMA_DIR），
不需要启动 `chroma run` 服务，也不会和后端进程抢文件。

用法（在 Back-adminManage 目录下执行）：

    venv\\Scripts\\python tools\\inspect_chroma.py                 # 概览：集合信息 + 按文档统计
    venv\\Scripts\\python tools\\inspect_chroma.py --docs          # 按文档统计切片数与 ID 范围
    venv\\Scripts\\python tools\\inspect_chroma.py --peek 5        # 查看前 5 条切片
    venv\\Scripts\\python tools\\inspect_chroma.py --doc-id 14     # 只看 doc_id=14 的切片
    venv\\Scripts\\python tools\\inspect_chroma.py --search 闭包   # 按原文关键词过滤（子串匹配）
    venv\\Scripts\\python tools\\inspect_chroma.py --peek 2 --full # 显示完整原文，不截断
    venv\\Scripts\\python tools\\inspect_chroma.py --embeddings    # 查看向量（维度/范数/首尾各 8 维）
    venv\\Scripts\\python tools\\inspect_chroma.py --embeddings --full  # 打印完整 1024 维向量

多个筛选条件可以组合使用，例如只看某篇文档里含某关键词的切片：

    venv\\Scripts\\python tools\\inspect_chroma.py --doc-id 14 --search 闭包 --full
"""

from __future__ import annotations

import argparse
import collections
import math
import os
import re
import sys

# 让脚本在任意工作目录下都能 import app.config
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BASE_DIR not in sys.path:
    sys.path.insert(0, _BASE_DIR)

# Windows 控制台默认 GBK，中文文件名/正文会乱码，这里强制 UTF-8 输出
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

from app.config import CHROMA_COLLECTION, CHROMA_DIR  # noqa: E402


# --------------------------------------------------------------------------- #
# 数据读取
# --------------------------------------------------------------------------- #
def _open_collection(name: str | None):
    """打开集合；不存在时列出可用集合并退出。"""
    try:
        import chromadb
    except ImportError:
        print("未安装 chromadb，请在项目 venv 中执行本脚本。", file=sys.stderr)
        raise SystemExit(1)

    client = chromadb.PersistentClient(path=CHROMA_DIR)
    wanted = name or CHROMA_COLLECTION
    try:
        return client.get_collection(wanted)
    except Exception:  # noqa: BLE001 - 统一转成友好提示
        names = [c.name for c in client.list_collections()]
        print(f"集合 '{wanted}' 不存在。当前可用集合：{names or '（空）'}", file=sys.stderr)
        print(f"向量库目录：{CHROMA_DIR}", file=sys.stderr)
        raise SystemExit(1)


def _fetch(
    col,
    doc_id: int | None = None,
    keyword: str | None = None,
    with_embeddings: bool = False,
) -> list[dict]:
    """按条件取切片，返回按 (doc_id, chunk_index) 排好序的字典列表。

    带 with_embeddings 时每条记录会多一个 "embedding" 字段（list[float] 或 None）。
    """
    kwargs: dict = {"include": ["documents", "metadatas"]}
    if with_embeddings:
        kwargs["include"].append("embeddings")
    if doc_id is not None:
        kwargs["where"] = {"doc_id": int(doc_id)}
    if keyword:
        kwargs["where_document"] = {"$contains": keyword}

    raw = col.get(**kwargs)
    ids = raw.get("ids") or []
    documents = raw.get("documents") or []
    metadatas = raw.get("metadatas") or []
    embeddings = raw.get("embeddings")

    items: list[dict] = []
    for pos, (cid, content, meta) in enumerate(zip(ids, documents, metadatas)):
        meta = meta or {}
        vector = None
        if embeddings is not None and pos < len(embeddings):
            vector = embeddings[pos]
        items.append(
            {
                "id": cid,
                "content": content or "",
                "doc_id": meta.get("doc_id"),
                "chunk_index": meta.get("chunk_index", _chunk_no(cid)),
                "filename": meta.get("filename", "未知"),
                "embedding": None if vector is None else [float(v) for v in vector],
            }
        )
    items.sort(key=lambda x: (x["doc_id"] is None, x["doc_id"], x["chunk_index"]))
    return items


def _chunk_no(cid: str) -> int:
    """从切片 ID（形如 doc14_c8）里取出末尾的切片序号。"""
    try:
        return int(str(cid).rsplit("_c", 1)[1])
    except (IndexError, ValueError):
        return 0


def _oneline(text: str, width: int) -> str:
    """把多行原文压成单行摘要，超长截断。"""
    text = re.sub(r"\s+", " ", (text or "").replace("\r\n", "\n")).strip()
    if width and len(text) > width:
        return text[:width] + " ..."
    return text


# --------------------------------------------------------------------------- #
# 输出
# --------------------------------------------------------------------------- #
def _print_header(col, name: str) -> None:
    try:
        count = col.count()
    except Exception as exc:  # noqa: BLE001
        count = f"读取失败（{exc}）"
    print("=" * 78)
    print(f"集合：{name}")
    print(f"目录：{CHROMA_DIR}")
    print(f"切片总数：{count}")
    print("=" * 78)


def _print_docs(items: list[dict], total: int | None = None) -> None:
    """按文档汇总：doc_id / 切片数 / ID 范围 / 文件名。"""
    groups: dict[tuple, list[dict]] = collections.defaultdict(list)
    for item in items:
        groups[(item["doc_id"], item["filename"])].append(item)

    if not groups:
        print("（没有匹配的数据）")
        return

    print(f"{'doc_id':>6}  {'切片数':>6}  {'ID 范围':<24}  文件名")
    print("-" * 78)
    grand = 0
    for (did, fname), rows in sorted(
        groups.items(), key=lambda kv: (kv[0][0] is None, kv[0][0])
    ):
        rows.sort(key=lambda x: x["chunk_index"])
        grand += len(rows)
        span = f"{rows[0]['id']} ~ {rows[-1]['id']}" if len(rows) > 1 else rows[0]["id"]
        print(f"{str(did):>6}  {len(rows):>6}  {span:<24}  {fname}")
    print("-" * 78)
    suffix = f"（全库共 {total} 个切片）" if total is not None and total != grand else ""
    print(f"合计 {len(groups)} 篇文档 / {grand} 个切片{suffix}")


def _print_embedding(vector: list[float] | None, full: bool = False, head: int = 8) -> None:
    """打印单条向量：维度、L2 范数、首尾若干维（full 时打印全部）。"""
    if vector is None:
        print("    embedding：（未取到，请确认 with include embeddings）")
        return

    dim = len(vector)
    norm = math.sqrt(sum(v * v for v in vector))
    print(f"    embedding: dim={dim}  L2范数={norm:.4f}")

    if full:
        print("    全部数值：" + ", ".join(f"{v:.6f}" for v in vector))
        return

    n = max(head, 0)
    if n == 0:
        return
    print("    前 %d 维: [%s, ...]" % (n, ", ".join(f"{v:+.6f}" for v in vector[:n])))
    if dim > n:
        print("    后 %d 维: [%s]" % (n, ", ".join(f"{v:+.6f}" for v in vector[-n:])))


def _print_records(
    items: list[dict],
    full: bool = False,
    width: int = 80,
    show_embedding: bool = False,
    embedding_head: int = 8,
) -> None:
    """逐条打印切片：ID、来源、切片序号、原文（可截断），可选打印向量。"""
    if not items:
        print("（没有匹配的数据）")
        return

    print(f"共 {len(items)} 条切片")
    print("-" * 78)
    for idx, item in enumerate(items, start=1):
        print(
            f"[{idx}] {item['id']}  doc_id={item['doc_id']}  "
            f"chunk={item['chunk_index']}  {item['filename']}"
        )
        content = item["content"] if full else _oneline(item["content"], width)
        for line in (content or "（空）").split("\n"):
            print(f"    {line}")
        if show_embedding:
            _print_embedding(item.get("embedding"), full=full, head=embedding_head)
        print()


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="inspect_chroma.py",
        description="查看 Chroma 知识库里的切片数据（只读）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("用法（", 1)[-1],
    )
    parser.add_argument("--collection", default=None, help="集合名，默认取 app.config.CHROMA_COLLECTION")
    parser.add_argument("--docs", action="store_true", help="按文档统计切片数与 ID 范围")
    parser.add_argument("--peek", type=int, default=None, metavar="N", help="只显示前 N 条切片")
    parser.add_argument("--doc-id", type=int, default=None, metavar="ID", help="只看指定文档 ID 的切片")
    parser.add_argument("--search", default=None, metavar="KW", help="按原文关键词过滤（子串匹配）")
    parser.add_argument("--full", action="store_true", help="显示完整原文，不做单行截断（同时会打印完整向量）")
    parser.add_argument("--width", type=int, default=80, help="摘要截断长度，默认 80（配合 --full 无效）")
    parser.add_argument("--embeddings", action="store_true", help="同时显示向量：维度、L2 范数、首尾各 N 维")
    parser.add_argument("--embedding-head", type=int, default=8, metavar="N", help="向量首尾各显示 N 维，默认 8")
    args = parser.parse_args(argv)

    name = args.collection or CHROMA_COLLECTION
    col = _open_collection(args.collection)
    _print_header(col, name)

    has_filter = args.doc_id is not None or bool(args.search)
    show_records = has_filter or args.peek is not None or args.embeddings

    # 只看向量但不加过滤时，默认只取 3 条，避免一次刷出全库 1024 维向量
    if args.embeddings and args.peek is None and not has_filter:
        args.peek = 3

    if show_records:
        items = _fetch(col, args.doc_id, args.search, with_embeddings=args.embeddings)
        if args.embeddings and items:
            dims = {len(i["embedding"]) for i in items if i.get("embedding") is not None}
            print(f"向量维度：{sorted(dims) if dims else '未取到'}")
            if len(dims) > 1:
                print("警告：不同切片的向量维度不一致，可能存在混用模型的情况")
            print("-" * 78)
        if args.peek is not None:
            items = items[: max(args.peek, 0)]
        _print_records(
            items,
            full=args.full,
            width=args.width,
            show_embedding=args.embeddings,
            embedding_head=args.embedding_head,
        )
    elif args.docs or not show_records:
        _print_docs(_fetch(col), total=col.count())

    if args.docs and show_records:
        print()
        print("按文档统计：")
        _print_docs(_fetch(col, args.doc_id), total=col.count())

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
