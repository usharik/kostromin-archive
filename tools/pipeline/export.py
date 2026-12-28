"""Экспорт архива в текстовый формат для публикации (git-репозиторий kostromin-archive).

Пишет только текст: каждый документ — Markdown с YAML-шапкой. Векторный индекс не экспортируется:
он зависит от модели эмбеддингов и пересобирается из текста.

    .venv/bin/python pipeline/export.py [КАТАЛОГ]      # по умолчанию ~/dev/kostromin-archive

Каталог texts/ пересоздаётся целиком при каждом запуске, поэтому удалённое из источников
исчезает и из архива; README.md и прочие файлы в корне, кроме llms.txt, не трогаются.
"""

import json
import re
import shutil
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import quote as quote_url

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT / "pipeline"))
from build_corpus import DUPLICATE_VIDEOS  # noqa: E402
from people import export_people  # noqa: E402
from site_authorship import DUPLICATES, authorship, clean_trash, proofread  # noqa: E402

MONTHS = {m: i for i, m in enumerate(
    ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август",
     "сентябрь", "октябрь", "ноябрь", "декабрь"], 1)}
TRANSLIT = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                    ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p",
                     "r", "s", "t", "u", "f", "h", "ts", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))
CATEGORY_DIR = {"статья": "articles", "доклад": "articles", "выступление": "articles",
                "лекция-аудио": "articles",
                "методика": "teaching", "школа": "teaching", "репертуар": "teaching"}


def slug(text: str, limit: int = 60) -> str:
    s = "".join(TRANSLIT.get(c, c) for c in text.lower())
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s[:limit].rstrip("-") or "untitled"


def forum_date(raw: str | None) -> str | None:
    """«Среда 31 Январь 2007 02:00:50 AM» -> «2007-01-31»."""
    m = re.search(r"(\d{1,2})\s+([А-Яа-я]+)\s+(\d{4})", raw or "")
    if not m or m.group(2).lower() not in MONTHS:
        return None
    return f"{m.group(3)}-{MONTHS[m.group(2).lower()]:02d}-{int(m.group(1)):02d}"


def yaml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, list):
        return "[" + ", ".join(yaml_value(x) for x in v) + "]"
    if v is None:
        return "null"
    if isinstance(v, (int, float)):
        return str(v)
    return json.dumps(str(v), ensure_ascii=False)  # строка в кавычках — валидный YAML


# ---------- личные данные: маскируются в публичном архиве ----------
NOT_IN_URL = r"(?<![\w/=%.#?&+-])"
PHONE_RE = re.compile(NOT_IN_URL + r"(?:\+7|8)[\s-]?\(?(?:9\d\d|49[59])\)?[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}(?!\d)"
                      r"|" + NOT_IN_URL + r"\(?(?:9\d\d|49[59])\)[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}(?!\d)")
# Номер, прочитанный вслух в эфире: «с номера 903 …» без восьмёрки и скобок
SPOKEN_PHONE_RE = re.compile(r"(?<=номера )9\d\d[\s-]\d{3}[\s-]\d\d[\s-]\d\d(?!\d)")
CARD_RE = re.compile(NOT_IN_URL + r"\d{4}[ -]\d{4}[ -]\d{4}[ -]\d{4}(?!\d)")
PERSONAL_ACCOUNT_RE = re.compile(NOT_IN_URL + r"408(?:17|20)(?:\s?\d){15}(?!\d)")  # 20 цифр, слитно или с пробелами
EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-]+)@([A-Za-z0-9.-]+\.[a-z]{2,})\b")
ORG_PHONE = re.compile(r"953[\s-]?73[\s-]?(?:07|22)|985[\s-]?970[\s-]?45[\s-]?45")  # ЦАП; эфирный номер «Эха»
ORG_EMAIL = re.compile(r"^(konkursap\d*|mdufap|sdap|p\d{4}|info|apksp|cap|lufparad)$")


def redact(text: str) -> str:
    """Маскирует личные телефоны, номера карт, личные счета и личную почту; организационные — оставляет."""
    text = PHONE_RE.sub(lambda m: m.group(0) if ORG_PHONE.search(m.group(0)) else "[телефон скрыт]", text)
    text = SPOKEN_PHONE_RE.sub("[телефон скрыт]", text)
    text = PERSONAL_ACCOUNT_RE.sub("[номер счёта скрыт]", text)
    text = CARD_RE.sub("[номер карты скрыт]", text)
    return EMAIL_RE.sub(lambda m: m.group(0) if ORG_EMAIL.match(m.group(1)) else "[email скрыт]", text)


def write_doc(path: Path, meta: dict, body: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    head = "\n".join(f"{k}: {yaml_value(v)}" for k, v in meta.items() if v not in (None, [], ""))
    path.write_text(f"---\n{head}\n---\n\n{redact(body.strip())}\n", encoding="utf-8")


def paragraphs(text: str) -> str:
    """Одиночные переводы строки -> абзацы, чтобы Markdown не склеивал строки."""
    return re.sub(r"\n{2,}", "\n\n", text.strip().replace("\n", "\n\n"))


def event_date(title: str) -> str | None:
    """Дата события из названия видео: «14.10.2010», «27 мая 2021», «22 июня 2023 г»."""
    m = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})\b", title)
    if m:
        year = m.group(3) if len(m.group(3)) == 4 else "20" + m.group(3)
        return f"{year}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    genitive = {"января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6, "июля": 7,
                "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12}
    m = re.search(r"(\d{1,2})\s+([а-я]+)\s+(\d{4})", title.lower())
    if m and m.group(2) in genitive:
        return f"{m.group(3)}-{genitive[m.group(2)]:02d}-{int(m.group(1)):02d}"
    return None


def quote(text: str) -> str:
    return "\n".join("> " + line if line.strip() else ">" for line in text.strip().splitlines())


# ---------- форум: одна тема — один файл, его сообщения по порядку ----------

# Внешняя цитата начинается и кончается в начале строки; вложенные внутри неё идут с префиксом «> »
QUOTE_BLOCK = re.compile(r"^\[цитата: ([^\]]*)\]\n(.*?)^\[/цитата\]", re.S | re.M)


def nested_titles(body: str) -> str:
    """Внутри цитаты: «[цитата: X писал(а)]» -> «*X писал(а):*», «[/цитата]» убираем."""
    body = re.sub(r"^((?:> ?)*)\[цитата: ([^\]]*)\]\s*$",
                  lambda m: f"{m.group(1)}*{(m.group(2).strip().rstrip(':') or 'Цитата')}:*", body, flags=re.M)
    return re.sub(r"^(?:> ?)*\[/цитата\]\s*$\n?", "", body, flags=re.M)


def render_post(full: str) -> str:
    """Полный текст сообщения: его абзацы и чужие цитаты в исходном порядке, цитаты — с подписью."""
    pieces, pos = [], 0
    for m in QUOTE_BLOCK.finditer(full):
        if m.start() > pos and full[pos:m.start()].strip():
            pieces.append(paragraphs(full[pos:m.start()]))
        who = m.group(1).strip().rstrip(":")
        who = who if who and who.lower() != "цитата" else "Цитата"
        body = "\n".join(l[2:] if l.startswith("> ") else l.lstrip(">") for l in m.group(2).strip().splitlines())
        body = nested_titles(body)
        pieces.append(f"*{who}:*\n\n{quote(body)}" if body.strip() else f"*{who}:* (цитата без текста)")
        pos = m.end()
    if full[pos:].strip():
        pieces.append(paragraphs(full[pos:]))
    return "\n\n".join(pieces)

def export_forum(out: Path) -> list[dict]:
    posts = [json.loads(l) for l in (DATA / "forum_labeled.jsonl").read_text(encoding="utf-8").splitlines()]
    by_topic = defaultdict(list)
    for p in posts:
        if p["kind"] == "repost" or not p["text"].strip():
            continue  # пересланные чужие публикации — не его слова
        by_topic[p["topic_id"]].append(p)

    index = []
    for topic_id, items in sorted(by_topic.items()):
        items.sort(key=lambda p: p["post_id"])
        dates = [d for d in (forum_date(p["date"]) for p in items) if d]
        first = dates[0] if dates else "0000-00-00"
        title = items[0]["topic"]
        parts = []
        for p in items:
            head = f"## {forum_date(p['date']) or ''} · сообщение {p['post_id']}"
            block = [head, f"<{p['url']}>"]
            if p.get("reply_to") and p["reply_to"]["text"].strip():
                # по странице форума нельзя сказать, кому именно он отвечал, — показываем как контекст
                block.append(f"*Предыдущее сообщение в теме — {p['reply_to']['author']}:*\n\n"
                             f"{quote(p['reply_to']['text'])}")
            block.append(render_post(p.get("full") or p["text"]))
            parts.append("\n\n".join(block))
        path = out / "texts" / "forum" / first[:4] / f"{first}_{topic_id}_{slug(title)}.md"
        meta = {
            "id": f"forum-topic-{topic_id}",
            "type": "форум",
            "title": title,
            "section": items[0]["forum"],
            "date": first,
            "date_last": dates[-1] if dates else None,
            "posts": len(items),
            "url": f"http://www.ksp-msk.ru/forum/viewtopic.php?t={topic_id}",
            "topics": sorted({t for p in items for t in p.get("topics") or []}),
            "voice_max": max((p.get("voice") or 0) for p in items),
        }
        write_doc(path, meta, "\n\n---\n\n".join(parts))
        index.append({**meta, "path": path.relative_to(out).as_posix()})
    return index


# ---------- сайт: статьи, доклады, методика ----------

def export_site(out: Path) -> list[dict]:
    index = []
    for line in (DATA / "site_texts.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if len(r["text"].split()) < 8:
            continue
        key = r.get("file") or f"page_{r['page']}"
        sub = CATEGORY_DIR.get(r["category"], "articles")
        path = out / "texts" / sub / f"{slug(Path(key).stem, 30)}_{slug(r['title'])}.md"
        cat, note = authorship(key)
        fixed = proofread(key) if r.get("ocr") else None
        fm = {k: v for k, v in (fixed["meta"] if fixed else {}).items() if "не указан" not in v and "не видн" not in v}
        meta = {
            "id": f"site-{slug(key, 80)}",
            "type": {"articles": "статья", "teaching": "методика"}[sub],
            "category": r["category"],
            "title": r["title"],
            "article_title": fm.get("title"),
            "journal": " ".join(x for x in (fm.get("journal"), fm.get("issue"), fm.get("year")) if x) or None,
            "authorship": cat,
            "authorship_note": note,
            "duplicate_of": f"site-{slug(DUPLICATES[key], 80)}" if key in DUPLICATES else None,
            "url": r["url"],
            "source_page": f"https://www.ksp-msk.ru/page_{r['page']}.html" if r.get("file") else None,
            "ocr": r.get("ocr"),
            "proofread": bool(fixed),
        }
        body = paragraphs(clean_trash(fixed["text"] if fixed else r["text"]))
        if fixed:
            body = ("*Текст распознан со скана и затем вычитан по скану PDF (выверены аккорды, строи, тексты песен). "
                    "Пометки в квадратных скобках — от редакции архива.*\n\n" + body)
        elif r.get("ocr"):
            body = "*Текст распознан со скана автоматически, возможны ошибки.*\n\n" + body
        write_doc(path, meta, body)
        index.append({**meta, "path": path.relative_to(out).as_posix()})
    return index


# ---------- расшифровки лекций и концертов ----------

def without_private(vid: str, line: str) -> str:
    """Опускает сведения о частной жизни, оговорённые в эфире: замены перечислены в data/private_lines.json
    (в архив этот файл не попадает) — [запись, начало строки, чем заменить]."""
    path = DATA / "private_lines.json"
    for v, start, new in json.loads(path.read_text(encoding="utf-8")) if path.exists() else []:
        if v == vid and line.startswith(start):
            return new + line[len(start):]
    return line


def without_poems(vid: str, text: str) -> str:
    """Стихи, прочитанные целиком, в архив не выкладываются: вместо них — пометка с первой строкой.
    Список — data/poems.json: [запись, начало, конец, первая строка]; null — окончание уже отмеченного."""
    path = DATA / "poems.json"
    flex = lambda x: r"[\s/]+".join(re.escape(w) for w in x.replace("/", " ").split())  # noqa: E731
    for v, start, end, first in json.loads(path.read_text(encoding="utf-8")) if path.exists() else []:
        if v != vid:
            continue
        mark = f"[читает стихотворение «{first}…»; текст не приводится]" if first else "[окончание стихотворения]"
        text, n = re.subn(flex(start) + r".*?" + flex(end), lambda _: mark, text, count=1, flags=re.S | re.I)
        if not n:
            raise SystemExit(f"poems.json: не найдено в {vid}: {start}")
    return text


def talk_sources() -> list[Path]:
    """Для каждой записи — новая расшифровка (10-минутные фрагменты, сверка с записью), если она готова
    полностью; иначе пока прежняя (transcripts_v1). Прежние заменяются по мере готовности новых."""
    new = {p.stem: p for p in (DATA / "video" / "transcripts").glob("*.md")
           if "ЧАСТИЧНО" not in p.read_text(encoding="utf-8")[:600]
           # радиопередачи — только после полной сверки с записью
           and not (p.stem.startswith("echo-") and "сверено" in p.read_text(encoding="utf-8")[:600])}
    old = {p.stem: p for p in (DATA / "video" / "transcripts_v1").glob("*.md")}
    return [new.get(vid) or old[vid] for vid in sorted(set(new) | set(old))]


def export_talks(out: Path) -> list[dict]:
    catalog = {}
    cat_file = DATA / "video" / "catalog.jsonl"
    for line in cat_file.read_text(encoding="utf-8").splitlines():
        v = json.loads(line)
        catalog[v["id"]] = v
    for local in (DATA / "video" / "audio").glob("*.json"):  # записи не с YouTube: радиопередачи, аудио с сайта
        catalog.setdefault(local.stem, json.loads(local.read_text(encoding="utf-8")))
    index = []
    for path in talk_sources():
        if path.stem in DUPLICATE_VIDEOS:
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        header_end = next(i for i, l in enumerate(lines) if l.startswith("["))
        header = "\n".join(lines[:header_end])
        title = lines[0].lstrip("# ").strip()
        url = next((l.strip() for l in lines[1:4] if l.startswith("http")), None)
        partial = re.search(r"ЧАСТИЧНО: готово (\d+) из (\d+)", header)
        v = catalog.get(path.stem, {})
        uploaded = v.get("upload_date")
        uploaded = f"{uploaded[:4]}-{uploaded[4:6]}-{uploaded[6:]}" if len(uploaded or "") == 8 else None
        date = event_date(title) or event_date(v.get("description") or "")
        meta = {
            "id": f"talk-{path.stem}",
            "type": "расшифровка",
            "title": title,
            "date": date,
            "url": url,
            "channel": v.get("channel"),
            "page": v.get("page"),
            "uploaded": uploaded,
            "duration_min": round(v["duration"] / 60) if v.get("duration") else None,
            "complete": not partial,
            "transcription": "автоматическая (Gemini через agy), с разметкой говорящих; возможны ошибки",
        }
        note = ("*Автоматическая расшифровка с разметкой говорящих. Песни указаны одной строкой. "
                "Время — от начала записи.*")
        if partial:
            note += f"\n\n*Расшифровка не закончена: готово {partial.group(1)} из {partial.group(2)} фрагментов.*"
        out_path = out / "texts" / "talks" / f"{date or uploaded or '0000-00-00'}_{path.stem}_{slug(title)}.md"
        transcript = "\n\n".join(without_private(path.stem, l) for l in lines[header_end:] if l.strip())
        transcript = without_poems(path.stem, transcript)
        write_doc(out_path, meta, note + "\n\n" + transcript)
        index.append({**meta, "path": out_path.relative_to(out).as_posix()})
    return index


# ---------- интервью ----------

def export_interviews(out: Path) -> list[dict]:
    path = DATA / "interviews.jsonl"
    if not path.exists():
        return []
    index = []
    for line in path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        meta = {"id": f"interview-{r['id']}", "type": "интервью", "title": r["title"], "date": r["date"],
                "date_note": r.get("date_note"), "where": r["where"], "url": r["url"]}
        file = out / "texts" / "interviews" / f"{r['date']}_{slug(r['id'], 40)}.md"
        write_doc(file, meta, f"*{r['where']}, {r.get('date_note') or r['date']}. Источник: <{r['url']}>*\n\n{paragraphs(r['text'])}")
        index.append({**meta, "path": file.relative_to(out).as_posix()})
    return index


# ---------- говорят о нём ----------

def export_about(out: Path) -> list[dict]:
    """Свидетельства и воспоминания других людей: по файлу на свидетельство."""
    path = DATA / "about.jsonl"
    if not path.exists():
        return []
    index = []
    for line in path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        meta = {"id": f"about-{r['id']}", "type": "о нём", "title": f"{r['author']}: {r['where']}",
                "author": r["author"], "date": r["date"], "kind": r["kind"], "url": r["url"]}
        body = f"*{r['author']} — {r['where']}" + (f", {r['date']}" if r["date"] else "") + \
               f". Источник: <{r['url']}>*\n\n{paragraphs(r['text'])}"
        file = out / "texts" / "about" / f"{r['date'] or '0000-00-00'}_{slug(r['author'], 30)}_{slug(r['id'], 40)}.md"
        write_doc(file, meta, body)
        index.append({**meta, "path": file.relative_to(out).as_posix()})
    return index


# ---------- репертуар ----------

def export_repertoire(out: Path):
    """texts/repertoire.md (таблица + все исполнения) и texts/repertoire.json (данные целиком)."""
    path = DATA / "repertoire.json"
    if not path.exists():
        return
    songs = json.loads(path.read_text(encoding="utf-8"))

    def authors(s):
        m, l = ", ".join(s["music"]), ", ".join(s["lyrics"])
        if not m and not l:
            return "не указаны"
        text = m if m == l else " — ".join(x for x in (f"муз. {m}" if m else "", f"ст. {l}" if l else "") if x)
        return text + {"модель": " *(по определению модели)*", "эфир": " *(назван в эфире)*"}.get(s["authors_source"], "")

    def anchor(i):
        return f"song-{i + 1}"

    total = sum(len(s["performances"]) for s in songs)
    lines = ["# Песни в исполнении Александра Николаевича Костромина", "",
             "Собрано из программ вечеров «Споём вместе!» (сайт ЦАП), треклистов его концертов (форум ЦАП), "
             "записей выступлений и аудио. Авторы — как указаны в программах и треклистах; где источник авторов "
             "не называл, они определены автоматически и помечены; «назван в эфире» — автора назвали в самой передаче "
             "(иногда только автора музыки или только стихов). Для каждого исполнения — дата, событие, "
             "партнёры и ссылка на источник; если нашлась запись — ссылка ▶ на видео или аудио с нужной минуты. "
             "Время взято из разметки в описаниях видео на YouTube, из расшифровок или найдено по первой строке "
             "песни в автосубтитрах YouTube. «≈» — время примерное (неуверенная разметка или поиск по субтитрам): "
             "песня может начинаться на минуту-полторы раньше или позже. "
             "У концертов из треклистов форума указан номер трека и длительность в релизе. "
             "У радиопередач ссылка открывает запись целиком, время указано рядом.", "",
             f"Песен: {len(songs)}. Исполнений: {total} "
             f"(пел — {sum(s['sang'] for s in songs)}, аккомпанировал — {sum(s['accompanied'] for s in songs)}; "
             f"с записью — {sum(s.get('recorded', 0) for s in songs)}).", "",
             "| № | Песня | Первая строка | Авторы | Пел | Аккомп. | Записей | Впервые | Последний раз |",
             "|---|---|---|---|---|---|---|---|---|"]
    for i, s in enumerate(songs):
        dates = [p["date"] for p in s["performances"] if p["date"]]
        row = [f"[{i + 1}](#{anchor(i)})", s["title"], s["first_line"], authors(s), str(s["sang"]),
               str(s["accompanied"]), str(s.get("recorded", 0)), min(dates) if dates else "", max(dates) if dates else ""]
        lines.append("| " + " | ".join(x.replace("|", "/") for x in row) + " |")
    lines += ["", "## Исполнения", ""]
    for i, s in enumerate(songs):
        lines.append(f'<a id="{anchor(i)}"></a>')
        lines.append(f"### {i + 1}. {s['title']}" + (f" («{s['first_line']}»)" if s["first_line"] else ""))
        lines.append(f"Авторы: {authors(s)}" + (f". {s['note']}" if s.get("note") else ""))
        lines.append("")
        for p in s["performances"]:
            who = f"; с ним: {', '.join(p['with'])}" if p["with"] else ""
            rec, extra = p.get("recording"), ""
            if p.get("track"):
                extra += f"; трек {p['track']} ({p['duration']})"
            if p.get("remark"):
                extra += f"; {p['remark']}"
            if rec and rec["url"] != p["url"]:
                at = f" {'≈' if rec.get('approx') else ''}{rec['time']}" if rec.get("time") else ""
                kind = "аудио" if rec["url"].endswith(".mp3") else "видео"
                extra += f"; ▶ [{kind}{at}]({rec['url']})"
            elif rec and rec.get("time") and rec["time"] != "0:00":
                extra += f"; ▶ с {'≈' if rec.get('approx') else ''}{rec['time']}"
            lines.append(f"- {p['date'] or 'дата неизвестна'} — {p['event']} — {p['role']}{who} "
                         f"([{p['source']}]({p['url']}){extra})")
        lines.append("")
    (out / "texts" / "repertoire.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "texts" / "repertoire.json").write_text(json.dumps(songs, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------- статья на Бард-Вики ----------

WIKI_PAGE = "https://bard-wiki.net/wiki/" + quote_url("Костромин,_Александр_Николаевич")


WIKI_NOTES = {  # версии, сохранённые без пояснения: что в них сделано (по сравнению текстов)
    20252: "заполнены карточка и биография", 20255: "добавлена вводная строка", 20256: "указаны страна и город",
    42958: "возвращены карточка и фотография", 42988: "рассказ о работе с Витой Левинсон, записи их концертов",
    42992: "уточнено место рождения", 42993: "исправлена опечатка"}


def export_wiki(out: Path):
    """bard-wiki/: статья о нём на Бард-Вики и все её версии (scraper/bardwiki.py), подготовленная,
    но ещё не сохранённая на вики правка (draft.wiki) и блоки исполнений для страниц песен."""
    src = DATA / "bardwiki"
    if not (src / "revisions.jsonl").exists():
        return
    dest = out / "bard-wiki"
    if dest.exists():
        shutil.rmtree(dest)
    (dest / "versions").mkdir(parents=True)
    revs = [json.loads(l) for l in (src / "revisions.jsonl").read_text(encoding="utf-8").splitlines()]
    rows, prev = [], None
    for r in revs:
        if prev and r["text"] == prev["text"]:
            continue  # переименование страницы: текст не менялся
        name = f"{r['date'][:10]}_{r['revid']}.wiki"
        (dest / "versions" / name).write_text(redact(r["text"]).rstrip() + "\n", encoding="utf-8")
        note = r["comment"] or WIKI_NOTES.get(r["revid"]) or ("страница создана" if not prev else "")
        diff = f"[что изменилось](https://bard-wiki.net/index.php?diff={r['revid']})" if prev else ""
        rows.append(f"| {r['date'][:10]} | [{r['revid']}](versions/{name}) | {len(r['text'])} | "
                    f"{note.replace('|', '/')} | [на вики](https://bard-wiki.net/index.php?oldid={r['revid']}) {diff} |")
        prev = r
    last = revs[-1]
    (dest / "article.wiki").write_text(redact(last["text"]).rstrip() + "\n", encoding="utf-8")
    draft = src / "draft.wiki"
    pending = draft.exists() and draft.read_text(encoding="utf-8").strip() != last["text"].strip()
    lines = ["# Статья об А. Н. Костромине на Бард-Вики", "",
             f"[Костромин, Александр Николаевич]({WIKI_PAGE}) — страница в открытой энциклопедии авторской песни "
             "[Бард-Вики](https://bard-wiki.net/). Здесь хранятся её текст в вики-разметке и все версии: "
             "если вики окажется недоступна, статью можно будет восстановить.", "",
             "| Файл | Что это |", "|---|---|",
             f"| [article.wiki](article.wiki) | Опубликованный текст: версия {last['revid']} от {last['date'][:10]} |"]
    if pending:
        (dest / "draft.wiki").write_text(redact(draft.read_text(encoding="utf-8")).rstrip() + "\n", encoding="utf-8")
        lines.append("| [draft.wiki](draft.wiki) | Подготовленная дополненная версия, **на вики ещё не сохранена** |")
    if (src / "performances.md").exists():
        (dest / "performances.md").write_text((src / "performances.md").read_text(encoding="utf-8").rstrip() + "\n",
                                              encoding="utf-8")
        lines.append("| [performances.md](performances.md) | Готовые блоки исполнений для страниц песен |")
    lines += ["| [versions/](versions) | Все версии статьи, по файлу на версию |", "",
              "## Версии", "", "| Дата | Версия | Знаков | Пояснение | Ссылки |", "|---|---|---|---|---|", *reversed(rows), "",
              "Даты — по всемирному времени. Версии, где текст не менялся (переименование страницы), пропущены.", "",
              "Статью писали разные участники вики; авторы каждой правки указаны в "
              "[истории страницы](https://bard-wiki.net/index.php?title="
              f"{quote_url('Костромин,_Александр_Николаевич')}&action=history). Права на текст принадлежат им.", ""]
    (dest / "README.md").write_text("\n".join(lines), encoding="utf-8")


# ---------- портрет ----------

def export_persona(out: Path):
    """В архив идёт только портрет, без служебных фрагментов рабочей версии."""
    (out / "persona").mkdir(parents=True, exist_ok=True)
    portrait = (ROOT / "persona" / "portrait.md").read_text(encoding="utf-8")
    portrait = re.sub(r"\nДокумент — основа для .*?\n\n", "\n", portrait, flags=re.S)
    portrait = re.sub(r"\n---\n\n## 4\. .*\Z", "\n", portrait, flags=re.S)
    portrait = portrait.replace("в `data/` (форум — post_id, сайт — page_N, видео — YouTube id и таймкод)",
                                "в `texts/` (форум — номер сообщения, сайт — page_N, видео — YouTube id и таймкод)")
    (out / "persona" / "portrait.md").write_text(portrait.rstrip() + "\n", encoding="utf-8")


def write_llms_txt(out: Path, index: list[dict]):
    groups = [("Портрет", None), ("Статьи и доклады", "статья"), ("Методика гитарной школы", "методика"),
              ("Интервью", "интервью"), ("Расшифровки лекций, концертов и радиопередач", "расшифровка"),
              ("Говорят о нём", "о нём"),
              ("Форум ЦАП", "форум")]
    lines = ["# Архив Александра Николаевича Костромина (1951–2026)", "",
             "> Тексты гитариста, педагога и художественного руководителя Московского центра авторской песни: "
             "статьи, методика, расшифровки выступлений и сообщения на форуме ЦАП. "
             "Каждый файл — Markdown с YAML-шапкой (источник, дата, ссылка).", ""]
    for name, kind in groups:
        lines.append(f"## {name}")
        if kind is None:
            lines += ["- [Портрет: биография, манера, взгляды](persona/portrait.md)"]
            if (out / "texts" / "repertoire.md").exists():
                lines.append("- [Песни в его исполнении](texts/repertoire.md)")
            if (out / "people" / "README.md").exists():
                lines.append("- [Люди вокруг него: кто есть кто, связь с ним, кого легко перепутать](people/README.md)")
            if (out / "bard-wiki" / "README.md").exists():
                lines.append("- [Статья на Бард-Вики и её версии](bard-wiki/README.md)")
        else:
            items = [i for i in index if i["type"] == kind]
            items.sort(key=lambda i: (i.get("date") or i.get("uploaded") or "", i["path"]))
            for i in items:
                when = i.get("date") or i.get("uploaded") or ""
                lines.append(f"- [{i['title']}]({i['path']}){': ' + when if when else ''}")
        lines.append("")
    (out / "llms.txt").write_text("\n".join(lines), encoding="utf-8")


def main():
    out = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else Path.home() / "dev" / "kostromin-archive"
    out.mkdir(parents=True, exist_ok=True)
    if (out / "texts").exists():
        shutil.rmtree(out / "texts")
    index = (export_site(out) + export_interviews(out) + export_talks(out) + export_about(out)
             + export_forum(out))
    export_persona(out)
    export_repertoire(out)
    export_wiki(out)
    export_people(out)  # после текстов: каждая цитата ищется в выгруженных документах
    write_llms_txt(out, index)
    (out / "texts" / "index.jsonl").write_text(
        "".join(json.dumps(i, ensure_ascii=False) + "\n" for i in index), encoding="utf-8")

    counts = defaultdict(int)
    for i in index:
        counts[i["type"]] += 1
    size = sum(p.stat().st_size for p in (out / "texts").rglob("*.md"))
    print(", ".join(f"{k}: {v}" for k, v in counts.items()) + f"; всего {size / 1e6:.1f} МБ текста")
    print(f"экспортировано -> {out}  ({datetime.now():%Y-%m-%d %H:%M})")


if __name__ == "__main__":
    main()
