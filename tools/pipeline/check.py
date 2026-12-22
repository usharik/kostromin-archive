"""Проверка базы на целостность и дубли. Ничего не меняет — только отчёт.

    .venv/bin/python pipeline/check.py

Проверяет:
  - корпус: уникальность id, пустые и слишком короткие фрагменты, точные и почти точные дубли текста;
  - индекс: совпадение с корпусом (порядок id, число векторов), NaN, нормировка,
    устаревшие векторы (id тот же, текст изменился);
  - расшифровки: ошибки agy, ответы-«отговорки» вместо расшифровки, пустые фрагменты,
    зацикливание (повтор одной строки), немонотонные таймкоды, незаконченные записи;
  - видео: один и тот же концерт, выложенный разными каналами;
  - сайт: одинаковые тексты на разных страницах.
"""

import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
INDEX = DATA / "index"
VIDEO = DATA / "video"

problems: list[str] = []
warnings: list[str] = []


def report(title: str, items: list, show: int = 8, warn: bool = False):
    """warn=True — известные и безвредные вещи: показываются, но не считаются ошибкой."""
    status = "OK" if not items else f"{len(items)} шт." + (" (предупреждение)" if warn else " — ОШИБКА")
    print(f"\n## {title}: {status}")
    for it in items[:show]:
        print(f"   - {it}")
    if len(items) > show:
        print(f"   … и ещё {len(items) - show}")
    if items:
        (warnings if warn else problems).append(title)


def norm(text: str) -> str:
    return re.sub(r"[^а-яёa-z0-9]+", " ", text.lower().replace("ё", "е")).strip()


def text_hash(row: dict) -> str:  # как в search.py
    return hashlib.sha1(f"{row['title']}\n{row['text']}".encode()).hexdigest()


def shingles(text: str, k: int = 5) -> set:
    w = norm(text).split()
    return {" ".join(w[i:i + k]) for i in range(max(1, len(w) - k + 1))}


def check_corpus():
    rows = [json.loads(l) for l in (DATA / "corpus.jsonl").read_text(encoding="utf-8").splitlines()]
    print(f"Корпус: {len(rows)} фрагментов — " +
          ", ".join(f"{k}: {v}" for k, v in Counter(r["source"] for r in rows).items()))

    ids = Counter(r["id"] for r in rows)
    report("Повторяющиеся id в корпусе", [f"{i} ×{n}" for i, n in ids.items() if n > 1])
    report("Пустые фрагменты", [r["id"] for r in rows if not r["text"].strip()])
    report("Очень короткие фрагменты (< 8 слов, обычно заголовки)",
           [f"{r['id']}: {r['text'][:60]!r}" for r in rows if 0 < len(r["text"].split()) < 8], warn=True)

    by_text = defaultdict(list)
    for r in rows:
        if len(r["text"].split()) >= 15:
            by_text[norm(r["text"])].append(r["id"])
    report("Точные дубли текста (разные id, одинаковый текст)",
           [", ".join(v) for v in by_text.values() if len(v) > 1])

    # Почти дубли: доля общих 5-словных шинглов ≥ 0.8 (только среди фрагментов от 40 слов)
    cand = [r for r in rows if len(r["text"].split()) >= 40]
    sh = [shingles(r["text"]) for r in cand]
    buckets = defaultdict(list)
    for i, s in enumerate(sh):
        for g in sorted(s)[:3]:  # грубое блокирование, чтобы не сравнивать всё со всем
            buckets[g].append(i)
    near = set()
    for idx in buckets.values():
        for a in range(len(idx)):
            for b in range(a + 1, len(idx)):
                i, j = idx[a], idx[b]
                if cand[i]["id"].rsplit(":", 1)[0] == cand[j]["id"].rsplit(":", 1)[0]:
                    continue  # соседние куски одного документа перекрываются намеренно
                inter = len(sh[i] & sh[j]) / max(1, min(len(sh[i]), len(sh[j])))
                if inter >= 0.8 and norm(cand[i]["text"]) != norm(cand[j]["text"]):
                    near.add(tuple(sorted((cand[i]["id"], cand[j]["id"]))))
    report("Почти дубли текста (≥80% общих фраз)", [f"{a}  ~  {b}" for a, b in sorted(near)])
    return rows


def check_index(rows: list[dict]):
    if not (INDEX / "vectors.npy").exists():
        report("Индекс", ["индекс не построен"])
        return
    vecs = np.load(INDEX / "vectors.npy")
    ids = json.loads((INDEX / "ids.json").read_text(encoding="utf-8"))
    idx_rows = [json.loads(l) for l in (INDEX / "corpus.jsonl").read_text(encoding="utf-8").splitlines()]
    print(f"\nИндекс: {len(ids)} id, {vecs.shape[0]} векторов размерности {vecs.shape[1]}")

    issues = []
    if len(ids) != vecs.shape[0]:
        issues.append(f"число id ({len(ids)}) ≠ числу векторов ({vecs.shape[0]})")
    if ids != [r["id"] for r in idx_rows]:
        issues.append("порядок id в индексе не совпадает с копией корпуса в индексе")
    if [r["id"] for r in idx_rows] != [r["id"] for r in rows]:
        issues.append("копия корпуса в индексе отличается от data/corpus.jsonl — индекс не пересобран")
    report("Соответствие индекса корпусу", issues)

    report("Векторы с NaN/inf", [ids[i] for i in np.where(~np.isfinite(vecs).all(axis=1))[0]])
    norms = np.linalg.norm(vecs, axis=1)
    report("Ненормированные векторы", [f"{ids[i]}: {norms[i]:.3f}" for i in np.where(abs(norms - 1) > 1e-3)[0]])

    hashes_file = INDEX / "hashes.json"
    if hashes_file.exists():
        stored = json.loads(hashes_file.read_text(encoding="utf-8"))
        stale = [r["id"] for r in rows if stored.get(r["id"]) not in (None, text_hash(r))]
        report("Устаревшие векторы (текст фрагмента изменился)", stale)
    else:
        report("Устаревшие векторы", ["хэши текстов не сохранены — устаревание проверить нельзя "
                                      "(индекс строился старой версией search.py)"])


REFUSAL_RE = re.compile(r"(не могу|не удалось|I can(no|')t|I'm unable|прочита[юл] файл|давайте|sorry|извините)",
                        re.I)
LINE_RE = re.compile(r"^\[(\d{1,2}):(\d{2})(?::(\d{2}))?\]")


def check_transcripts():
    chunk_issues, odd_start, loops, order, partial = [], [], [], [], []
    for work in sorted(p for p in (VIDEO / "audio").iterdir() if p.is_dir()):
        parts = sorted(work.glob("part_*.mp3"))
        done = 0
        for part in parts:
            cache = part.with_suffix(".rel.txt")
            if not cache.exists():
                continue
            text = cache.read_text(encoding="utf-8")
            done += 1
            name = f"{work.name}/{cache.name}"
            lines = [l for l in text.splitlines() if l.strip()]
            timed = [l for l in lines if LINE_RE.match(l)]
            if not text.strip():
                chunk_issues.append(f"{name}: пусто")
            elif text.startswith("[ошибка"):
                chunk_issues.append(f"{name}: {text[:80]}")
            elif len(timed) < 2:
                chunk_issues.append(f"{name}: меньше двух строк с таймкодом — {text[:80]!r}")
            elif REFUSAL_RE.search(lines[0]) and not LINE_RE.match(lines[0]):
                odd_start.append(f"{name}: первая строка не реплика — {lines[0][:80]!r}")
            # зацикливание: одна и та же реплика много раз подряд
            bodies = [LINE_RE.sub("", l).strip() for l in timed]
            top = Counter(b for b in bodies if len(b) > 20).most_common(1)
            if top and top[0][1] >= 5:
                loops.append(f"{name}: «{top[0][0][:60]}» ×{top[0][1]}")
            # монотонность и выход за пределы 15 минут
            secs = []
            for l in timed:
                m = LINE_RE.match(l)
                a, b, c = m.groups()
                secs.append(int(a) * 3600 + int(b) * 60 + int(c) if c else int(a) * 60 + int(b))
            back = sum(1 for x, y in zip(secs, secs[1:]) if y + 30 < x)
            if back or (secs and max(secs) > 15 * 60 + 30):
                order.append(f"{name}: откатов времени {back}, максимум {max(secs) // 60}:{max(secs) % 60:02d}")
        if parts and done < len(parts):
            partial.append(f"{work.name}: {done}/{len(parts)}")
    report("Фрагменты, не похожие на расшифровку (будут переделаны при следующем запуске transcribe.py)",
           chunk_issues)
    report("Лишний текст в начале фрагмента (строки без таймкода в корпус не попадают)", odd_start, warn=True)
    report("Много одинаковых реплик подряд (проверить, не зацикливание ли)", loops, warn=True)
    report("Таймкоды за пределами 15 минут (сжимаются при сборке)", order, warn=True)
    report("Незаконченные расшифровки (в работе или прерваны)", partial, show=20, warn=True)


def check_videos():
    cat = [json.loads(l) for l in (VIDEO / "catalog.jsonl").read_text(encoding="utf-8").splitlines()]
    ids = Counter(v["id"] for v in cat)
    report("Повторы в каталоге видео", [f"{i} ×{n}" for i, n in ids.items() if n > 1])

    transcribed = {p.stem for p in (VIDEO / "transcripts").glob("*.md")}
    groups = defaultdict(list)
    for v in cat:
        m = re.search(r"(\d{1,2})[.\s]+(\d{1,2}|[а-я]+)[.\s]+(20\d\d|19\d\d)", v["title"] or "")
        if m and "Костромин" in (v["title"] or ""):
            groups[m.group(0)].append(v)
    dups = []
    for date, vs in groups.items():
        chans = {v["channel"] for v in vs}
        both = [v["id"] for v in vs if v["id"] in transcribed]
        if len(chans) > 1 and len(both) > 1:
            dups.append(f"{date}: расшифрованы оба — {', '.join(both)}")
    report("Один концерт расшифрован с разных каналов", dups)


def check_site():
    rows = [json.loads(l) for l in (DATA / "site_texts.jsonl").read_text(encoding="utf-8").splitlines()]
    by = defaultdict(list)
    for r in rows:
        if len(r["text"].split()) > 100:
            by[hashlib.sha1(norm(r["text"]).encode()).hexdigest()].append(r.get("file") or f"page_{r['page']}")
    report("Одинаковые тексты на разных страницах сайта", [", ".join(v) for v in by.values() if len(v) > 1])
    known_empty = {"righthnd.pdf", "lefthnd.pdf", "rasgeado.pdf",  # пособия-картинки без текста
                   "DlitNot.doc",  # дубль DlitNot.pdf
                   "page_568", "antirezhisser2.WMA"}  # аудиолекция, расшифровывается отдельно
    empty = [r.get("file") or f"page_{r['page']}" for r in rows if len(r["text"].split()) < 8]
    report("Пустые материалы сайта (не извлёкся текст)", [e for e in empty if e not in known_empty])
    report("Пустые материалы сайта — известные (картинки, аудио)", [e for e in empty if e in known_empty],
           warn=True)


if __name__ == "__main__":
    rows = check_corpus()
    check_index(rows)
    check_transcripts()
    check_videos()
    check_site()
    print(f"\nОшибок: {len(problems)}" + (f" ({'; '.join(problems)})" if problems else "") +
          f". Предупреждений: {len(warnings)}.")
