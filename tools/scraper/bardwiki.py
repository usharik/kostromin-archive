"""Статья о Костромине на Бард-Вики: скачивает все сохранённые версии с вики-разметкой.

    .venv/bin/python scraper/bardwiki.py
Результат: data/bardwiki/revisions.jsonl — по строке на версию (номер, дата, пояснение, текст).
Только чтение через открытый API вики; ничего на вики не записывает.
"""

import json
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "bardwiki" / "revisions.jsonl"
API = "https://bard-wiki.net/api.php"
TITLE = "Костромин, Александр Николаевич"


def fetch() -> list[dict]:
    rows, cont = [], {}
    while True:
        query = {"action": "query", "prop": "revisions", "titles": TITLE, "rvlimit": "50", "rvslots": "main",
                 "rvprop": "ids|timestamp|user|comment|size|content", "format": "json", "formatversion": "2", **cont}
        req = urllib.request.Request(f"{API}?{urllib.parse.urlencode(query)}", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = json.load(r)
        for rev in data["query"]["pages"][0]["revisions"]:
            rows.append({"revid": rev["revid"], "date": rev["timestamp"], "user": rev["user"],
                         "comment": rev["comment"], "size": rev["size"], "text": rev["slots"]["main"]["content"]})
        cont = data.get("continue")
        if not cont:
            return sorted(rows, key=lambda r: r["revid"])


if __name__ == "__main__":
    rows = fetch()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    print(f"версий: {len(rows)} -> {OUT}")
