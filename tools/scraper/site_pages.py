"""Сбор материалов А.Н. Костромина с основного сайта ksp-msk.ru.

Сайт состоит из страниц page_N.html (кодировка windows-1251), часть материалов — PDF.

    .venv/bin/python scraper/site_pages.py crawl     # скачать все страницы page_1..page_MAX
    .venv/bin/python scraper/site_pages.py extract   # отобрать его материалы -> data/site_pages.jsonl
    .venv/bin/python scraper/site_pages.py pdfs      # скачать и распознать PDF с его страниц
"""

import hashlib
import json
import re
import sys
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE = "https://www.ksp-msk.ru/"
MAX_PAGE = 1400
DELAY = 1.5

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CACHE = DATA / "site_cache"
PAGES_FILE = DATA / "site_pages.jsonl"
PDF_DIR = DATA / "pdf"
PDFS_FILE = DATA / "site_pdfs.jsonl"

NAME_RE = re.compile(r"Костромин")
AUTHOR_RE = re.compile(r"(А\.\s*Н?\.?\s*Костромин|Александр\s+(Николаевич\s+)?Костромин)")

session = requests.Session()
session.headers["User-Agent"] = "Mozilla/5.0 (memorial archive of A.N. Kostromin)"


def fetch(url: str, binary: bool = False):
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / (hashlib.sha1(url.encode()).hexdigest() + (".bin" if binary else ".html"))
    if path.exists():
        return path.read_bytes() if binary else path.read_text(encoding="utf-8")
    for attempt in range(4):
        try:
            resp = session.get(url, timeout=60)
            if resp.status_code == 404:
                path.write_text("", encoding="utf-8")
                return b"" if binary else ""
            resp.raise_for_status()
            break
        except requests.RequestException as e:
            print(f"  ошибка {e}, повтор", file=sys.stderr)
            time.sleep(10 * (attempt + 1))
    else:
        return b"" if binary else ""
    time.sleep(DELAY)
    if binary:
        path.write_bytes(resp.content)
        return resp.content
    resp.encoding = "cp1251"
    path.write_text(resp.text, encoding="utf-8")
    return resp.text


def crawl():
    for n in range(1, MAX_PAGE + 1):
        fetch(f"{BASE}page_{n}.html")
        if n % 50 == 0:
            print(f"  {n}/{MAX_PAGE}", flush=True)


def parse_page(html: str):
    soup = BeautifulSoup(html, "lxml")
    content = soup.find("div", class_="content")
    if not content:
        return None
    header = content.find_previous("div", class_="header")
    links = [a["href"] for a in content.find_all("a", href=True)]
    for br in content.find_all("br"):
        br.replace_with("\n")
    for p in content.find_all(["p", "div", "li", "tr", "h1", "h2", "h3", "h4"]):
        p.insert_after("\n")
    text = re.sub(r"[ \t\xa0]+", " ", content.get_text())
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return {
        "title": header.get_text(" ", strip=True) if header else (soup.title.get_text(strip=True) if soup.title else ""),
        "text": text,
        "links": links,
    }


def extract():
    out = []
    for n in range(1, MAX_PAGE + 1):
        html = fetch(f"{BASE}page_{n}.html")
        page = parse_page(html) if html else None
        if not page or not NAME_RE.search(page["title"] + page["text"]):
            continue
        head = page["title"] + "\n" + page["text"][:400]
        page.update(
            url=f"{BASE}page_{n}.html",
            page=n,
            # его авторство: имя в заголовке или в начале текста; иначе — просто упоминание
            kind="author" if AUTHOR_RE.search(head) else "mention",
            mentions=len(NAME_RE.findall(page["text"])),
        )
        out.append(page)
    with PAGES_FILE.open("w", encoding="utf-8") as f:
        for page in out:
            f.write(json.dumps(page, ensure_ascii=False) + "\n")
    by_kind = {k: sum(p["kind"] == k for p in out) for k in ("author", "mention")}
    print(f"страниц с упоминанием: {len(out)} {by_kind} -> {PAGES_FILE}")


def pdfs():
    from pypdf import PdfReader

    PDF_DIR.mkdir(parents=True, exist_ok=True)
    pages = [json.loads(l) for l in PAGES_FILE.read_text(encoding="utf-8").splitlines()]
    urls = {}
    for page in pages:
        if page["kind"] != "author" and page["page"] != 204:
            continue
        for link in page["links"]:
            if link.lower().endswith(".pdf"):
                urls.setdefault(requests.compat.urljoin(BASE, link), page["url"])
    with PDFS_FILE.open("w", encoding="utf-8") as f:
        for url, source in urls.items():
            data = fetch(url, binary=True)
            if not data:
                continue
            path = PDF_DIR / url.rsplit("/", 1)[-1]
            path.write_bytes(data)
            try:
                text = "\n".join(p.extract_text() or "" for p in PdfReader(path).pages).strip()
            except Exception as e:
                text = ""
                print(f"  не прочитан {path.name}: {e}", file=sys.stderr)
            f.write(json.dumps({"url": url, "source_page": source, "file": path.name, "text": text},
                               ensure_ascii=False) + "\n")
            print(f"  {path.name}: {len(text)} символов")


if __name__ == "__main__":
    {"crawl": crawl, "extract": extract, "pdfs": pdfs}.get(
        sys.argv[1] if len(sys.argv) > 1 else "", lambda: print(__doc__))()
