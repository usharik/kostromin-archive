"""Гибридный поиск по корпусу: смысловой (BGE-M3) + по словам (BM25).

    .venv/bin/python pipeline/search.py index              # построить индекс по data/corpus.jsonl
    .venv/bin/python pipeline/search.py "как настраивать гитару"   # проверить поиск

Индекс: data/index/ (векторы + корпус + хэши текстов). Векторы кэшируются по хэшу текста фрагмента,
поэтому пересчитываются только новые и изменившиеся фрагменты.
"""

import hashlib
import json
import re
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CORPUS = DATA / "corpus.jsonl"
INDEX = DATA / "index"
MODEL = "BAAI/bge-m3"
PER_DOC = 3
TOKEN_RE = re.compile(r"[а-яёa-z0-9]+", re.I)


def tokenize(text: str) -> list[str]:
    # грубый стемминг: обрезаем окончания, чтобы «гитару»/«гитары» совпадали
    return [t[:6] if len(t) > 6 else t for t in TOKEN_RE.findall(text.lower().replace("ё", "е"))]


def doc_text(row: dict) -> str:
    """Что видит модель при индексации: заголовок + текст."""
    return f"{row['title']}\n{row['text']}"


def text_hash(row: dict) -> str:
    return hashlib.sha1(doc_text(row).encode()).hexdigest()


@lru_cache(maxsize=1)
def model():
    from sentence_transformers import SentenceTransformer
    import torch
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    return SentenceTransformer(MODEL, device=device)


def build_index():
    INDEX.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(l) for l in CORPUS.read_text(encoding="utf-8").splitlines()]

    # Кэш векторов по хэшу текста: если фрагмент с тем же id изменился
    # (например, дописалась расшифровка), вектор пересчитывается.
    cached = {}
    hashes_file = INDEX / "hashes.json"
    if (INDEX / "vectors.npy").exists() and hashes_file.exists():
        old_hashes = json.loads(hashes_file.read_text(encoding="utf-8"))
        old_ids = json.loads((INDEX / "ids.json").read_text(encoding="utf-8"))
        cached = {old_hashes[i]: v for i, v in zip(old_ids, np.load(INDEX / "vectors.npy")) if i in old_hashes}

    hashes = {r["id"]: text_hash(r) for r in rows}
    todo = [r for r in rows if hashes[r["id"]] not in cached]
    print(f"фрагментов: {len(rows)}, новых или изменившихся для векторизации: {len(todo)}")
    if todo:
        vecs = model().encode([doc_text(r) for r in todo], batch_size=16, normalize_embeddings=True,
                              show_progress_bar=True)
        cached.update(zip((hashes[r["id"]] for r in todo), vecs))

    vectors = np.stack([cached[hashes[r["id"]]] for r in rows]).astype(np.float32)
    np.save(INDEX / "vectors.npy", vectors)
    (INDEX / "ids.json").write_text(json.dumps([r["id"] for r in rows]), encoding="utf-8")
    hashes_file.write_text(json.dumps(hashes), encoding="utf-8")
    (INDEX / "corpus.jsonl").write_text(CORPUS.read_text(encoding="utf-8"), encoding="utf-8")
    print(f"готово -> {INDEX}")


class Searcher:
    def __init__(self):
        from rank_bm25 import BM25Okapi
        self.rows = [json.loads(l) for l in (INDEX / "corpus.jsonl").read_text(encoding="utf-8").splitlines()]
        self.vectors = np.load(INDEX / "vectors.npy")
        self.bm25 = BM25Okapi([tokenize(doc_text(r)) for r in self.rows])

    def search(self, query: str | list[str], k: int = 8, source: str | None = None) -> list[dict]:
        """query — строка или несколько формулировок одного вопроса (их ранги складываются)."""
        queries = [query] if isinstance(query, str) else [q for q in query if q.strip()]
        qvs = model().encode(queries, normalize_embeddings=True)
        # Слияние рангов (RRF): устойчиво к разным шкалам оценок; первая формулировка (сам вопрос) весомее
        score = np.zeros(len(self.rows))
        for n, (q, qv) in enumerate(zip(queries, qvs)):
            weight = 1.0 if n == 0 else 0.7
            for scores in (self.vectors @ qv, self.bm25.get_scores(tokenize(q))):
                ranks = np.empty(len(scores), dtype=int)
                ranks[np.argsort(-scores)] = np.arange(len(scores))
                score += weight / (60 + ranks)
        # Небольшой приоритет ярким образцам его голоса и живой речи
        for i, r in enumerate(self.rows):
            if r.get("voice") == 3 or r["source"] == "видео":
                score[i] *= 1.1
            elif r.get("kind") == "announce":
                score[i] *= 0.85
        order = np.argsort(-score)
        out, per_doc = [], {}
        for i in order:
            if source and self.rows[i]["source"] != source:
                continue
            # не больше PER_DOC фрагментов из одного документа — чтобы выдача была разнообразной
            doc = self.rows[i]["url"].split("&t=")[0]
            if per_doc.get(doc, 0) >= PER_DOC:
                continue
            per_doc[doc] = per_doc.get(doc, 0) + 1
            out.append({**self.rows[i], "score": float(score[i])})
            if len(out) == k:
                break
        return out


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "index":
        build_index()
    elif len(sys.argv) > 1:
        for r in Searcher().search(" ".join(sys.argv[1:])):
            print(f"[{r['source']}] {r['title'][:70]} | {r['url']}")
            print("   " + r["text"][:250].replace("\n", " ") + "\n")
    else:
        print(__doc__)
