"""Раздел «Говорят о нём»: воспоминания и свидетельства других людей об А.Н. Костромине.

Собирается из уже скачанных источников (ничего не загружает), каждая запись — дословная цитата
с автором, датой и ссылкой. Новый источник = новая функция в SOURCES.

    .venv/bin/python pipeline/build_about.py
Результат: data/about.jsonl
"""

import json
import re
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = DATA / "about.jsonl"
CAP_FORUM = "https://www.ksp-msk.ru/forum/viewtopic.php"
NAME = re.compile(r"Костромин|Александр\w* Николаевич|\bСаш[аеиу]\b")


def forum_date(raw: str | None) -> str | None:
    """«Четверг 08 Октябрь 2026 …» (ЦАП) или «09 фев 2018 02:21» (КСП «Поиск») -> «2026-10-08»."""
    months = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
    m = re.search(r"(\d{1,2})\s+([А-Яа-я]+)\s+(\d{4})", raw or "")
    if not m or m.group(2).lower()[:3] not in months:
        return None
    return f"{m.group(3)}-{months.index(m.group(2).lower()[:3]) + 1:02d}-{int(m.group(1)):02d}"


# Сообщения, где он упомянут мимоходом (не свидетельство о нём): post_id -> причина
NOT_ABOUT_HIM = {
    4515: "две слова, дальше — о другом",
    4569: "спор о звуке на конкурсе, не о нём",
    4573: "спор о звуке на конкурсе, не о нём",
    4739: "шутка мимоходом",
    4774: "не смогли прийти на концерт",
    4799: "расписание мини-концертов",
    4773: "упомянут мимоходом",
    4912: "о другом мастере",
}


def sentences_with(text: str, pattern, max_words: int = 120) -> str:
    """Длинный текст — только предложения с упоминанием (и соседние для связности)."""
    if len(text.split()) <= max_words:
        return text
    sents = re.split(r"(?<=[.!?…])\s+", text)
    keep = sorted({j for i, s in enumerate(sents) if pattern.search(s) for j in (i - 1, i, i + 1)
                   if 0 <= j < len(sents)})
    out, prev = [], None
    for j in keep:
        if prev is not None and j != prev + 1:
            out.append("[…]")
        out.append(sents[j])
        prev = j
    return " ".join(out)


def paragraph_with(text: str, pattern=NAME) -> list[str]:
    """Абзацы (по пустым строкам или переводам строк), где он упоминается."""
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n", text) if p.strip()]
    return [p for p in paras if pattern.search(p)]


# ---------- источники ----------

def cap_memorial_thread():
    """Ветка памяти на форуме ЦАП (t=7021), октябрь 2026: воспоминания, без организационных объявлений."""
    path = DATA / "memorial_thread_7021.json"
    if not path.exists():
        return
    for p in json.loads(path.read_text(encoding="utf-8")):
        text = p["own"].strip()
        if len(text.split()) < 25 or re.search(r"регламент|Отпевание, похороны|Сбор в 10:45", text):
            continue
        if p["author"] == "brusnika":  # длинный пост — пересказ новостей и сбор средств; берём начало
            continue
        yield {
            "id": f"cap-forum-{p['post_id']}",
            "author": p["author"],
            "date": forum_date(p["date"]),
            "where": "форум ЦАП, ветка «В мире АП и культуры невосполнимая потеря»",
            "url": f"{CAP_FORUM}?p={p['post_id']}#p{p['post_id']}",
            "kind": "воспоминание",
            "text": text,
        }


def vita_levinson_2016():
    """Вита Левинсон со сцены «Гипериона», 02.06.2016 (расшифровка)."""
    # новая расшифровка, если готова; иначе прежняя (цитата — первые 2,5 минуты записи, их модель слышала)
    path = next((p for p in (DATA / "video" / "transcripts" / "wNktT0VRm8s.md",
                             DATA / "video" / "transcripts_v1" / "wNktT0VRm8s.md") if p.exists()), None)
    if not path:
        return
    lines = path.read_text(encoding="utf-8").splitlines()
    first = next(l for l in lines if l.startswith("[00:00:00] ЛЕВИНСОН:"))
    speech = first.split(":", 3)[-1].strip()
    i = speech.find("Поэтому прошу простить бабушку")
    excerpt = speech[i:] if i >= 0 else speech
    excerpt += "\n\n— Соответственно, внучек… *(подсказывает Костромин)*\n\n— Соответственно, внучек Саша."
    yield {
        "id": "vita-levinson-2016-06-02",
        "author": "Вита Левинсон",
        "date": "2016-06-02",
        "where": "концерт в книжном клубе «Гиперион», Москва (автоматическая расшифровка видео)",
        "url": "https://www.youtube.com/watch?v=wNktT0VRm8s&t=0s",
        "kind": "со сцены",
        "text": excerpt,
    }


def ktirf_lj_2003():
    """Запись в ЖЖ ktirf (2003) — как Костромин рассказал историю «Синей лодки» на конкурсе 1998 г."""
    path = DATA / "about_cache" / "ktirf_3043.html"
    if not path.exists():
        return
    text = BeautifulSoup(path.read_text(encoding="utf-8"), "lxml").get_text("\n")
    a, b = text.find("Осенью все того же 1998"), text.find("Ну да неважно.")
    if a < 0 or b < 0:
        return
    body = re.sub(r"\s*\n\s*", " ", text[a:b + len("Ну да неважно.")]).strip()
    yield {
        "id": "ktirf-lj-2003-11-25",
        "author": "ktirf (ЖЖ)",
        "date": "2003-11-25",
        "where": "запись «Синяя лодка» в ЖЖ — о конкурсе «Первый снег» на физфаке МГУ, 1998",
        "url": "https://ktirf.livejournal.com/3043.html",
        "kind": "свидетельство",
        "text": body,
    }


def tiunov_interviews():
    """Интервью Владимира Тиунова (КСП «Поиск», Саров) — фрагменты о Костромине вместе с вопросом журналиста."""
    path = DATA / "poisk_pages.jsonl"
    if not path.exists():
        return
    months = {"января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6, "июля": 7,
              "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12}
    for line in path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if "/letters/47" not in r["url"]:
            continue
        paras = [p.strip() for p in re.split(r"\n\s*\n|\n", r["text"]) if p.strip()]
        pub = re.search(r"([А-ЯЁ][а-яё]+ [А-ЯЁ][а-яё]+)\. Опубликовано в газете [«\"]([^»\"]+)[»\"],?\s*(?:номер от )?"
                        r"(\d{1,2}) ([а-я]+) (\d{4})", r["text"])
        date = f"{pub.group(5)}-{months.get(pub.group(4), 0):02d}-{int(pub.group(3)):02d}" if pub else None
        keep = set()
        for i, p in enumerate(paras):
            if "Костромин" in p:
                keep.add(i)
                if i > 0 and paras[i - 1].startswith(("–", "-")) and paras[i - 1].rstrip().endswith("?"):
                    keep.add(i - 1)  # вопрос журналиста, на который он отвечает
                if i + 1 < len(paras) and not paras[i + 1].rstrip().endswith("?"):
                    keep.add(i + 1)  # продолжение ответа
        if keep:
            where = (f"интервью газете «{pub.group(2)}», интервьюер {pub.group(1)}" if pub
                     else "интервью, сайт КСП «Поиск» (Саров)")
            yield {
                "id": "tiunov-" + r["url"].rsplit("/", 1)[-1][:3],
                "author": "Владимир Тиунов",
                "date": date,
                "where": where,
                "url": r["url"],
                "kind": "интервью",
                "text": "\n\n".join(paras[i] for i in sorted(keep)),
            }


def poisk_forum():
    """Форум КСП «Поиск» (сохранился в веб-архиве) — что участники «Зимородка» писали о нём."""
    path = DATA / "poisk_forum_mentions.json"
    if not path.exists():
        return
    for p in json.loads(path.read_text(encoding="utf-8"))["about"]:
        if p["author"] == "Usharik" or p["post_id"] in NOT_ABOUT_HIM:
            continue
        pattern = re.compile(r"Костромин|Александр\w* Николаевич")
        paras = [sentences_with(x, pattern) for x in paragraph_with(p["own"] or p["text"], pattern)]
        if not paras:
            continue
        yield {
            "id": f"poisk-forum-{p['post_id']}",
            "author": p["author"],
            "date": forum_date(p["date"]),
            "where": f"форум КСП «Поиск» (веб-архив), тема «{p['topic']}»",
            "url": f"https://web.archive.org/web/2020/https://www.ksppoisk.ru/phpbb3/viewtopic.php?p={p['post_id']}",
            "kind": "отзыв",
            "text": "\n\n".join(paras),
        }


def gorodnitsky_brigantine():
    """Стихотворение А. Городницкого «Бригантина» с посвящением Костромину (2023), прислано в ответ
    на его статью. Стихи под авторским правом — только посвящение, первые строки и ссылка."""
    path = DATA / "forum_labeled.jsonl"
    if not path.exists():
        return
    post = next((json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()
                 if l.startswith('{"post_id": 45911,')), None)
    if not post or "Александру Костромину" not in post["full"]:
        return
    lines = [l.strip() for l in post["full"].splitlines()]
    intro = lines[0]
    i = lines.index("Александру Костромину")
    first = [l for l in lines[i + 1:] if l][:2]
    yield {
        "id": "gorodnitsky-brigantina-2023-10-01",
        "author": "Александр Городницкий",
        "date": "2023-10-01",
        "where": "стихотворение «Бригантина» с посвящением Александру Костромину; опубликовано им на форуме ЦАП 02.10.2023",
        "url": post["url"],
        "kind": "посвящение",
        "text": (f"*Александр Николаевич на форуме:* «{intro}»\n\n"
                 f"«БРИГАНТИНА»\n*Александру Костромину*\n\n" + "\n".join(first) + "\n[…]\n\n"
                 "*Стихотворение приведено не полностью (авторское право); целиком — в сообщении на форуме по ссылке.*"),
    }


def kravchinsky_2026():
    """Максим Кравчинский, историк жанра: заметка 06.10.2026. Сбор средств с реквизитами карты не берём."""
    path = DATA / "about_cache" / "kravchinsky_toronto.html"
    if not path.exists():
        return
    text = BeautifulSoup(path.read_text(encoding="utf-8"), "lxml").get_text(" ")
    text = re.sub(r"\s+([,.])", r"\1", re.sub(r"\s+", " ", text))
    a, b = text.find("На следующий день после его выступления в Торонто"), text.find("Желающие поддержать его семью")
    c, d = text.find("Последний приют Александр Николаевич"), text.find("Смотрите запись его последнего")
    if min(a, b, c, d) < 0:
        return
    yield {
        "id": "kravchinsky-2026-10-06",
        "author": "Максим Кравчинский",
        "date": "2026-10-06",
        "where": "заметка «Александр Городницкий в Торонто» на сайте автора",
        "url": "https://www.kravchinsky.com/news/aleksandr-gorodniczkij-v-toronto/",
        "kind": "воспоминание",
        "text": f"{text[a:b].strip()}\n[…]\n{text[c:d].strip()}",
    }


SOURCES = [cap_memorial_thread, kravchinsky_2026, vita_levinson_2016, ktirf_lj_2003, tiunov_interviews, poisk_forum,
           gorodnitsky_brigantine]


def main():
    rows = [row for source in SOURCES for row in source()]
    rows.sort(key=lambda r: (r["date"] or "9999", r["id"]))
    OUT.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    for r in rows:
        print(f"  {r['date'] or '—':10} {r['author'][:20]:20} {len(r['text'].split()):4} слов  {r['where'][:60]}")
    print(f"готово: {len(rows)} -> {OUT}")


if __name__ == "__main__":
    main()
