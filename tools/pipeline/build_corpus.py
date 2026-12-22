"""Единый корпус для поиска: его тексты, нарезанные на фрагменты, с источником и ссылкой.

Источники:
  - форум (data/forum_labeled.jsonl): его собственный голос и объявления;
  - сайт (data/site_texts.jsonl): статьи, доклады, методика;
  - видео (data/video/transcripts/*.md): только его реплики, с таймкодом;
  - интервью (data/interviews.jsonl): вопросы журналиста и его ответы;
  - о нём (data/about.jsonl): свидетельства и воспоминания других людей — помечены отдельно.

Можно перезапускать по мере появления новых расшифровок.

    .venv/bin/python pipeline/build_corpus.py
Результат: data/corpus.jsonl
"""

import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = DATA / "corpus.jsonl"
CHUNK_WORDS = 350
OVERLAP_WORDS = 50
MIN_WORDS = 8
NEAR_DUP = 0.8  # доля общих 5-словных фраз, начиная с которой фрагмент считается дублем
# Одна и та же запись, выложенная разными каналами: id дубля -> id основной записи
DUPLICATE_VIDEOS = {
    "rqIFm3GeW4g": "sxllI7SYkk0",  # 1-е отделение закрытия сезона 26.06.2025 (выложено отдельно)
}


def split_words(text: str, size: int = CHUNK_WORDS, overlap: int = OVERLAP_WORDS) -> list[str]:
    """Режет по абзацам, собирая куски около size слов; длинные абзацы — по словам."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks, current = [], []
    for p in paragraphs:
        words = p.split()
        if len(words) > size:
            if current:
                chunks.append(" ".join(current))
                current = []
            step = size - overlap
            chunks += [" ".join(words[i:i + size]) for i in range(0, len(words), step)]
            continue
        if len(current) + len(words) > size and current:
            chunks.append(" ".join(current))
            current = current[-overlap:] if overlap else []
        current += words if not current else ["\n"] + words
    if current:
        chunks.append(" ".join(current))
    return [c.replace(" \n ", "\n") for c in chunks]


def forum():
    for line in (DATA / "forum_labeled.jsonl").read_text(encoding="utf-8").splitlines():
        p = json.loads(line)
        if p["kind"] not in ("voice", "announce") or len(p["text"].split()) < MIN_WORDS:
            continue
        context = None
        if p.get("reply_to"):
            context = f"{p['reply_to']['author']}: {p['reply_to']['text'][:600]}"
        for i, chunk in enumerate(split_words(p["text"])):
            yield {
                "id": f"forum:{p['post_id']}:{i}",
                "source": "форум",
                "title": p["topic"],
                "section": p["forum"],
                "date": p["date"],
                "url": p["url"],
                "kind": p["kind"],
                "voice": p["voice"],
                "topics": p["topics"],
                "context": context,
                "text": chunk,
            }


def site():
    """Материалы сайта: «его слова» — только по разметке авторства (pipeline/site_authorship.py);
    тексты о нём — как «о нём»; справочное и чужое в корпус не идёт; из дублей — основная версия."""
    from site_authorship import DUPLICATES, IN_CORPUS, authorship, clean_trash, proofread
    for line in (DATA / "site_texts.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        key = r.get("file") or f"page_{r['page']}"
        cat, note = authorship(key)
        if key in DUPLICATES or (cat not in IN_CORPUS and cat != "о нём"):
            continue
        fixed = proofread(key) if r.get("ocr") else None
        text = clean_trash(fixed["text"] if fixed else r["text"])
        if len(text.split()) < MIN_WORDS:
            continue
        for i, chunk in enumerate(split_words(text)):
            yield {
                "id": f"site:{key}:{i}",
                "source": "о нём" if cat == "о нём" else "сайт",
                "title": r["title"],
                "section": r["category"],
                "date": None,
                "url": r["url"],
                "kind": "ocr" if r.get("ocr") and not fixed else ("about" if cat == "о нём" else "text"),
                "authorship": cat,
                "voice": None,
                "topics": [],
                "context": note or None,
                "text": chunk,
            }


def interviews():
    """Интервью (data/interviews.jsonl): вопросы журналиста и его ответы."""
    path = DATA / "interviews.jsonl"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        for i, chunk in enumerate(split_words(r["text"])):
            yield {
                "id": f"interview:{r['id']}:{i}",
                "source": "интервью",
                "title": f"{r['title']} ({r['where']})",
                "section": "интервью",
                "date": r["date"],
                "url": r["url"],
                "kind": "interview",
                "voice": None,
                "topics": [],
                "context": None,
                "text": chunk,
            }


def about():
    """Свидетельства других людей о нём (data/about.jsonl) — не его слова."""
    path = DATA / "about.jsonl"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        for i, chunk in enumerate(split_words(r["text"])):
            yield {
                "id": f"about:{r['id']}:{i}",
                "source": "о нём",
                "title": f"{r['author']} — {r['where']}",
                "section": r["kind"],
                "date": r["date"],
                "url": r["url"],
                "kind": "about",
                "voice": None,
                "topics": [],
                "context": None,
                "text": chunk,
            }


# Чужие материалы, где он — участник обсуждения: в корпус идут только его реплики
REPLIES_OF = {"page_1320": re.compile(r"^(?:А\.\s?Костромин|Александр Костромин)(?:\s*\([^)]*\))?:\s*(.*)$")}


def site_replies():
    """Его реплики из чужих материалов (например, вопросы и итоговое слово на чтениях Дашкевича);
    предыдущая чужая реплика — как контекст."""
    for line in (DATA / "site_texts.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        key = r.get("file") or f"page_{r['page']}"
        pattern = REPLIES_OF.get(key)
        if not pattern:
            continue
        paras = [p.strip() for p in r["text"].split("\n") if p.strip()]
        i, n = 0, 0
        while i < len(paras):
            m = pattern.match(paras[i])
            if not m:
                i += 1
                continue
            text, j = m.group(1).strip(), i + 1
            if not text and j < len(paras):  # «Александр Костромин:» отдельной строкой
                text, j = paras[j], j + 1
            context = paras[i - 1][:300] if i > 0 else None
            if len(text.split()) >= 25:
                yield {"id": f"site:{key}:r{n}", "source": "сайт", "title": r["title"], "section": r["category"],
                       "date": None, "url": r["url"], "kind": "text", "authorship": "его реплики в обсуждении",
                       "voice": None, "topics": [], "context": context, "text": text}
                n += 1
            i = j


LINE_RE = re.compile(r"^\[(\d{2}):(\d{2}):(\d{2})\]\s*(.+?):\s*(.*)$")


def video():
    for path in sorted((DATA / "video" / "transcripts").glob("*.md")):
        if path.stem in DUPLICATE_VIDEOS:
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        title = lines[0].lstrip("# ").strip()
        url = next((l.strip() for l in lines[1:4] if l.startswith("http")), "")
        date = next((l.split("загружено")[-1].strip() for l in lines[:6] if "загружено" in l), None)
        # Собираем подряд идущие его реплики в отрывки; чужая реплика или песня отрывок разрывает,
        # но короткую чужую реплику (вопрос из зала) сохраняем как контекст.
        segments, current, start, context = [], [], None, None
        for line in lines:
            m = LINE_RE.match(line)
            if not m:
                continue
            sec = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3])
            speaker, text = m[4].strip(), m[5].strip()
            if speaker == "КОСТРОМИН":
                if not current:
                    start = sec
                current.append(text)
                if sum(len(t.split()) for t in current) >= CHUNK_WORDS:
                    segments.append((start, " ".join(current), context))
                    current, context = [], None
            else:
                if current:
                    segments.append((start, " ".join(current), context))
                    current = []
                context = None if speaker.startswith("[ПЕСНЯ") else f"{speaker}: {text[:300]}"
        if current:
            segments.append((start, " ".join(current), context))

        used = set()
        for start, text, context in segments:
            if len(text.split()) < MIN_WORDS:
                continue
            link = f"{url}&t={start}s" if "youtube.com" in url else url
            vid_id = f"video:{path.stem}:{start}"
            while vid_id in used:  # два отрывка могут начинаться в одну секунду
                vid_id += "b"
            used.add(vid_id)
            yield {
                "id": vid_id,
                "source": "видео",
                "title": title,
                "section": "расшифровка",
                "date": date,
                "url": link,
                "kind": "speech",
                "voice": None,
                "topics": [],
                "context": context,
                "text": text,
                "timestamp": f"{start // 3600:02d}:{start % 3600 // 60:02d}:{start % 60:02d}",
            }


def norm(text: str) -> str:
    return re.sub(r"[^а-яёa-z0-9]+", " ", text.lower().replace("ё", "е")).strip()


def shingles(text: str, k: int = 5) -> set:
    w = norm(text).split()
    return {" ".join(w[i:i + k]) for i in range(max(1, len(w) - k + 1))}


def doc_key(row: dict) -> str:
    return row["id"].rsplit(":", 1)[0]


def priority(row: dict) -> tuple:
    """Кого оставлять при дубле: текст сайта > распознанный скан > расшифровка > форум;
    среди сообщений форума — более раннее."""
    rank = {"сайт": 0, "интервью": 1, "видео": 2, "форум": 3, "о нём": 4}[row["source"]] + (row["kind"] == "ocr")
    return (rank, int(row["id"].split(":")[1]) if row["source"] == "форум" else 0, row["id"])


def dedupe(rows: list[dict]) -> tuple[list[dict], list[tuple[str, str]]]:
    """Убирает фрагменты, повторяющие (дословно или на ≥80% фраз) фрагмент другого документа."""
    kept, dropped, index, exact = [], [], {}, {}
    for row in sorted(rows, key=priority):
        sh = shingles(row["text"])
        dup_of = exact.get(norm(row["text"])) if len(row["text"].split()) >= 15 else None
        if not dup_of and len(row["text"].split()) >= 15:
            seen = {}
            for g in sh:
                for j in index.get(g, ()):
                    seen[j] = seen.get(j, 0) + 1
            for j, common in seen.items():
                if doc_key(kept[j]) != doc_key(row) and \
                        common / max(1, min(len(sh), kept[j]["_n"])) >= NEAR_DUP:
                    dup_of = kept[j]["id"]
                    break
        if dup_of:
            dropped.append((row["id"], dup_of))
            continue
        row["_n"] = len(sh)
        exact[norm(row["text"])] = row["id"]  # дословный повтор убираем даже внутри одного документа
        for g in sh:
            index.setdefault(g, []).append(len(kept))
        kept.append(row)
    order = {r["id"]: i for i, r in enumerate(rows)}
    kept.sort(key=lambda r: order[r["id"]])
    for r in kept:
        r.pop("_n", None)
    return kept, dropped


def main():
    # Расшифровки — только новые (10-минутные фрагменты, сверка с записью): data/video/transcripts.
    gens = (forum, site, site_replies, interviews, video, about)
    rows = [row for gen in gens for row in gen()]
    rows, dropped = dedupe(rows)
    counts, words = {}, {}
    with OUT.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            counts[row["source"]] = counts.get(row["source"], 0) + 1
            words[row["source"]] = words.get(row["source"], 0) + len(row["text"].split())
    for s in counts:
        print(f"  {s}: {counts[s]} фрагментов, {words[s]} слов")
    print(f"  убрано дублей: {len(dropped)}")
    print(f"готово -> {OUT}")


if __name__ == "__main__":
    main()
