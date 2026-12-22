"""Отобранные тексты и учебные материалы А.Н. Костромина с сайта ksp-msk.ru.

Берёт страницы из списка SELECTED (его статьи, доклады, выступления, учебные страницы),
скачивает приложенные к учебным страницам файлы (pdf, doc, аудио) и извлекает из них текст.
Страницы читаются из кэша site_pages.py (сначала нужен `site_pages.py crawl`).

    .venv/bin/python scraper/site_materials.py
Результат: data/site_texts.jsonl, файлы — в data/files/
"""

import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urljoin

from site_pages import BASE, DATA, fetch, parse_page

FILES = DATA / "files"
OUT = DATA / "site_texts.jsonl"

# page -> категория. Отобрано вручную по заголовкам и содержанию.
SELECTED = {
    # статьи
    230: "статья", 214: "статья", 468: "статья", 433: "статья", 232: "статья",
    482: "статья", 509: "статья", 1244: "статья",
    # доклады и выступления
    1313: "доклад", 524: "доклад", 1209: "доклад", 1315: "доклад", 1220: "доклад",
    866: "выступление", 221: "выступление", 224: "выступление",
    1320: "выступление",  # вопросы к В. Дашкевичу на Теоретических чтениях
    # гитарная школа: его методика и пособия
    418: "методика", 415: "методика", 416: "методика", 420: "методика", 421: "методика",
    419: "методика", 470: "методика", 1242: "методика", 1176: "методика", 1177: "методика",
    1165: "методика", 671: "методика", 748: "методика",
    # гитарная школа: устройство и репертуар
    15: "школа", 825: "школа", 1174: "школа", 1175: "школа", 405: "школа", 408: "школа",
    414: "репертуар", 417: "репертуар", 430: "репертуар", 870: "репертуар", 876: "репертуар",
    # прочее
    204: "статья", 568: "лекция-аудио", 1200: "доклад",
}
# с каких страниц скачивать приложенные файлы (разборы песен в PDF — отдельно, это аккорды, не тексты)
ATTACH_FROM = {415, 416, 419, 420, 470, 568, 204, 1242, 671}
SKIP_FILES = re.compile(r"sm58", re.I)  # инструкции к микрофонам и т.п.
FILE_RE = re.compile(r"\.(pdf|doc|docx|rtf|txt|mp3|wma|wav)$", re.I)


def extract_text(path: Path) -> str:
    ext = path.suffix.lower()
    try:
        if ext == ".pdf":
            from pypdf import PdfReader
            return "\n".join(p.extract_text() or "" for p in PdfReader(path).pages).strip()
        if ext in (".doc", ".docx", ".rtf"):
            res = subprocess.run(["textutil", "-convert", "txt", "-stdout", str(path)],
                                 capture_output=True, text=True)
            return res.stdout.strip()
        if ext == ".txt":
            return path.read_text(encoding="utf-8", errors="replace").strip()
    except Exception as e:
        print(f"  не прочитан {path.name}: {e}", file=sys.stderr)
    return ""  # аудио расшифровывается отдельно


def main():
    FILES.mkdir(parents=True, exist_ok=True)
    out, seen = [], set()
    # распознанный текст сканов (ocr_pdfs.py) переносим из прошлого запуска, чтобы не распознавать заново
    previous_ocr = {}
    if OUT.exists():
        for line in OUT.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            if r.get("ocr"):
                previous_ocr[r["file"]] = r
    for n, category in SELECTED.items():
        url = f"{BASE}page_{n}.html"
        page = parse_page(fetch(url))
        if not page:
            print(f"  page_{n}: нет содержимого", file=sys.stderr)
            continue
        out.append({"source": "site", "url": url, "page": n, "category": category,
                    "title": page["title"], "text": page["text"]})
        if n not in ATTACH_FROM:
            continue
        for link in page["links"]:
            if not FILE_RE.search(link) or SKIP_FILES.search(link):
                continue
            file_url = urljoin(BASE, link)
            if file_url in seen:
                continue
            seen.add(file_url)
            data = fetch(file_url, binary=True)
            if not data:
                continue
            path = FILES / unquote(file_url.rsplit("/", 1)[-1])
            if path.name in seen:  # тот же файл, на который ссылаются по другому адресу
                continue
            seen.add(path.name)
            path.write_bytes(data)
            text = extract_text(path)
            row = {"source": "site_file", "url": file_url, "page": n, "category": category,
                   "title": f"{page['title']} — {path.name}", "file": path.name, "text": text}
            if not text.strip() and path.name in previous_ocr:
                row.update(text=previous_ocr[path.name]["text"], ocr=previous_ocr[path.name]["ocr"])
            out.append(row)
            print(f"  {path.name}: {len(text)} знаков")
    with OUT.open("w", encoding="utf-8") as f:
        for row in out:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    words = sum(len(r["text"].split()) for r in out)
    print(f"готово: {len(out)} текстов, {words} слов -> {OUT}")


if __name__ == "__main__":
    main()
