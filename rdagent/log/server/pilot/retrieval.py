"""Three retrievable corpora. Development-only projections never include the holdout or raw traces."""

import hashlib
import json
import math
import os
import re
import unicodedata
from collections import Counter
from io import BytesIO
from typing import Literal

import numpy as np
import requests
from pydantic import Field

from rdagent.log.server.loop.store import Store
from rdagent.log.server.team.plans import Contract, ResearchError

from . import records

Corpus = Literal["reference", "research", "code"]
ALIASES = {
    "动量": "momentum",
    "反转": "reversal",
    "低波动": "low_vol",
    "均线偏离": "mean_gap",
    "回撤": "drawdown",
    "窗口": "lookback",
    "持有": "horizon",
    "审查": "review",
    "表达式": "expression",
    "收益": "return",
}


class Document(Contract):
    title: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=2, max_length=60000)
    kind: Corpus


class Search(Contract):
    text: str = Field(min_length=1, max_length=500)
    kind: Corpus | None = None
    remote: bool = False


def document_text(filename: str, data: bytes) -> str:
    if not data or len(data) > 3_000_000:
        raise ResearchError("文件需小于 3 MB 且不能为空。")
    try:
        if filename.lower().endswith(".pdf"):
            from pypdf import PdfReader

            pdf = PdfReader(BytesIO(data))
            if pdf.is_encrypted or len(pdf.pages) > 60:
                raise ResearchError("仅支持未加密且不超过 60 页的 PDF。")
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
        elif filename.lower().endswith((".txt", ".md")):
            text = data.decode("utf-8-sig")
        else:
            raise ResearchError("请上传 PDF、TXT 或 Markdown。")
    except ResearchError:
        raise
    except Exception as exc:
        raise ResearchError("无法解析文件。请检查 PDF 或 UTF-8 编码。") from exc
    if not 2 <= len(text.strip()) <= 60000 or "\x00" in text:
        raise ResearchError("仅支持 2 至 60000 字的文本。扫描件需先转为文字。")
    return text.strip()


def add_document(store: Store, doc: Document) -> dict:
    if not doc.title.strip() or len(doc.text.strip()) < 2 or "\x00" in doc.text + doc.title:
        raise ResearchError("请填写有效的标题和正文。")
    uid = hashlib.sha256((doc.kind + "\n" + doc.text.strip()).encode()).hexdigest()[:32]
    return records.add(store, "doc", doc.model_dump() | {"enabled": True}, uid)


def tokens(text: str) -> list[str]:
    normalized = unicodedata.normalize("NFKC", text).lower()
    out = [alias for word, alias in ALIASES.items() if word in normalized]
    for token in re.findall(r"[a-z_]+|[0-9]+|[一-龥]+", normalized):
        if token[0].isascii() or len(token) == 1:
            out.append(token)
        else:
            out.extend(token[i : i + 2] for i in range(len(token) - 1))
    return out


def history(store: Store, snapshot: str | None) -> list[dict]:
    with store.connection() as db:
        rows = db.execute("""SELECT id,data FROM jobs ORDER BY updated DESC LIMIT 100""").fetchall()
    items = []
    for uid, body in rows:
        job = json.loads(body)
        if snapshot and job["query"]["snapshot"] != snapshot:
            continue
        for row in job["rows"]:
            metrics = row["metrics"]
            title = f"{row['label']} · {uid[:8]} V{row['number']}"
            text = (
                f"研究期 {metrics['start']} 至 {metrics['end']}。{row['label']}。持有 {row['plan']['horizon']} 日。"
                f"Rank IC {metrics['rank_ic']:.4f}。净收益 {metrics['net']:.2%}。最大回撤 {metrics['drawdown']:.2%}。"
            )
            items.append(dict(id=f"{uid}-{row['number']}", title=title, kind="research", text=text))
            items.append(dict(id=f"{uid}-code-{row['number']}", title=title, kind="code", text=row["source"][:720]))
        for n, event in enumerate(job["trace"]):
            if event["role"] == "trial" and not event["ok"]:
                # Do not index arbitrary provider errors, raw prompts, secrets or validation events.
                items.append(
                    dict(
                        id=f"{uid}-err-{n}",
                        kind="code",
                        title=f"审查与回测失败 · {uid[:8]}",
                        text="独立审查未通过。请检查表达式白名单、正向持有期、有限数值与截断复算。"
                        if "审查" in event.get("error", "")
                        else "试验中断。检查样本有效天数、数据对齐和执行环境。",
                    )
                )
    return items


def passages(store: Store, snapshot: str | None, kind: Corpus | None) -> list[dict]:
    documents = [d for d in records.recent(store, "doc", 200) if d["enabled"]]
    corpus = documents + history(store, snapshot)
    results = []
    for d in corpus:
        if kind and d["kind"] != kind:
            continue
        for offset in range(0, len(d["text"]), 560):
            results.append(
                dict(
                    id=d["id"],
                    title=d["title"],
                    kind=d["kind"],
                    part=offset // 560 + 1,
                    text=d["text"][offset : offset + 640],
                )
            )
    return results


def bm25(query: str, docs: list[dict]) -> list[float]:
    words = set(tokens(query))
    bags = [Counter(tokens(d["title"] + " " + d["text"])) for d in docs]
    df = Counter(k for bag in bags for k in words.intersection(bag))
    avg = max(1, sum(b.total() for b in bags) / max(len(bags), 1))
    scores = []
    for bag in bags:
        scale = 1.2 * (0.25 + 0.75 * bag.total() / avg)
        scores.append(
            sum(
                math.log(1 + (len(bags) - df[w] + 0.5) / (df[w] + 0.5)) * bag[w] * 2.2 / (bag[w] + scale)
                for w in sorted(words.intersection(bag))
            )
        )
    return scores


def configured(prefix: str) -> bool:
    return all(os.getenv(f"ALPHALAB_{prefix}_{key}") for key in ("URL", "KEY", "MODEL"))


def post(prefix: str, payload: dict) -> dict:
    url = os.environ[f"ALPHALAB_{prefix}_URL"]
    if not url.startswith("https://"):
        raise ResearchError("向量服务与重排服务必须使用 HTTPS。")
    res = requests.post(
        url,
        json={"model": os.environ[f"ALPHALAB_{prefix}_MODEL"], **payload},
        headers={"Authorization": "Bearer " + os.environ[f"ALPHALAB_{prefix}_KEY"]},
        timeout=(4, 25),
        allow_redirects=False,
    )
    res.raise_for_status()
    return res.json()


def semantic(store: Store, query: str, docs: list[dict]) -> list[float]:
    texts = [query, *[d["title"] + " " + d["text"] for d in docs]]
    response = post("EMBED", {"input": texts})
    vectors = sorted(response["data"], key=lambda row: row["index"])
    if [r["index"] for r in vectors] != list(range(len(texts))):
        raise ValueError
    matrix = np.array([r["embedding"] for r in vectors], dtype=float)
    lengths = np.linalg.norm(matrix, axis=1)
    if matrix.ndim != 2 or not np.isfinite(lengths).all() or min(lengths) <= 0:
        raise ValueError
    matrix /= lengths[:, None]
    if store.dsn:
        from pgvector.psycopg import register_vector

        with store.connection() as db:
            register_vector(db.conn)
            db.execute("CREATE TEMP TABLE retrieval_vectors(idx int, embedding vector) ON COMMIT DROP")
            db.conn.cursor().executemany("INSERT INTO retrieval_vectors VALUES (%s,%s)", list(enumerate(matrix[1:])))
            return [
                float(r[0])
                for r in db.execute("SELECT 1-(embedding <=> ?) FROM retrieval_vectors ORDER BY idx", (matrix[0],))
            ]
    return (matrix[1:] @ matrix[0]).tolist()


def search(store: Store, request: Search, snapshot: str | None = None, limit: int = 6) -> list[dict]:
    docs = passages(store, snapshot, request.kind)
    scores = bm25(request.text, docs)
    order = sorted(range(len(docs)), key=lambda i: -scores[i])
    hits = [docs[i] | dict(score=round(scores[i], 5), method="BM25") for i in order if scores[i] > 0]
    if not request.remote or not docs:
        return hits[:limit]
    if not configured("EMBED"):
        raise ResearchError("未配置向量 API。")
    # Bounded context and transfer. Reserve several slots beyond keyword matches.
    pool = [docs[i] for i in order[:24]]
    try:
        similarities = semantic(store, request.text, pool)
        ranks = sorted(range(len(pool)), key=lambda i: -similarities[i])
        combined = [1 / (61 + ranks.index(i)) + (1 / (61 + i) if scores[order[i]] > 0 else 0) for i in range(len(pool))]
        method = "BM25 + cosine · RRF"
        if configured("RERANK"):
            response = post("RERANK", dict(query=request.text, documents=[d["text"] for d in pool], top_n=len(pool)))
            ranked = {r["index"]: float(r["relevance_score"]) for r in response["results"]}
            combined = [ranked[i] for i in range(len(pool))]
            if not np.isfinite(combined).all():
                raise ValueError
            method += " + rerank"
        return [
            pool[i] | dict(score=round(combined[i], 6), method=method)
            for i in sorted(range(len(pool)), key=lambda i: -combined[i])[:limit]
        ]
    except Exception as exc:
        raise ResearchError("向量检索或重排失败。请检查服务配置与响应格式。") from exc
