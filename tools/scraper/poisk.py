"""Материалы о А.Н. Костромине на сайте Саровского КСП «Поиск» (ksppoisk.ru, Joomla):
отчёты о фестивалях «Зимородок» и «Река», аудио- и видеоархив, публикации.

Берёт выдачу встроенного поиска сайта по «Костромин», скачивает каждую страницу (с кэшем)
и сохраняет текст статьи и фрагменты вокруг упоминаний.

    .venv/bin/python scraper/poisk.py
Результат: data/poisk_pages.jsonl
"""

import hashlib
import json
import re
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE = "https://www.ksppoisk.ru"
SEARCH = f"{BASE}/component/search/?searchword=%D0%9A%D0%BE%D1%81%D1%82%D1%80%D0%BE%D0%BC%D0%B8%D0%BD" \
         "&searchphrase=all&limit=0&ordering=oldest"
DELAY = 1.5
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CACHE = DATA / "poisk_cache"
OUT = DATA / "poisk_pages.jsonl"
NAME = re.compile(r"Костромин\w*")

session = requests.Session()
session.headers["User-Agent"] = "Mozilla/5.0 (memorial archive of A.N. Kostromin)"


def fetch(url: str) -> str:
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / (hashlib.sha1(url.encode()).hexdigest() + ".html")
    if path.exists():
        return path.read_text(encoding="utf-8")
    resp = session.get(url, timeout=40)
    resp.raise_for_status()
    resp.encoding = "utf-8"
    path.write_text(resp.text, encoding="utf-8")
    time.sleep(DELAY)
    return resp.text


def article_text(html: str) -> tuple[str, str, list[str]]:
    soup = BeautifulSoup(html, "lxml")
    body = soup.select_one("div[itemprop=articleBody]") or soup.select_one(".item-page") or soup.body
    title_el = soup.select_one(".page-header h2, .page-header h1, h2[itemprop=headline]") or soup.title
    links = [a["href"] for a in body.find_all("a", href=True)]
    for br in body.find_all("br"):
        br.replace_with("\n")
    for el in body.find_all(["p", "div", "li", "tr", "h1", "h2", "h3", "h4"]):
        el.insert_after("\n")
    text = re.sub(r"[ \t\xa0]+", " ", body.get_text())
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return title_el.get_text(" ", strip=True), text, links


def main():
    soup = BeautifulSoup(fetch(SEARCH), "lxml")
    urls = []
    for dt in soup.select(".result-title"):
        a = dt.find("a")
        if a and a["href"] not in urls:
            urls.append(a["href"])
    print(f"страниц в выдаче поиска: {len(urls)}")

    with OUT.open("w", encoding="utf-8") as f:
        for href in urls:
            url = BASE + href if href.startswith("/") else href
            title, text, links = article_text(fetch(url))
            snippets = []
            for m in NAME.finditer(text):
                a = text.rfind("\n", 0, max(0, m.start() - 300)) + 1
                b = text.find("\n", m.end() + 300)
                snippets.append(text[a:b if b > 0 else None].strip())
            f.write(json.dumps({"url": url, "title": title, "text": text, "mentions": len(snippets),
                                "snippets": list(dict.fromkeys(snippets)), "links": links},
                               ensure_ascii=False) + "\n")
            print(f"  {len(snippets):2d} упом. | {title[:70]}")
    print(f"готово -> {OUT}")


if __name__ == "__main__":
    main()
