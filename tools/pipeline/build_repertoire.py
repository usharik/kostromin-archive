"""Список песен, которые исполнял А.Н. Костромин: авторы и все известные исполнения (когда, где, с кем).

Источники (по убыванию надёжности авторства):
  1. программы вечеров «Споём вместе!» с сайта ЦАП (data/site_pages.jsonl): кто пел, название,
     первая строка, авторы стихов и музыки, дата вечера; отмечено, пел он или аккомпанировал;
  2. треклисты его концертов на форуме ЦАП (data/setlists_forum.json, архивист Pit_);
  3. расшифровки записей (data/video/transcripts, только новые, сверенные с записью): [ПЕСНЯ: …; кто поёт];
  4. названия отдельных видео-песен на YouTube и аудио «Зимородка-2003»;
  5. поминутная разметка песен в описаниях видео на YouTube (у большинства записей «Споём вместе!»
     и концертов): по ней к исполнениям из программ и треклистов привязывается запись с нужной минутой,
     а для концертов без программы — добавляются сами исполнения;
  6. радиопередачи «Авторская песня» на «Эхе Москвы» (расшифровки echo-*) — как п. 3, плюс песни,
     которым он аккомпанировал в студии Городницкому;
  7. сольный альбом «Синяя лодка» (2003) — список песен с bards.ru.

Время начала песни, проверенное по звуку, лежит в data/video/time_fixes.json («видео:секунда» -> секунда)
и заменяет время из разметки.

У каждого исполнения, для которого нашлась запись, есть поле recording: ссылка на видео/аудио
с нужного места (url), время (time), название записи (title), approx=True — если разметка помечена
как неуверенная. У песен из треклистов форума — номер трека и длительность в релизе (track, duration).

Авторы берутся ИЗ ИСТОЧНИКОВ. Модель (Gemini через agy) только приводит имена к именительному падежу
и разбирает упоминания без явных авторов; такие авторы помечаются authors_source="модель".

    .venv/bin/python pipeline/build_repertoire.py
Результат: data/repertoire.json
"""

import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CACHE = DATA / "repertoire_cache"
OUT = DATA / "repertoire.json"
PARSED = DATA / "repertoire_parsed.json"  # разобранные упоминания песен
MODEL = os.environ.get("REPERTOIRE_MODEL", "gemini-4-hydrogen-high")
BATCH = 40
WORKERS = 4

sys.path.insert(0, str(ROOT / "pipeline"))
from build_corpus import DUPLICATE_VIDEOS  # noqa: E402
from export import event_date  # noqa: E402

AUTHORS_START = re.compile(r"\b(Стихи|Слова|Музыка|Муз\.|Сл\.|Народн|Автор|Перевод|Мелодия|Текст)", re.I)
SONG_LINE = re.compile(r"^\s*(\d{1,2})\.\s*(.+)$")
SKIP_PERFORMER = re.compile(r"отделение|Вернуться|Перейти|ПРОГРАММА|Викторина|^«|г\.,|Политехнич|Лекторий|КЦ |ЦАП,")


def norm(s: str) -> str:
    return re.sub(r"[^а-яёa-z0-9]+", " ", (s or "").lower().replace("ё", "е")).strip()


def first_line_key(s: str) -> str:
    # без пробелов: расшифровки по-разному делят слова («Рост у меня» / «Росту меня»)
    return "".join(norm(s).split())[:20]


def split_song(text: str) -> dict:
    """«первая строка» НАЗВАНИЕ Авторы  /  НАЗВАНИЕ («первая строка») Авторы  -> части."""
    text = text.strip()
    fl = re.search(r"[«\"]([^»\"]{3,}?)[»\"]", text)
    first_line = fl.group(1).strip(" .…") if fl else ""
    rest = (text[:fl.start()] + " " + text[fl.end():]) if fl else text
    rest = re.sub(r"[()]", " ", rest)
    a = AUTHORS_START.search(rest)
    authors = rest[a.start():].strip(" .,;") if a else ""
    title = (rest[:a.start()] if a else rest).strip(" .,;—-")
    title = re.sub(r"\s+", " ", title)
    if title.isupper():
        title = title.capitalize()
    return {"title": title or first_line, "first_line": first_line, "authors_raw": authors}


# ---------- 1. упоминания ----------

def from_programs() -> list[dict]:
    out = []
    pages = [json.loads(l) for l in (DATA / "site_pages.jsonl").read_text(encoding="utf-8").splitlines()]
    for p in pages:
        if not re.search(r"ПРОГРАММА", p["title"]):
            continue
        num = re.search(r"№\s*(\d+)", p["title"])
        event = f"«Споём вместе!» №{num.group(1)}" if num else "«Споём вместе!»"
        name = re.search(r"№\s*\d+\s*[«\"]([^»\"]+)", p["title"])
        if name:
            event += f" «{name.group(1).strip()}»"
        date = event_date(p["title"]) or event_date(p["text"][:400])
        performers = ""
        for line in p["text"].split("\n"):
            line = line.strip()
            if not line:
                continue
            m = SONG_LINE.match(line)
            if m:
                if "Костромин" in performers:
                    accomp = re.search(r"аккомпанир\w*[^\n]*Костромин", performers)
                    others = [x.strip() for x in re.split(r",| и |аккомпанир\w*", performers)
                              if x.strip() and "Костромин" not in x]
                    out.append({**split_song(m.group(2)), "source": "программа «Споём вместе!»",
                                "role": "аккомпанировал" if accomp else "пел",
                                "with": [o for o in others if len(o) > 3], "event": event, "date": date,
                                "url": p["url"], "explicit_authors": True})
            elif not SKIP_PERFORMER.search(line) and len(line) < 160:
                performers = line
    return out


def from_setlists() -> list[dict]:
    out, seen_dates = [], set()
    path = DATA / "setlists_forum.json"
    if not path.exists():
        return out
    for post in json.loads(path.read_text(encoding="utf-8")):
        date = event_date(post["topic"])
        if date in seen_dates:
            continue  # один концерт выложен в двух темах
        seen_dates.add(date)
        for line in post["text"].splitlines():
            m = re.match(r"^\s*(\d+)\.\s*(.+?)\s*\((\d{1,2}:\d{2})\)\s*(?:-\s*(.*))?$", line)
            if not m:
                continue
            track, body, duration, remark = m.group(1), m.group(2), m.group(3), (m.group(4) or "").strip()
            if re.search(r"Вступительн|слово|Антракт|Аплодисмент|^\[", body, re.I):
                continue
            # «Название (Первая строка…) (Музыка - Стихи)» или «(муз. и ст. Автора)»
            parts = re.findall(r"\(([^()]*)\)", body)
            title = re.sub(r"\([^()]*\)", "", body).strip()
            first_line = next((x for x in parts if "…" in x or "..." in x), "").strip(" .…")
            authors = next((x for x in parts[::-1] if x and x is not first_line and
                            (" - " in x or re.search(r"муз|ст\.|сл\.", x))), "")
            if " - " in authors and not re.search(r"муз|ст\.", authors):
                music, lyrics = [a.strip() for a in authors.split(" - ", 1)]
                authors = f"Музыка {music}, стихи {lyrics}"
            with_whom = re.findall(r"(Наталья Быстрова|Максим Кривошеев|Сергей Крылов)", post["topic"])
            out.append({"title": title, "first_line": first_line, "authors_raw": authors,
                        "source": "треклист концерта (форум ЦАП)", "role": "пел", "with": with_whom,
                        "event": post["topic"], "date": date,
                        "url": f"https://www.ksp-msk.ru/forum/viewtopic.php?p={post['post_id']}#p{post['post_id']}",
                        "explicit_authors": bool(authors), "track": track, "duration": duration,
                        "remark": remark})
    return out


RADIO_NAMES = {"карим": "Игорь Каримов", "болтянск": "Нателла Болтянская", "городницк": "Александр Городницкий",
               "яновск": "Андрей Яновский", "быстров": "Наталья Быстрова", "крылов": "Галина Крылова"}


def radio_continuation(raw: str, sec: int, prev: tuple | None, speech: bool) -> bool:
    """Та же песня, что и в предыдущей строке: расшифровка идёт кусками по 10 минут, и песня на стыке
    записана дважды; длинные песни иногда размечены как «продолжение»/«окончание» или повтором названия."""
    if prev is None:
        return False
    if sec % 600 == 0 and not speech:
        return True
    if sec - prev[1] < 360 and raw.rsplit(";", 1)[0] == prev[0].rsplit(";", 1)[0]:
        return True  # запнулись и начали заново
    if re.search(r"продолжение|окончание|фрагмент песни", raw, re.I) or re.match(r"\W*(\.\.\.|…)", raw):
        return True
    names = lambda x: {norm(q) for q in re.findall(r"«([^«»]{5,})»", x)}  # noqa: E731
    return sec - prev[1] < 360 and bool(names(raw) & names(prev[0]))


def from_transcripts(catalog: dict, radio: bool = False) -> list[dict]:
    """radio=False — видеозаписи, True — радиопередачи (echo-*): у них ссылка на mp3, без перехода к минуте."""
    out = []
    for path in sorted((DATA / "video" / "transcripts").glob("*.md")):
        if path.stem in DUPLICATE_VIDEOS or path.stem.startswith("echo-") != radio:
            continue
        text = path.read_text(encoding="utf-8")
        if radio and ("ЧАСТИЧНО" in text[:600] or "сверено" in text[:600]):
            continue  # передачи — только после полной расшифровки и сверки, как и в архиве
        lines = text.splitlines()
        title = lines[0].lstrip("# ").strip()
        v = catalog.get(path.stem, {})
        date = event_date(title) or event_date(v.get("description") or "")
        prev, speech = None, False
        for line in lines:
            m = re.match(r"^\[(\d\d):(\d\d):(\d\d)\]\s*\[ПЕСНЯ:\s*(.+?)\]\s*$", line.strip())
            if not m:
                speech = speech or bool(re.match(r"^\[[\d:]+\]\s*[^\[\s]", line))
                continue
            raw = m.group(4)
            if radio:
                at = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
                same = radio_continuation(raw, at, prev, speech)
                prev, speech = (raw, at), False
                if same:
                    continue
            performer = raw.rsplit(";", 1)[1] if ";" in raw else ""
            role = "пел"
            if "костромин" not in performer.lower():
                # в студии Городницкому аккомпанировал он
                if not (radio and re.match(r"\W*(поёт|поют)?\s*(Александр\s+)?Городницк", performer, re.I)
                        and "запис" not in raw.lower()):
                    continue
                role = "аккомпанировал"
            elif re.search(r"(гитара|аккомпан\w*)\W*(Александр\s+)?Костромин", performer, re.I):
                role = "аккомпанировал"
            sec = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
            others = [re.sub(r"^подпева\w+\s+", "", x.strip()) for x in re.split(r",| и |поют|поёт", performer)]
            others = ["Вита Левинсон" if x.lower() == "левинсон" else x for x in others
                      if x and "костромин" not in x.lower() and x.lower() != "зал"]
            if radio:
                others = [full for part, full in RADIO_NAMES.items() if part in performer.lower()]
            url = (next(l.strip() for l in lines[1:4] if l.startswith("http")) if radio
                   else f"https://www.youtube.com/watch?v={path.stem}&t={sec}s")
            out.append({"raw": raw.rsplit(";", 1)[0], "source": "радиопередача" if radio else "запись выступления",
                        "role": role, "with": others, "event": title, "date": date, "url": url,
                        "explicit_authors": False,
                        "recording": {"url": url, "time": hms(sec), "title": title, "approx": False}})
    return out


def from_videos_and_audio(catalog: dict) -> list[dict]:
    out = []
    for v in catalog.values():
        t = v.get("title") or ""
        if "Костромин" in t and (v.get("duration") or 999) < 600 and \
                not re.search(r"Игорь|Тимофей|Никита|Дмитрий Костромин|Костромин Дмитрий|Памяти|Умер", t):
            up = v.get("upload_date") or ""
            out.append({"raw": t, "source": "видео на YouTube", "role": "пел",
                        "with": re.findall(r"(Наталья Быстрова|Иван Васильев|Матюшин|Евстигнеев)", t),
                        "event": f"видео ({v.get('channel')})",
                        "date": event_date(t) or (f"{up[:4]}-{up[4:6]}-{up[6:]}" if up else None),
                        "url": v["url"], "explicit_authors": False,
                        "recording": {"url": v["url"], "time": "0:00", "title": t, "approx": False}})
    for raw, url, ev in [("«Синяя лодка» (С. Чистиков — Б. Ахмадулина)", "masterzim2003/15", "Концерт мэтров и мастеров"),
                         ("«Корень зла»", "masterzim2003/16", "Концерт мэтров и мастеров"),
                         ("Органист (М. Анчаров)", "classic2003/track03", "Концерт классической АП"),
                         ("«Глянь, — полночь...»", "jumor2003/track01", "Концерт «Юмор в бардовской песне»")]:
        out.append({"raw": raw, "source": "аудио (КСП «Поиск»)", "role": "пел", "with": [],
                    "event": f"фестиваль «Зимородок-2003», Саров — {ev}", "date": "2003-01-31",
                    "url": f"https://www.ksppoisk.ru/images/audio/{url}.mp3", "explicit_authors": False,
                    "recording": {"url": f"https://www.ksppoisk.ru/images/audio/{url}.mp3", "time": None,
                                  "title": f"«Зимородок-2003» — {ev} (аудио)", "approx": False}})
    return out


ALBUM_URL = "https://web.archive.org/web/2022/http://www.bards.ru/archives/albom_show.php?id=1302"
A = {"Г": "Александр Городницкий", "М": "Новелла Матвеева", "К": "Евгений Клячкин", "Ан": "Михаил Анчаров",
     "Ад": "Юрий Аделунг", "Гал": "Александр Галич", "З": "Алла Зимина", "Ст": "Пётр Старчик"}
ALBUM = [  # «Синяя лодка», студия «Остров», 2003: название, музыка, стихи (как на bards.ru)
    ("Приглашение к плаванию", "Г", ""), ("Братья капитаны", "М", ""), ("Синее море", "М", ""),
    ("Дельфиния", "М", ""), ("Синяя лодка", "Сергей Чистиков", "Белла Ахмадулина"),
    ("Мелодия в ритме лодки", "К", ""), ("Острова в океане", "Г", ""), ("Моряк, покрепче вяжи узлы", "Г", ""),
    ("Баллада об относительности возраста", "Ан", ""),
    ("Органист", "Ан", ""),
    ("Менуэт", "М", ""), ("Звук шагов", "Ан", ""), ("Только я пришёл из бани...", "Ад", ""), ("Карнавал", "Ад", ""),
    ("Большая апрельская баллада", "Ан", ""), ("Мы пойдём за белыми грибами в лес...", "З", ""),
    ("Романс Арлекина", "К", "Иосиф Бродский"), ("33-й трамвай", "Ст", "Александр Радковский"),
    ("Григорий Саввич", "Ст", "Александр Радковский"), ("Донской монастырь", "Г", ""), ("Ночной дозор", "Гал", ""),
    ("История о том, как Клим Петрович Коломийцев восстал против экономической помощи слаборазвитым странам",
     "Гал", ""), ("Русские плачи", "Дмитрий Межевич", "Александр Галич"), ("Степной романс", "Ад", ""),
    ("Ещё раз о чёрте", "Гал", "")]


def from_album() -> list[dict]:
    out = []
    for n, (title, music, lyrics) in enumerate(ALBUM, 1):
        music = A.get(music, music)
        out.append({"title": title, "first_line": "", "music": [music], "lyrics": [lyrics or music], "note": "",
                    "authors_source": "альбом", "source": "альбом «Синяя лодка» (bards.ru)", "role": "пел",
                    "with": [], "event": f"сольный альбом «Синяя лодка» (студия «Остров»), дорожка {n}",
                    "date": "2003", "url": ALBUM_URL})
    return out


NOT_A_SONG = re.compile(r"^(Рассказ про историю песни|Александр Костромин\. О )")  # рассказы в программах и треклистах


def merge_same(groups: dict) -> int:
    """Сводит записи одной песни, разошедшиеся из-за длины первой строки, опечатки или отсутствия автора.
    Список просмотрен вручную: data/repertoire_same.json — группы пар [название, первая строка]."""
    path = DATA / "repertoire_same.json"
    n = 0
    for same in json.loads(path.read_text(encoding="utf-8")) if path.exists() else []:
        keys = []
        for title, line in same:
            hits = [k for k, ms in groups.items() if any(m["title"] == title for m in ms)
                    and (any(m["first_line"] == line for m in ms) if line else not any(m["first_line"] for m in ms))]
            keys += [k for k in hits if k not in keys]
        for k in keys[1:]:
            groups[keys[0]] += groups.pop(k)
            n += 1
    return n


def drop_continuations(ms: list[dict]) -> list[dict]:
    """Одна песня в одной записи с разрывом меньше 6 минут — это продолжение, а не второе исполнение."""
    out, last = [], {}
    for m in ms:
        at = re.search(r"v=([\w-]{11})&t=(\d+)s", (m.get("recording") or {}).get("url", ""))
        if at and m["source"] == "запись выступления":
            sec = int(at.group(2))
            if any(abs(sec - t) < 360 for t in last.get(at.group(1), [])):
                continue
            last.setdefault(at.group(1), []).append(sec)
        out.append(m)
    return out


def apply_time_fixes(perfs: list[dict]) -> int:
    """Проверенное по звуку начало песни вместо времени из разметки или расшифровки."""
    path = DATA / "video" / "time_fixes.json"
    fixes = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    n = 0
    for m in perfs:
        rec = m.get("recording")
        at = re.fullmatch(r"https://www\.youtube\.com/watch\?v=([\w-]{11})&t=(\d+)s", rec["url"]) if rec else None
        sec = fixes.get(f"{at.group(1)}:{at.group(2)}") if at else None
        if sec is None:
            continue
        url = f"https://www.youtube.com/watch?v={at.group(1)}&t={sec}s"
        if m["url"] == rec["url"]:
            m["url"] = url
        m["recording"] = {**rec, "url": url, "time": hms(sec), "approx": False}
        n += 1
    return n


# ---------- поминутная разметка в описаниях видео ----------

STAMP = re.compile(r"^\s*(\d{1,2}(?::\d\d){1,2})\s*(?:→|—|–|-)?\s*(.+)$")
BLOCK = re.compile(r"^(?!\s*\d)\s*(.+?)\s*\((\d{1,2}(?::\d\d){1,2})\)\s*$")  # «Исполнители (12:34)»
NOT_SONG = re.compile(r"^(Начало|Антракт|Викторина|Вступительн|Перерыв|Конец|Финал|Аплодисмент)", re.I)
UNSURE = re.compile(r"\s*(🤔|❓)\s*")


def hms(sec: int) -> str:
    h, rest = divmod(sec, 3600)
    return f"{h}:{rest // 60:02d}:{rest % 60:02d}" if h else f"{rest // 60}:{rest % 60:02d}"


def to_sec(stamp: str) -> int:
    sec = 0
    for x in stamp.split(":"):
        sec = sec * 60 + int(x)
    return sec


def video_chapters(catalog: dict) -> list[dict]:
    """Строки «12:34 → песня» из описаний видео (кроме дублей и видео без даты).
    performers — ближайший предшествующий блок «Исполнители (12:34)», если он есть."""
    out = []
    for v in catalog.values():
        if v["id"] in DUPLICATE_VIDEOS:
            continue
        title = v.get("title") or ""
        date = event_date(title) or event_date(v.get("description") or "")
        if not date:
            continue
        performers, n = None, 0
        for line in (v.get("description") or "").splitlines():
            b = BLOCK.match(line)
            if b and "→" not in line and not STAMP.match(line):
                performers = b.group(1).strip()
                continue
            m = STAMP.match(line)
            if not m or NOT_SONG.match(m.group(2).strip()):
                continue
            text = m.group(2).strip()
            sec = to_sec(m.group(1))
            if sec > (v.get("duration") or 10 ** 6):
                continue
            n += 1
            out.append({"video": v["id"], "video_title": title, "date": date, "sec": sec,
                        "text": UNSURE.sub(" ", text).strip(), "approx": bool(UNSURE.search(text)),
                        "performers": performers})
    return out


def chapter_matches(m: dict, text: str) -> bool:
    t = " " + norm(text) + " "
    fl = norm(m.get("first_line") or "").split()[:4]
    if len(fl) >= 3 and " " + " ".join(fl) + " " in t:
        return True
    title = norm(m.get("title") or "")
    return len(title) >= 6 and " " + title + " " in t


def chapter_recording(c: dict) -> dict:
    return {"url": f"https://www.youtube.com/watch?v={c['video']}&t={c['sec']}s", "time": hms(c["sec"]),
            "title": c["video_title"], "approx": c["approx"]}


def attach_recordings(perfs: list[dict], chapters: list[dict]) -> set:
    """Исполнениям из программ/треклистов — запись с той же датой и той же песней. Возвращает
    использованные строки разметки (id(c))."""
    by_date = defaultdict(list)
    for c in chapters:
        by_date[c["date"]].append(c)
    used = set()
    for m in perfs:
        for c in by_date.get(m["date"], []):
            if id(c) not in used and chapter_matches(m, c["text"]):
                m["recording"] = chapter_recording(c)
                used.add(id(c))
                break
    return used


SUBS = DATA / "video" / "subs"


def stems5(text: str) -> list[str]:
    return [w[:5] for w in re.findall(r"[а-яё]+", (text or "").lower().replace("ё", "е")) if len(w) >= 3]


def locate_in_subs(first_line: str, subs: list[dict], win: int = 4) -> int | None:
    """Секунда, где в автосубтитрах звучит первая строка песни. Строго: не меньше 4 значимых слов,
    совпало ≥80%; если лучшее совпадение встречается в далёких местах (припев, анонс) — не берём.
    Проверено на 546 исполнениях с известным временем: 98% найденного — в пределах 1,5 минуты."""
    q = stems5(first_line)[:6]
    if len(q) < 4 or not subs:
        return None
    hits = []
    for i in range(len(subs)):
        window = set(stems5(" ".join(x["text"] for x in subs[i:i + win])))
        hits.append((sum(x in window for x in q) / len(q), subs[i]["t"]))
    top = max(h[0] for h in hits)
    if top < 0.8:
        return None
    cands = [t for sc, t in hits if sc == top]
    return None if max(cands) - min(cands) > 240 else int(min(cands))


def attach_by_subs(perfs: list[dict], catalog: dict) -> int:
    """Исполнениям без записи — время по автосубтитрам видео того же дня."""
    by_date = defaultdict(list)
    for v in catalog.values():
        d = event_date(v.get("title") or "") or event_date(v.get("description") or "")
        if d and v["id"] not in DUPLICATE_VIDEOS and (SUBS / f"{v['id']}.json").exists():
            by_date[d].append(v)
    cache, n = {}, 0
    for m in perfs:
        if m.get("recording") or not m.get("date") or not m.get("first_line"):
            continue
        for v in by_date.get(m["date"], []):
            subs = cache.setdefault(v["id"], json.loads((SUBS / f"{v['id']}.json").read_text(encoding="utf-8")))
            sec = locate_in_subs(m["first_line"], subs)
            if sec is not None:
                sec = max(0, sec - 5)
                m["recording"] = {"url": f"https://www.youtube.com/watch?v={v['id']}&t={sec}s", "time": hms(sec),
                                  "title": v.get("title"), "approx": True, "by": "автосубтитры"}
                n += 1
                break
    return n


def from_chapters(chapters: list[dict], used: set, covered_dates: set, transcribed: set) -> tuple[list[dict], int]:
    """Исполнения из разметки видео, которых нет в программах/треклистах. Берём, только если ясно,
    что пел или аккомпанировал он: он в блоке исполнителей или это его сольный концерт / концерт-диалог."""
    out, skipped = [], 0
    for c in chapters:
        if id(c) in used or c["video"] in transcribed or c["date"] in covered_dates:
            continue
        perf, title = c["performers"], c["video_title"]
        if perf:
            if "Костромин" not in perf:
                continue
            role = "аккомпанировал" if re.search(r"аккомпанир\w*[^()]*Костромин", perf) else "пел"
            others = [x.strip() for x in re.split(r",| и |аккомпанир\w*", perf)
                      if x.strip() and "Костромин" not in x and len(x.strip()) > 3]
        elif re.match(r"^\s*Александр Костромин\b", title) and not re.search(r"Споём|Спое?м вместе", title, re.I):
            role = "пел"
            others = re.findall(r"(?:и|,)\s*([А-ЯЁ][а-яё]+ [А-ЯЁ][а-яё]+)", title.split(".")[0])
        else:
            skipped += 1
            continue
        out.append({"raw": c["text"], "source": "видео на YouTube (разметка в описании)", "role": role,
                    "with": others, "event": title, "date": c["date"],
                    "url": chapter_recording(c)["url"], "explicit_authors": False,
                    "recording": chapter_recording(c)})
    return out, skipped


# ---------- модель ----------

def ask(prompt: str, schema: dict):
    CACHE.mkdir(parents=True, exist_ok=True)
    cache = CACHE / (hashlib.sha1(prompt.encode()).hexdigest() + ".json")
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    for attempt in range(4):
        # при неудаче модель иногда пытается читать файлы или запускать команды — запрещаем явно
        p = prompt if attempt == 0 else (prompt + "\n\nВАЖНО: не вызывай НИКАКИХ инструментов (ни чтения файлов, "
                                         "ни команд) — все данные уже в этом сообщении. Сразу ответь JSON.")
        res = subprocess.run(["agy", "--sandbox", "--model", MODEL, "--print-timeout", "900s",
                              "--output-format", "json", "--json-schema", json.dumps(schema), "-p", p],
                             cwd=CACHE, capture_output=True, text=True)
        try:
            resp = json.loads(res.stdout).get("response", "")
            data = json.loads(resp) if isinstance(resp, str) else resp
            cache.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            return data
        except Exception as e:
            print(f"  попытка {attempt + 1}: {e}; {res.stderr[-200:]}", file=sys.stderr)
    raise RuntimeError("agy не ответил")


AUTHORS_PROMPT = """Ниже — строки об авторах песен из программ концертов (как в источнике, часто в родительном
падеже: «Стихи Юрия Визбора, музыка Сергея Никитина»). Для каждой строки выдели авторов музыки и стихов
и приведи имена к виду «Имя Фамилия» в именительном падеже. Пиши ТОЛЬКО тех, кто назван в строке;
своими знаниями об авторстве не пользуйся и ничего не добавляй. «Стихи и музыка X» — X и в music, и в lyrics.
Народная — «народная». Перевод, обработка и прочие уточнения — в поле note (кратко).
Ничего не запускай. Ответь JSON {{"items": [{{"id":…, "music":[…], "lyrics":[…], "note":"…"}}]}}.

Строки:
{items}"""
AUTHORS_SCHEMA = {"type": "object", "required": ["items"], "properties": {"items": {"type": "array", "items": {
    "type": "object", "required": ["id", "music", "lyrics", "note"],
    "properties": {"id": {"type": "integer"}, "music": {"type": "array", "items": {"type": "string"}},
                   "lyrics": {"type": "array", "items": {"type": "string"}}, "note": {"type": "string"}}}}}}

PARSE_PROMPT = """Ниже — упоминания песен, которые исполнял бард Александр Костромин (из записей концертов
и названий видео). Для каждого определи:
- is_song: false, если это не песня (разговор, объявление, скороговорка, вступление) ИЛИ если из
  упоминания нельзя понять, какая именно песня (например «песня Кукина», «песня», «романс»);
- title: название песни как в упоминании (не исправляй его по памяти); first_line: первая строка,
  только если она есть в упоминании, иначе "";
- music, lyrics: авторы, «Имя Фамилия», ТОЛЬКО если они названы в самом упоминании; иначе пустые
  списки. Своими знаниями об авторстве не пользуйся — даже если уверен. Ничего не выдумывай.
Ничего не запускай. Ответь JSON {{"items": [{{"id":…, "is_song":…, "title":…, "first_line":…,
"music":[…], "lyrics":[…]}}]}}.

Упоминания:
{items}"""
PARSE_SCHEMA = {"type": "object", "required": ["items"], "properties": {"items": {"type": "array", "items": {
    "type": "object", "required": ["id", "is_song", "title", "first_line", "music", "lyrics"],
    "properties": {"id": {"type": "integer"}, "is_song": {"type": "boolean"}, "title": {"type": "string"},
                   "first_line": {"type": "string"}, "music": {"type": "array", "items": {"type": "string"}},
                   "lyrics": {"type": "array", "items": {"type": "string"}}}}}}}


def batched(prompt, schema, rows, render):
    batches = [rows[i:i + BATCH] for i in range(0, len(rows), BATCH)]

    def run(batch):
        return ask(prompt.format(items="\n".join(render(r) for r in batch)), schema)["items"]
    out = {}
    with ThreadPoolExecutor(WORKERS) as pool:
        for n, items in enumerate(pool.map(run, batches), 1):
            for it in items:
                out[it["id"]] = it
            print(f"    пачка {n}/{len(batches)}", flush=True)
    return out


# ---------- сборка ----------

def main():
    catalog = {}
    for line in (DATA / "video" / "catalog.jsonl").read_text(encoding="utf-8").splitlines():
        v = json.loads(line)
        catalog[v["id"]] = v

    structured = from_programs() + from_setlists()
    chapters = video_chapters(catalog)
    used = attach_recordings(structured, chapters)
    by_subs = attach_by_subs(structured, catalog)
    print(f"  найдено по автосубтитрам: {by_subs}")
    transcribed = {p.stem for p in (DATA / "video" / "transcripts").glob("*.md")}
    from_desc, skipped = from_chapters(chapters, used, {m["date"] for m in structured if m["date"]}, transcribed)
    # радиопередачи — в конце, чтобы прежние пачки запросов к модели не менялись и брались из кэша
    loose = from_transcripts(catalog) + from_videos_and_audio(catalog) + from_desc + from_transcripts(catalog, radio=True)
    print(f"исполнений: программы/треклисты {len(structured)} (из них с записью {len(used)}), "
          f"записи/видео/аудио {len(loose)} (из разметки описаний {len(from_desc)}; "
          f"пропущено строк разметки, где неясно, он ли пел: {skipped})")

    # 1. авторы из источников -> именительный падеж (по уникальным строкам)
    raw_authors = sorted({m["authors_raw"] for m in structured if m["authors_raw"]})
    print(f"  уникальных строк об авторах: {len(raw_authors)}")
    norm_authors = batched(AUTHORS_PROMPT, AUTHORS_SCHEMA, [{"id": i, "text": a} for i, a in enumerate(raw_authors)],
                           lambda r: f"{r['id']}: {r['text']}")
    by_raw = {a: norm_authors.get(i, {"music": [], "lyrics": [], "note": ""}) for i, a in enumerate(raw_authors)}
    for m in structured:
        a = by_raw.get(m["authors_raw"], {"music": [], "lyrics": [], "note": ""})
        m.update(music=a["music"], lyrics=a["lyrics"], note=a.get("note", ""),
                 authors_source="источник" if m["authors_raw"] else "")

    # 2. упоминания без структуры — разбор моделью
    #    уже разобранные лежат в PARSED («источник|упоминание»), модель спрашиваем только о новых
    known = json.loads(PARSED.read_text(encoding="utf-8")) if PARSED.exists() else {}
    key_of = lambda m: f"{m['source']}|{m['raw']}"  # noqa: E731
    fresh = [{"id": i, "key": k, **m} for i, (k, m) in
             enumerate({key_of(m): m for m in loose if key_of(m) not in known}.items())]
    print(f"  упоминаний без разбора (к модели): {len(fresh)}")
    answers = batched(PARSE_PROMPT, PARSE_SCHEMA, fresh, lambda r: f"{r['id']}: {r['raw']}  [{r['source']}]")
    for r in fresh:
        if r["id"] in answers:
            known[r["key"]] = {k: v for k, v in answers[r["id"]].items() if k != "id"}
    if fresh:
        PARSED.write_text(json.dumps(known, ensure_ascii=False, indent=0), encoding="utf-8")
    loose_songs = []
    for m in loose:
        p = known.get(key_of(m))
        if p and p["is_song"]:
            loose_songs.append({**m, "title": p["title"], "first_line": p["first_line"], "music": p["music"],
                                "lyrics": p["lyrics"], "note": "", "remark": p.get("remark", ""),
                                "authors_source": p.get("src", "модель") if (p["music"] or p["lyrics"]) else ""})

    loose_songs += from_album()
    structured = [m for m in structured if not NOT_A_SONG.match(m["title"])]
    print(f"  уточнено начало песни по звуку: {apply_time_fixes(structured + loose_songs)}")

    # 3. сведение: ключ — первая строка, иначе название
    groups = defaultdict(list)
    title_to_key = {}
    for m in structured + loose_songs:
        key = first_line_key(m["first_line"]) or "t:" + norm(m["title"])
        if m["first_line"]:
            title_to_key.setdefault(norm(m["title"]), key)
        groups[key].append(m)
    for key in [k for k in groups if k.startswith("t:")]:  # без первой строки — пристраиваем по названию
        target = title_to_key.get(key[2:])
        if target and target != key:
            groups[target] += groups.pop(key)
    # оставшиеся «только по названию» — к единственной другой песне с тем же названием
    by_title = defaultdict(set)
    for k, ms in groups.items():
        for m in ms:
            if m["title"]:
                by_title[norm(m["title"])].add(k)
    for key in [k for k in groups if k.startswith("t:")]:
        others = by_title.get(key[2:], set()) - {key}
        if len(others) == 1 and key in groups:
            target = others.pop()
            if target in groups:
                groups[target] += groups.pop(key)

    print(f"  сведено повторных записей одной песни: {merge_same(groups)}")
    for key in groups:
        groups[key] = drop_continuations(groups[key])

    for key, ms in groups.items():  # одно исполнение и в программе, и в записи — оставляем программу
        dated = {m["date"]: m for m in ms if m.get("authors_source") == "источник" or m["source"].startswith(("программа", "треклист"))}
        keep = []
        for m in ms:
            twin = dated.get(m["date"]) if m["date"] and m not in dated.values() else None
            if twin is not None:
                if not twin.get("recording") and m.get("recording"):
                    twin["recording"] = m["recording"]
                continue
            keep.append(m)
        groups[key] = keep

    songs = []
    for key, ms in groups.items():
        src = [m for m in ms if m.get("authors_source") == "источник" and (m["music"] or m["lyrics"])]
        src = src or [m for m in ms if m.get("authors_source") == "альбом"] \
            or [m for m in ms if m.get("authors_source") == "эфир"]
        pool = src or [m for m in ms if m["music"] or m["lyrics"]]
        best = Counter((tuple(m["music"]), tuple(m["lyrics"])) for m in pool).most_common(1)
        music, lyrics = (list(best[0][0][0]), list(best[0][0][1])) if best else ([], [])
        titles = Counter(m["title"] for m in ms if m["title"])
        lines = Counter(m["first_line"] for m in ms if m["first_line"])
        perf = sorted(({"date": m["date"], "event": m["event"], "role": m["role"], "with": m["with"],
                        "source": m["source"], "url": m["url"], "recording": m.get("recording"),
                        **({"track": m["track"], "duration": m["duration"]} if m.get("track") else {}),
                        **({"remark": m["remark"]} if m.get("remark") else {})}
                       for m in ms), key=lambda x: (x["date"] or "", (x["recording"] or {}).get("url", "")))
        songs.append({
            "title": titles.most_common(1)[0][0] if titles else "",
            "first_line": lines.most_common(1)[0][0] if lines else "",
            "music": music, "lyrics": lyrics,
            "authors_source": ("эфир" if src[0]["authors_source"] == "эфир" else "источник") if src else ("модель" if pool else "не установлены"),
            "note": next((m["note"] for m in ms if m.get("note")), ""),
            "performances": perf,
            "sang": sum(p["role"] == "пел" for p in perf),
            "accompanied": sum(p["role"] == "аккомпанировал" for p in perf),
            "recorded": sum(bool(p["recording"]) for p in perf),
        })
    songs.sort(key=lambda s: (norm(" ".join(s["lyrics"] or s["music"]) or "яяя"), norm(s["title"])))
    OUT.write_text(json.dumps(songs, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"песен: {len(songs)}, исполнений: {sum(len(s['performances']) for s in songs)}, "
          f"из них с записью: {sum(s['recorded'] for s in songs)}; "
          f"авторы из источника: {sum(s['authors_source'] == 'источник' for s in songs)}, "
          f"от модели: {sum(s['authors_source'] == 'модель' for s in songs)}, "
          f"не установлены: {sum(s['authors_source'] == 'не установлены' for s in songs)} -> {OUT}")


if __name__ == "__main__":
    main()
