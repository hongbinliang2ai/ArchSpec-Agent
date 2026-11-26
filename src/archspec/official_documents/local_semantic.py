"""在本机已核范围内做语义召回和排名融合。"""

import os
from functools import lru_cache
from pathlib import Path
from threading import Lock

_LOCK = Lock()


def configured():
    """仅本机运行且已配置本地模型时显示入口；不下载模型或读取任何密钥。"""
    directory = os.getenv("ARCHSPEC_EMBEDDING_MODEL_DIR")
    return (os.getenv("ARCHSPEC_PERSISTENCE_BACKEND") == "LOCAL"
            and bool(directory) and Path(directory).is_dir())


@lru_cache(maxsize=1)
def _provider(directory):
    from archspec.embeddings.provider import PinnedFastEmbedProvider
    return PinnedFastEmbedProvider(Path(directory))


def provider():
    if not configured():
        raise ValueError("本机语义模型尚未准备；可继续使用关键词查找。")
    return _provider(os.environ["ARCHSPEC_EMBEDDING_MODEL_DIR"])


def search(snapshots, query, top_k, *, cache_dir):
    """输入仅为本轮已核范围/许可的正文；派生向量不能授予读取权限。"""
    from archspec.official_documents.clause_units import CLAUSE

    if CLAUSE.fullmatch(query):
        # The caller already checked source scope and current reading permission.
        # Exact identifiers never require vector preparation or a model download.
        from archspec.official_documents.search import search_snapshots

        return search_snapshots(snapshots, query, top_k, ranking_version="V1", index_dir=None)
    if not configured():
        raise ValueError("本机语义模型尚未准备；可继续使用关键词查找。")
    if not snapshots:
        return {"method": "SEMANTIC_ONLY", "results": []}
    from archspec.official_documents.semantic_experiment import search_semantic
    # 只给当前受控读取快照生成可重建的派生缓存，不改原件、快照或冻结成绩。
    # 同进程串行首次编码，避免两个用户动作同时生成相同派生文件。
    try:
        with _LOCK:
            encoder = provider()
            # 在一次调用内校验并使用缓存，省去对同一准备对象的第二次指纹扫描。
            return search_semantic([dict(row) for row in snapshots], query, top_k, provider=encoder,
                                   mode="SEMANTIC_ONLY", index_dir=Path(cache_dir) / "local-semantic-index")
    except (OSError, RuntimeError, ValueError) as error:
        raise ValueError("本机按意思查找暂不可用，请使用关键词查找；原正文和原件已保留。") from error


def fuse(snapshots, query, keyword, top_k, *, cache_dir):
    """以倒数排名融合两路；保留共同计划已选的优先原文。"""
    from archspec.official_documents.clause_units import ARTICLE

    if ARTICLE.fullmatch(query):
        return keyword
    try:
        semantic = search(snapshots, query, 20, cache_dir=cache_dir)
    except ValueError:
        # 模型或派生缓存有故障时，当前请求直接交还已找到的关键词原文。
        return keyword
    if semantic["method"] != "SEMANTIC_ONLY" or not semantic["results"]:
        return keyword

    rows, ranks = {}, {}
    for route, hits in (("keyword_rank", keyword["results"]), ("semantic_rank", semantic["results"])):
        for rank, hit in enumerate(hits, 1):
            identifier = hit["id"]
            rows.setdefault(identifier, hit)
            ranks.setdefault(identifier, {})[route] = rank
    preferred = set(keyword.get("candidate_selection", {}).get("preferred_ids", ()))
    fused = [
        {**hit, "keyword_rank": ranks[identifier].get("keyword_rank"),
         "semantic_rank": ranks[identifier].get("semantic_rank"),
         "score": round(sum(1 / (60 + rank) for rank in ranks[identifier].values()), 8)}
        for identifier, hit in rows.items()
    ]
    fused.sort(key=lambda hit: (hit["id"] not in preferred, -hit["score"],
                               hit["keyword_rank"] is None))
    return {**keyword, "method": "HYBRID_RRF_V1", "results": fused[:top_k]}
