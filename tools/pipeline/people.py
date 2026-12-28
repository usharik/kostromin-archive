"""Люди вокруг Костромина: people/people.json -> каталог people/ архива.

У каждой связи есть дословная цитата. Скрипт ищет её в выгруженных текстах, берёт оттуда ссылку,
минуту или номер сообщения и останавливается, если цитаты нет: так ошибка в имени не пройдёт молча.

    .venv/bin/python pipeline/people.py [КАТАЛОГ АРХИВА]   # отдельно от общей выгрузки
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "people" / "people.json"


def squash(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("\u00ad", ""))


def resolve(ref: dict, docs: dict[str, str]) -> dict:
    """Находит документ с цитатой; ключ doc — часть имени файла, варианты через «|»."""
    quote = squash(ref["quote"])
    for path, text in docs.items():
        if not any(k in path for k in ref["doc"].split("|")):
            continue
        at = text.find(quote)
        if at < 0:
            continue
        title = re.search(r'title: "((?:[^"\\]|\\.)*)"', text)
        url = re.search(r'\burl: "([^"]*)"', text)
        found = {"quote": ref["quote"], "path": path, "title": title[1].replace('\\"', '"') if title else path,
                 "url": url[1] if url else ""}
        before = text[:at]
        if path.startswith("texts/forum/"):
            posts = re.findall(r"сообщение (\d+) <", before)
            if posts:
                found["place"] = f"сообщение {posts[-1]}"
                found["url"] = f"https://www.ksp-msk.ru/forum/viewtopic.php?p={posts[-1]}#p{posts[-1]}"
        elif path.startswith("texts/talks/"):
            stamps = re.findall(r"\[(\d\d:\d\d:\d\d)\]", before)
            if stamps:
                found["place"] = f"около {stamps[-1]}"
        return found
    raise SystemExit(f"Цитата не найдена: {ref['doc']} «{ref['quote']}»")


def export_people(out: Path) -> int:
    data = json.loads(SRC.read_text(encoding="utf-8"))
    docs = {str(p.relative_to(out)): squash(p.read_text(encoding="utf-8")) for p in sorted((out / "texts").rglob("*.md"))}
    names = [p["name"] for g in data["groups"] for p in g["people"]]
    if len(names) != len(set(names)):
        raise SystemExit("В people.json повторяются имена")
    rows = []
    lines = ["# Люди вокруг Александра Костромина", "",
             f"Здесь {len(names)} человек, чья связь с Александром Николаевичем видна из источников: друзья, коллеги, "
             "ученики, авторы, которым он аккомпанировал и чьи книги готовил. Это не полный список его знакомых.", "",
             "- **Связь** подтверждена цитатой из архива, ссылка ведёт на документ.",
             "- **Биография** сверена по внешним источникам, если они нашлись. Они указаны у каждого человека.",
             "- **«Даты не установлены»** значит, что надёжного источника нет. У живых людей указан только год рождения.",
             "- **Минута** в расшифровках приблизительная, иногда расходится с записью на полминуты и больше.", "",
             f"Проверено {data['checked']}. Те же данные для программ — в [people.jsonl](people.jsonl). "
             "Если вы заметили ошибку или хотите убрать сведения о себе, создайте issue.", "",
             "## Кого легко перепутать", ""]
    lines += [f"- **{c['title']}.** {c['text']}" for c in data["confusions"]] + [""]
    for g in data["groups"]:
        lines += [f"## {g['group']}", ""]
        for p in g["people"]:
            refs = [resolve(r, docs) for r in p["refs"]]
            lines += [f"### {p['name']}", "", f"*{p['years']}*", "", p["bio"], "", f"**Связь с Костроминым.** {p['link']}", ""]
            if p.get("note"):
                lines += [f"**Внимание.** {p['note']}", ""]
            lines.append("Подтверждения:")
            for r in refs:
                place = f", {r['place']}" if r.get("place") else ""
                lines.append(f"- «{r['quote'].strip(' .,')}» — [{r['title'].replace('[', '(').replace(']', ')')}](../{r['path']}){place}")
            if p.get("sources"):
                links = ", ".join(f"[{s['title']}](<{s['url']}>)" for s in p["sources"])
                lines += ["", f"Внешние источники: {links}"]
            lines.append("")
            rows.append({**p, "group": g["group"], "refs": refs})
    dest = out / "people"
    dest.mkdir(exist_ok=True)
    (dest / "README.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    (dest / "people.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return len(rows)


if __name__ == "__main__":
    target = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else Path.home() / "dev" / "kostromin-archive"
    print(f"людей: {export_people(target)} -> {target / 'people'}")
