"""Сбор сообщений А.Н. Костромина с форума ksp-msk.ru (phpBB3, стиль subsilver2).

Этапы:
  1. index — обходит поиск по автору и собирает список сообщений (id, тема, раздел).
  2. posts — для каждого сообщения открывает страницу темы и сохраняет полный текст,
     цитаты и предыдущее сообщение (контекст, на что он отвечал).

Скачанные страницы кэшируются в data/cache, поэтому скрипт можно прерывать и
перезапускать. Между запросами — пауза, чтобы не нагружать сайт.

    .venv/bin/python scraper/forum.py index
    .venv/bin/python scraper/forum.py posts
"""

import hashlib
import json
import re
import sys
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup, Comment, NavigableString, Tag

BASE = "https://www.ksp-msk.ru/forum/"
AUTHOR_ID = 583
AUTHOR_NAME = "Александр Костромин"
DELAY = 1.5

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CACHE = DATA / "cache"
INDEX_FILE = DATA / "forum_index.jsonl"
POSTS_FILE = DATA / "forum_posts.jsonl"

session = requests.Session()
session.headers["User-Agent"] = "Mozilla/5.0 (memorial archive of A.N. Kostromin)"


def fetch(url: str) -> str:
    """Скачивает страницу с кэшированием на диске."""
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / (hashlib.sha1(url.encode()).hexdigest() + ".html")
    if path.exists():
        return path.read_text(encoding="utf-8")
    for attempt in range(5):
        try:
            resp = session.get(url, timeout=30)
            resp.raise_for_status()
            break
        except requests.RequestException as e:
            print(f"  ошибка {e}, повтор через {10 * (attempt + 1)} с", file=sys.stderr)
            time.sleep(10 * (attempt + 1))
    else:
        raise RuntimeError(f"не удалось скачать {url}")
    resp.encoding = "utf-8"
    path.write_text(resp.text, encoding="utf-8")
    time.sleep(DELAY)
    return resp.text


# ---------- этап 1: список сообщений ----------

def build_index():
    url = f"{BASE}search.php?author_id={AUTHOR_ID}&sr=posts"
    first = BeautifulSoup(fetch(url), "lxml")
    total = int(re.search(r"Результатов поиска: (\d+)", first.get_text()).group(1))
    print(f"сообщений в поиске: {total}")

    seen = {}
    for start in range(0, total, 20):
        page = first if start == 0 else BeautifulSoup(fetch(f"{url}&start={start}"), "lxml")
        for item in parse_search_page(page):
            seen.setdefault(item["post_id"], item)
        print(f"  страница {start // 20 + 1}/{(total + 19) // 20}, собрано {len(seen)}")

    DATA.mkdir(exist_ok=True)
    with INDEX_FILE.open("w", encoding="utf-8") as f:
        for item in sorted(seen.values(), key=lambda x: x["post_id"]):
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
    print(f"записано {len(seen)} -> {INDEX_FILE}")


def parse_search_page(soup: BeautifulSoup):
    """В выдаче поиска перед каждым сообщением есть строка «Форум: … Тема: …»."""
    forum = topic = None
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "viewforum.php" in href:
            forum = a.get_text(strip=True)
        elif "viewtopic.php" in href and "p=" not in href:
            topic = a.get_text(strip=True)
        elif "viewtopic.php" in href and "#p" in href:
            m = re.search(r"t=(\d+).*?p=(\d+)", href)
            if m:
                yield {
                    "post_id": int(m.group(2)),
                    "topic_id": int(m.group(1)),
                    "forum": forum,
                    "topic": topic,
                }


# ---------- этап 2: полные тексты ----------

def node_to_text(node) -> str:
    """HTML сообщения -> текст; цитаты помечаются отдельно."""
    out = []
    for child in node.children:
        if isinstance(child, Comment):
            continue  # служебные пометки phpBB вроде <!-- m -->
        if isinstance(child, NavigableString):
            out.append(str(child))
        elif isinstance(child, Tag):
            cls = child.get("class") or []
            if child.name == "br":
                out.append("\n")
            elif "quotetitle" in cls:
                out.append(f"\n[цитата: {child.get_text(strip=True).rstrip(':')}]\n")
            elif "quotecontent" in cls:
                inner = node_to_text(child).strip()
                out.append("\n".join("> " + line for line in inner.splitlines()) + "\n[/цитата]\n")
            elif child.name == "a" and child.get("href", "").startswith("http"):
                text = child.get_text()
                href = child["href"]
                out.append(text if text == href else f"{text} ({href})")
            elif child.name in ("i", "em") or "italic" in (child.get("style") or ""):
                inner = node_to_text(child)
                # курсив в Markdown не переходит через абзацы — оборачиваем каждую строку отдельно
                out.append("\n".join(f"*{l.strip()}*" if l.strip() else l for l in inner.split("\n")))
            elif child.name == "img":
                alt = child.get("alt", "")
                if alt and not child.get("src", "").startswith("./images/smilies"):
                    out.append(f"[картинка: {alt}]")
                elif alt:
                    out.append(alt)
            else:
                out.append(node_to_text(child))
    return "".join(out)


def clean(text: str) -> str:
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def parse_topic_page(html: str):
    """Возвращает (название темы, [сообщения на странице по порядку])."""
    soup = BeautifulSoup(html, "lxml")
    h2 = soup.find("h2")
    title = h2.get_text(strip=True) if h2 else None
    posts = []
    for anchor in soup.find_all("a", attrs={"name": re.compile(r"^p\d+$")}):
        pid = int(anchor["name"][1:])
        author = anchor.find_next("b", class_="postauthor")
        header = anchor.find_next("td", class_="gensmall")
        date = None
        if header:
            m = re.search(r"Добавлено:\s*(.+)", header.get_text(" ", strip=True))
            date = m.group(1).strip() if m else None
        subject = header.find("a", href=f"#p{pid}") if header else None
        body = anchor.find_next("div", class_="postbody")
        text = clean(node_to_text(body)) if body else ""
        own, quotes = split_quotes(body) if body else ("", [])
        posts.append({
            "post_id": pid,
            "author": author.get_text(strip=True) if author else None,
            "date": date,
            "subject": subject.get_text(strip=True) if subject else None,
            "text": text,
            "own": own,
            "quotes": quotes,
        })
    return title, posts


def split_quotes(body: Tag):
    """Отделяет цитаты чужих слов от его собственного текста (по HTML, с учётом вложенности)."""
    body = BeautifulSoup(str(body), "lxml").find("div", class_="postbody")
    quotes = []
    for qc in body.find_all("div", class_="quotecontent"):
        if not qc.find_parent("div", class_="quotecontent"):
            quotes.append(clean(node_to_text(qc)))
    for q in body.find_all("div", class_=["quotetitle", "quotecontent"]):
        if not q.decomposed:
            q.decompose()
    return clean(node_to_text(body)), quotes


def collect_posts():
    index = {}
    for line in INDEX_FILE.read_text(encoding="utf-8").splitlines():
        item = json.loads(line)
        index[item["post_id"]] = item

    done = {}
    if POSTS_FILE.exists():
        for line in POSTS_FILE.read_text(encoding="utf-8").splitlines():
            done[json.loads(line)["post_id"]] = True

    with POSTS_FILE.open("a", encoding="utf-8") as out:
        for n, (pid, meta) in enumerate(sorted(index.items()), 1):
            if pid in done:
                continue
            url = f"{BASE}viewtopic.php?p={pid}"
            title, page_posts = parse_topic_page(fetch(url))
            # На одной странице темы может быть несколько его сообщений — сохраняем все сразу.
            for i, post in enumerate(page_posts):
                if post["post_id"] not in index or post["post_id"] in done:
                    continue
                prev = next((p for p in reversed(page_posts[:i]) if p["author"] != AUTHOR_NAME), None)
                own, quotes = post["own"], post["quotes"]
                record = {
                    **index[post["post_id"]],
                    "topic": title or index[post["post_id"]]["topic"],
                    "date": post["date"],
                    "subject": post["subject"],
                    "text": own,
                    "quotes": quotes,
                    "full": post["text"],  # полный текст: цитаты на своих местах, с подписями
                    "reply_to": {"author": prev["author"], "text": prev["own"][:2000]} if prev else None,
                    "url": f"{BASE}viewtopic.php?p={post['post_id']}#p{post['post_id']}",
                }
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
                out.flush()
                done[post["post_id"]] = True
            if pid not in done:
                print(f"  сообщение {pid} не найдено на странице", file=sys.stderr)
                done[pid] = True
            print(f"  {len(done)}/{len(index)}  ({n})")
    print(f"готово -> {POSTS_FILE}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "index":
        build_index()
    elif cmd == "posts":
        collect_posts()
    else:
        print(__doc__)
