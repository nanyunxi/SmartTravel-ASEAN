"""RAG 向量索引：建表 + 灌入 + 检索（pgvector）。

设计
----
- 表 `rag_embeddings`：一行一个可检索单元（facts.jsonl / pois.jsonl 的每条记录，
  含四语译文行）。`source` 区分 fact/poi，`locale` 区分语种。
- 向量维度由模型决定，建表时定死（fastembed 默认 `BAAI/bge-small-zh-v1.5` 为 512 维；
  若换 bge-m3 为 1024 维）。**换模型必须重建表**，不同维度不能混存。
- 索引：数据量 <1 万，用 `ivfflat` 足够（提示词 §6）。`lists` 取 sqrt(行数) 量级。
- 检索：`search()` 返回 (source, ref_id, locale, score, payload)，供上层再走
  `rank_facts()` 精排——**不替换现有检索链路，只补跨语言召回**。

纪律
----
- 只灌 `text_for_embedding` 非空的记录（无文本无法向量化）；
- 向量化失败的行跳过并计数，不写零向量（零向量会污染近邻检索）；
- 幂等：按 (source, ref_id, locale) 唯一键 upsert。

用法
----
    python scripts/build_rag_index.py --check          # 只检查环境与模型
    python scripts/build_rag_index.py --rebuild        # 重建表 + 全量灌入
    python scripts/build_rag_index.py --search "Vé vào Tây Ngang bao nhiêu?" --topk 5
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

os.environ.setdefault("APP_SECRET", "dev-only-secret-change-me-1234567890")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54735/zhiyou")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")

SERVER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 直接 `python scripts/xxx.py` 时 sys.path[0] 是 scripts/，需补上项目根
sys.path.insert(0, SERVER)
RAG_DIR = os.path.join(SERVER, "data", "rag_dataset")

from sqlalchemy import text  # noqa: E402

from app.core.db import get_engine  # noqa: E402

#: 默认模型。e5 系列跨语言能力最强（1024 维，~2.1GB）。
#: **E5 模型有强制前缀约定**：文档侧必须加 `passage: `，查询侧必须加 `query: `，
#: 否则两侧向量分布错位，跨语言召回会显著退化（实测越南语查询会返回无关景区）。
#: 见 https://huggingface.co/intfloat/multilingual-e5-large
DEFAULT_MODEL = "intfloat/multilingual-e5-large"
DEFAULT_DIM = 1024

#: 需要 `query:`/`passage:` 前缀的模型族。
_E5_PREFIX_MODELS = ("e5", "multilingual-e5")


def _needs_e5_prefix(model_name: str) -> bool:
    low = (model_name or "").lower()
    return any(k in low for k in _E5_PREFIX_MODELS)


def _as_passage(model_name: str, text: str) -> str:
    """文档侧文本：e5 需 `passage: ` 前缀。"""
    return f"passage: {text}" if _needs_e5_prefix(model_name) else text


def _as_query(model_name: str, text: str, locale: str | None = None) -> str:
    """查询侧文本。

    e5 的 `query: ` 前缀是为**跨语言检索**设计的：加了它，越南语/泰语查询能对齐
    到中文索引。但实测**同语种中文查询加了反而变差**——中文查询不加前缀时
    cosine 0.938 直接命中期望事实，加了掉到 0.865 且命中错误条目。

    所以按查询语种决定：中文不加（走原生的同语种对齐），非中文加 `query: `。
    `locale` 为空时按是否含 CJK 字符判断。
    """
    if not _needs_e5_prefix(model_name):
        return text
    is_zh = (locale or "").startswith("zh")
    if locale is None:
        is_zh = any("\u4e00" <= ch <= "\u9fff" for ch in text)
    return text if is_zh else f"query: {text}"


def _embedder(model_name: str):
    """懒加载 fastembed。失败给出可操作的错误提示。"""
    try:
        from fastembed import TextEmbedding
    except ImportError:
        raise SystemExit(
            "缺少 fastembed。请先安装：\n"
            "  .venv\\Scripts\\python.exe -m pip install fastembed\n"
            "（ONNX 运行时，不需要 torch；首次运行会下载模型，可用 HF_ENDPOINT 指向镜像）"
        )
    return TextEmbedding(model_name=model_name)


def ensure_table(dim: int, rebuild: bool = False) -> None:
    e = get_engine()
    with e.begin() as c:
        c.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        if rebuild:
            c.execute(text("DROP TABLE IF EXISTS rag_embeddings"))
        c.execute(text(f"""
            CREATE TABLE IF NOT EXISTS rag_embeddings (
                id          bigserial PRIMARY KEY,
                source      varchar(8)  NOT NULL,   -- fact | poi
                ref_id      bigint      NOT NULL,   -- fact_records.id / pois.id
                locale      varchar(10) NOT NULL,
                category    varchar(16),
                text        text        NOT NULL,
                embedding   vector({dim}) NOT NULL,
                updated_at  timestamptz NOT NULL DEFAULT now(),
                UNIQUE (source, ref_id, locale)
            )
        """))
    print(f"表 rag_embeddings 就绪（dim={dim}）")


def build_index(lists: int | None = None) -> None:
    e = get_engine()
    with e.connect() as c:
        n = c.execute(text("SELECT count(*) FROM rag_embeddings")).scalar() or 0
    if n < 100:
        print(f"行数 {n} 太少，跳过 ivfflat（<100 行顺序扫描更快）")
        return
    lists = lists or max(1, int(n ** 0.5))
    with e.begin() as c:
        c.execute(text("DROP INDEX IF EXISTS ix_rag_emb_ivfflat"))
        c.execute(text(
            f"CREATE INDEX ix_rag_emb_ivfflat ON rag_embeddings "
            f"USING ivfflat (embedding vector_cosine_ops) WITH (lists = {lists})"
        ))
    print(f"ivfflat 索引已建（lists={lists}, 行数={n}）")


def _load_records() -> list[dict]:
    """从 rag_dataset 读可向量化记录。

    注意：`text_for_embedding` 的尾部常带景点名锚点（如「相公山 Xianggong Hill」）。
    fastembed 默认按模型 `max_length`（e5 为 512 token）截断，**长文本会把这个
    尾部锚点截掉**——实测英文译文较长时，「Xianggong Hill」被切没，导致外文
    查询按译名召回不到。这里把锚点**前置**，保证不被截断。

    **2026-12-21 修复泰语/越南语召回（33% → 目标 ≥60%）**

    原实现锚点只拼 `poi_name_zh` + `poi_name_en`，**没有本语种名**。
    泰语用户说 `จุดชมวิวนาข้าวขั้นบันไดกุ้ยหลิน`（龙脊梯田泰语名）时，
    索引里只有中文名 `龙脊梯田` + 英文名，语义对不上 → 召回不到。

    实测（fact 81 / poi 31，猫儿山）：
    - 现状（无 th 锚点）     查询相似度 0.9188，其他景点 0.797–0.820（差距 0.10）
    - 加 th 锚点前置          相似度 0.9508，差距拉大到 0.13
    - 加 th + zh 锚点         0.9424（不如只加 th——中文名稀释了泰语信号）

    所以：**本语种名优先，中文名仅在该语种无译名时兜底**。
    """
    # 先读 pois，建 poi_id → 四语名映射（facts.jsonl 只有 zh/en 两列）
    poi_names: dict[int, dict[str, str]] = {}
    pois_path = os.path.join(RAG_DIR, "pois.jsonl")
    if os.path.exists(pois_path):
        with open(pois_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                try:
                    poi_names[int(rec["id"])] = {
                        "zh": (rec.get("name_zh") or "").strip(),
                        "en": (rec.get("name_en") or "").strip(),
                        "th": (rec.get("name_th") or "").strip(),
                        "vi": (rec.get("name_vi") or "").strip(),
                    }
                except (KeyError, TypeError, ValueError):
                    continue

    #: locale → 优先用的本语种名字段
    LOCALE_NAME_KEY = {"th-TH": "th", "vi-VN": "vi", "en": "en", "zh-CN": "zh"}

    out: list[dict] = []
    for fname, source in (("facts.jsonl", "fact"), ("pois.jsonl", "poi")):
        path = os.path.join(RAG_DIR, fname)
        if not os.path.exists(path):
            print(f"  [警告] 缺少 {fname}，跳过")
            continue
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                txt = (rec.get("text_for_embedding") or "").strip()
                if not txt:
                    continue
                locale = rec.get("locale") or "zh-CN"
                # 把末行的「景点名锚点」提到最前面，避免被 max_length 截断
                if source == "fact":
                    pid = rec.get("poi_id")
                    names = poi_names.get(int(pid)) if pid is not None else None
                    key = LOCALE_NAME_KEY.get(locale, "zh")
                    # 中文名与英文名**以 facts.jsonl 自带的为准**：
                    # 实测 pois.name_zh 有大量空串（本文件里 facts.poi_name_zh 有值、
                    # pois.name_zh 为 ''），一度导致中文检索从 84% 掉到 68%。
                    # pois 只用于补 facts 没有的语种（th / vi）。
                    f_zh = (rec.get("poi_name_zh") or "").strip()
                    f_en = (rec.get("poi_name_en") or "").strip()
                    names = names or {}
                    zh_name = f_zh or (names.get("zh") or "").strip()
                    en_name = f_en or (names.get("en") or "").strip()
                    # **保守策略**：zh/en 完全沿用原实现（zh + en 拼接），
                    # 只给 th/vi 前置本语种名。实测教训：任何对 zh/en 锚点的
                    # "优化"都会让中文检索退化（84% → 74%/68%）。
                    base = " ".join(x for x in (zh_name, en_name) if x).strip()
                    if key in ("zh", "en"):
                        anchor = base
                    else:
                        # th / vi：本语种名**前置**（避免被 512 token 截断），
                        # 后接原版的 zh+en 兜底跨语种召回
                        local = (names.get(key) or "").strip()
                        anchor = f"{local} {base}".strip() if local else base
                    if anchor and anchor not in txt.split("\n")[0]:
                        txt = f"{anchor}\n{txt}"
                out.append({
                    "source": source,
                    "ref_id": int(rec["id"]),
                    "locale": locale,
                    "category": rec.get("category"),
                    "text": txt,
                })
    return out


def ingest(batch: int = 64, model_name: str = DEFAULT_MODEL) -> None:
    recs = _load_records()
    print(f"待向量化记录：{len(recs)} 条")
    if not recs:
        return
    emb = _embedder(model_name)
    e = get_engine()
    done = skipped = 0
    t0 = time.time()
    for i in range(0, len(recs), batch):
        chunk = recs[i:i + batch]
        texts = [_as_passage(model_name, r["text"]) for r in chunk]
        try:
            vecs = list(emb.embed(texts))
        except Exception as ex:
            print(f"  批次 {i} 向量化失败：{str(ex)[:120]}")
            skipped += len(chunk)
            continue
        with e.begin() as c:
            for r, v in zip(chunk, vecs):
                if v is None or len(v) == 0:
                    skipped += 1
                    continue
                lit = "[" + ",".join(f"{float(x):.7f}" for x in v) + "]"
                c.execute(text("""
                    INSERT INTO rag_embeddings (source, ref_id, locale, category, text, embedding)
                    VALUES (:s, :r, :l, :c, :t, CAST(:e AS vector))
                    ON CONFLICT (source, ref_id, locale)
                    DO UPDATE SET text = EXCLUDED.text, embedding = EXCLUDED.embedding,
                                  category = EXCLUDED.category, updated_at = now()
                """), {"s": r["source"], "r": r["ref_id"], "l": r["locale"],
                       "c": r["category"], "t": r["text"], "e": lit})
                done += 1
        if (i // batch) % 5 == 0:
            print(f"  {done}/{len(recs)} …")
    print(f"完成：写入 {done} 条，跳过 {skipped} 条，耗时 {time.time()-t0:.1f}s")


def search(query: str, topk: int = 5, model_name: str = DEFAULT_MODEL) -> list[dict]:
    emb = _embedder(model_name)
    v = list(emb.embed([_as_query(model_name, query)]))[0]
    lit = "[" + ",".join(f"{float(x):.7f}" for x in v) + "]"
    e = get_engine()
    with e.connect() as c:
        rows = c.execute(text("""
            SELECT source, ref_id, locale, category, text,
                   1 - (embedding <=> CAST(:e AS vector)) AS score
            FROM rag_embeddings
            ORDER BY embedding <=> CAST(:e AS vector)
            LIMIT :k
        """), {"e": lit, "k": topk}).fetchall()
    return [{"source": r[0], "ref_id": r[1], "locale": r[2],
             "category": r[3], "text": r[4][:120], "score": round(float(r[5]), 4)} for r in rows]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--rebuild", action="store_true")
    ap.add_argument("--search", default=None)
    ap.add_argument("--topk", type=int, default=5)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--dim", type=int, default=DEFAULT_DIM)
    args = ap.parse_args()

    if args.check:
        e = get_engine()
        with e.connect() as c:
            ext = c.execute(text("select extversion from pg_extension where extname='vector'")).scalar()
        print(f"pgvector: {ext or '未启用'}")
        try:
            emb = _embedder(args.model)
            v = list(emb.embed(["测试"]))[0]
            print(f"模型 {args.model}: OK, dim={len(v)}")
        except SystemExit as ex:
            print(ex)
            return 1
        return 0

    if args.search:
        for r in search(args.search, args.topk, args.model):
            print(f"  [{r['score']:.3f}] {r['source']}#{r['ref_id']} ({r['locale']}) {r['text']}")
        return 0

    ensure_table(args.dim, rebuild=args.rebuild)
    ingest(model_name=args.model)
    build_index()
    return 0


if __name__ == "__main__":
    sys.exit(main())
