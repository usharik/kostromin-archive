"""Распознаёт PDF-сканы без текстового слоя через agy (Gemini читает PDF) и обновляет site_texts.jsonl.

    .venv/bin/python scraper/ocr_pdfs.py
"""

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = ROOT / "data" / "files"
TEXTS = ROOT / "data" / "site_texts.jsonl"
MODEL = "gemini-3.8-flash-high"

PROMPT = """Прочитай файл {file} инструментом чтения файлов (read_file). Никаких команд терминала не запускай.
Это скан учебного материала гитарной школы А.Н. Костромина. Перепиши весь текст дословно, сохраняя
структуру (заголовки, абзацы, списки). Аккорды и схемы аккомпанемента передавай как есть строками текста,
ноты и рисунки помечай [ноты]/[рисунок: что изображено]. Выведи только текст документа."""


def main():
    rows = [json.loads(l) for l in TEXTS.read_text(encoding="utf-8").splitlines()]
    for row in rows:
        if row.get("source") != "site_file" or not row["file"].lower().endswith(".pdf") or row["text"].strip():
            continue
        res = subprocess.run(["agy", "--sandbox", "--model", MODEL, "--print-timeout", "600s",
                              "--output-format", "json", "-p", PROMPT.format(file=row["file"])],
                             cwd=FILES, capture_output=True, text=True)
        try:
            row["text"] = json.loads(res.stdout).get("response", "").strip()
            row["ocr"] = MODEL
        except json.JSONDecodeError:
            pass
        print(f"  {row['file']}: {len(row['text'])} знаков", flush=True)
    TEXTS.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


if __name__ == "__main__":
    main()
