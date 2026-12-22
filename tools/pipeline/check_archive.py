"""Механическая проверка опубликованного архива (kostromin-archive) на целостность и соответствие источникам.

    .venv/bin/python pipeline/check_archive.py [КАТАЛОГ_АРХИВА]

Проверяет каждый файл:
  - YAML-шапка парсится, есть обязательные поля, id уникальны, тип известен;
  - texts/index.jsonl и llms.txt ссылаются ровно на существующие файлы;
  - нет битой кодировки (mojibake), пустых тел, обрывов UTF-8;
  - форум: каждое сообщение архива совпадает с текстом на сохранённой странице форума (data/cache)
    и принадлежит Александру Костромину; число сообщений сходится с исходными данными;
  - сайт: текст материала совпадает с исходным (data/site_texts.jsonl);
  - расшифровки: таймкоды по порядку, ссылка на YouTube совпадает с id в имени файла;
  - «о нём»: цитата дословно найдена в источнике.
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
ARCHIVE = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else Path.home() / "dev" / "kostromin-archive"
sys.path.insert(0, str(ROOT / "scraper"))
import forum as forum_scraper  # noqa: E402

sys.path.insert(0, str(ROOT / "pipeline"))
from export import redact  # noqa: E402
from site_authorship import clean_trash, proofread  # noqa: E402  — в архиве личные данные замаскированы, сравниваем с тем же

REQUIRED = {"форум": ["id", "title", "date", "url", "posts"], "статья": ["id", "title", "url"],
            "методика": ["id", "title", "url"], "расшифровка": ["id", "title", "url"],
            "интервью": ["id", "title", "url", "date"], "о нём": ["id", "title", "author", "url"]}
MOJIBAKE = re.compile(r"(?:[РС][\u0402-\u040F\u0452-\u045F\u2018-\u203A\u00A0-\u00BF]){3,}|[ÐÑ][\u0080-\u00BF]|\ufffd")
errors, warnings = [], []


def err(msg):
    errors.append(msg)


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[*_>`#\\]", "", s)).strip()


def read_doc(path: Path):
    raw = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n\n?(.*)$", raw, re.S)
    if not m:
        err(f"{path.name}: нет YAML-шапки")
        return None, raw
    try:
        return yaml.safe_load(m.group(1)), m.group(2)
    except yaml.YAMLError as e:
        err(f"{path.name}: YAML не парсится — {str(e)[:80]}")
        return None, m.group(2)


def main():
    files = sorted((ARCHIVE / "texts").rglob("*.md"))
    docs, ids = {}, Counter()
    for f in files:
        if f.name == "repertoire.md":
            continue
        meta, body = read_doc(f)
        rel = f.relative_to(ARCHIVE).as_posix()
        if meta is None:
            continue
        docs[rel] = (meta, body)
        ids[meta.get("id")] += 1
        t = meta.get("type")
        if t not in REQUIRED:
            err(f"{rel}: неизвестный type={t!r}")
            continue
        for k in REQUIRED[t]:
            if meta.get(k) in (None, ""):
                err(f"{rel}: нет поля {k}")
        if len(body.split()) < 3:
            err(f"{rel}: пустой текст")
        elif len(body.split()) < 8:
            warnings.append(f"{rel}: очень короткий текст ({len(body.split())} слов)")
        if MOJIBAKE.search(body) or MOJIBAKE.search(str(meta.get("title", ""))):
            err(f"{rel}: похоже на битую кодировку — {MOJIBAKE.search(body + str(meta.get('title'))).group(0)!r}")
        if meta.get("date") and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(meta["date"])):
            err(f"{rel}: дата не в формате ГГГГ-ММ-ДД: {meta['date']}")
    for i, n in ids.items():
        if n > 1:
            err(f"id {i} встречается {n} раз")
    print(f"файлов: {len(files)}, с шапкой: {len(docs)}, типы: {dict(Counter(m['type'] for m, _ in docs.values()))}")

    # index.jsonl и llms.txt
    index = [json.loads(l) for l in (ARCHIVE / "texts" / "index.jsonl").read_text(encoding="utf-8").splitlines()]
    idx_paths = {i["path"] for i in index}
    for p in set(docs) - idx_paths:
        err(f"{p}: нет в index.jsonl")
    for p in idx_paths - set(docs):
        err(f"index.jsonl ссылается на несуществующий {p}")
    llms = (ARCHIVE / "llms.txt").read_text(encoding="utf-8")
    links = set(re.findall(r"\]\(([^)]+)\)", llms))
    for p in links:
        if not (ARCHIVE / p).exists():
            err(f"llms.txt: битая ссылка {p}")
    for p in docs:
        if p not in links:
            err(f"llms.txt: нет ссылки на {p}")

    # форум: сверка каждого сообщения с сохранённой страницей
    src_posts = {json.loads(l)["post_id"]: json.loads(l)
                 for l in (DATA / "forum_labeled.jsonl").read_text(encoding="utf-8").splitlines()}
    archive_posts, mismatches, foreign = {}, [], []
    # Оригиналы всех сообщений — из сохранённых страниц форума (без обращения к сайту)
    originals = {}
    for page in (DATA / "cache").glob("*.html"):
        html = page.read_text(encoding="utf-8")
        if 'name="p' not in html:
            continue
        for p in forum_scraper.parse_topic_page(html)[1]:
            originals.setdefault(p["post_id"], p)
    for rel, (meta, body) in docs.items():
        if meta["type"] != "форум":
            continue
        parts = re.split(r"^## \d{4}-\d{2}-\d{2} · сообщение (\d+)\n", body, flags=re.M)
        found = [int(x) for x in parts[1::2]]
        if len(found) != meta.get("posts"):
            err(f"{rel}: в шапке posts={meta.get('posts')}, а сообщений в тексте {len(found)}")
        for pid, chunk in zip(found, parts[2::2]):
            archive_posts[pid] = rel
            orig = originals.get(pid)
            if not orig:
                err(f"{rel}: сообщения {pid} нет на сохранённых страницах форума")
                continue
            if orig["author"] != forum_scraper.AUTHOR_NAME:
                foreign.append(f"{rel}: сообщение {pid} написал {orig['author']}")
            own = norm(redact(orig["own"]))
            # в архиве чужие цитаты стоят внутри его текста — для сверки их убираем
            his = "\n".join(l for l in chunk.splitlines()
                             if not l.startswith(">") and not re.fullmatch(r"\*[^*]+:\*( \(цитата без текста\))?", l.strip())
                             and not l.startswith("*Предыдущее сообщение в теме"))
            his = re.sub(r"^.*?<https?://[^>]+>\n", "", his, count=1, flags=re.S)  # заголовок и ссылка
            if own and own.replace(" ", "")[:200] not in norm(his).replace(" ", ""):
                mismatches.append(f"{rel}: текст сообщения {pid} расходится с оригиналом")
    expected = {pid for pid, p in src_posts.items() if p["kind"] != "repost" and p["text"].strip()}
    for pid in expected - set(archive_posts):
        err(f"форум: сообщение {pid} есть в исходных данных, но нет в архиве")
    for pid in set(archive_posts) - set(src_posts):
        err(f"форум: сообщение {pid} в архиве, но не из выгрузки его сообщений")
    for m in foreign:
        err(m)
    for m in mismatches:
        err(m)
    print(f"форум: в архиве {len(archive_posts)} сообщений, ожидалось {len(expected)}; "
          f"сверено с оригиналами: {sum(1 for p in archive_posts if p in originals)}")

    # сайт: текст совпадает с исходным
    site_src = [json.loads(l) for l in (DATA / "site_texts.jsonl").read_text(encoding="utf-8").splitlines()]
    by_url = {r["url"]: r for r in site_src}
    for rel, (meta, body) in docs.items():
        if meta["type"] not in ("статья", "методика"):
            continue
        src = by_url.get(meta["url"])
        if not src:
            err(f"{rel}: нет исходного материала с url {meta['url']}")
        elif norm(redact(clean_trash((proofread(src.get("file") or "") or src)["text"] if src.get("ocr") else src["text"])))[:300] not in norm(body):
            err(f"{rel}: текст не совпадает с исходным материалом сайта")

    # расшифровки
    for rel, (meta, body) in docs.items():
        if meta["type"] != "расшифровка":
            continue
        vid = rel.split("_")[1] if rel.count("_") >= 2 else ""
        if "youtube.com" in (meta.get("url") or "") and vid not in meta["url"]:
            err(f"{rel}: ссылка {meta['url']} не соответствует id {vid}")
        secs = [int(h) * 3600 + int(m) * 60 + int(s) for h, m, s in re.findall(r"^\[(\d\d):(\d\d):(\d\d)\]", body, re.M)]
        back = sum(1 for a, b in zip(secs, secs[1:]) if b + 60 < a)
        if back:
            warnings.append(f"{rel}: таймкоды идут назад {back} раз")
        if not meta.get("complete", True):
            warnings.append(f"{rel}: расшифровка не закончена")

    # «о нём»: цитата дословно из источника
    about_src = {json.loads(l)["id"]: json.loads(l) for l in (DATA / "about.jsonl").read_text(encoding="utf-8").splitlines()}
    for rel, (meta, body) in docs.items():
        if meta["type"] != "о нём":
            continue
        src = about_src.get(meta["id"].removeprefix("about-"))
        if not src:
            err(f"{rel}: нет исходной записи")
        elif norm(redact(src["text"]))[:150] not in norm(body):
            err(f"{rel}: цитата не совпадает с исходной записью")

    print(f"\nОшибок: {len(errors)}. Предупреждений: {len(warnings)}.")
    for e in errors[:60]:
        print("  ОШИБКА:", e)
    for w in warnings[:30]:
        print("  предупр.:", w)


if __name__ == "__main__":
    main()
