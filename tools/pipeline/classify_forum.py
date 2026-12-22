"""Разметка сообщений форума: тип (его голос / объявление / чужой текст), темы, «яркость голоса».

Размечает Gemini через agy пачками по BATCH сообщений; результаты кэшируются по пачкам,
скрипт можно прерывать и перезапускать.

    .venv/bin/python pipeline/classify_forum.py
Результат: data/forum_labeled.jsonl (исходные поля + kind, topics, voice, note)
"""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
POSTS = DATA / "forum_posts.jsonl"
OUT = DATA / "forum_labeled.jsonl"
CACHE = DATA / "classify_cache"
MODEL = "gemini-3.8-flash-medium"
BATCH = 30
WORKERS = 3
SNIPPET = 700

KINDS = {
    "voice": "его собственные мысли, мнения, объяснения, рассказы, споры, шутки — пишет от себя",
    "announce": "анонс, отчёт о событии, организационная информация (даже если написано им самим)",
    "repost": "пересланный или скопированный чужой текст (пресс-релиз, новость, чужое письмо)",
    "short": "короткая служебная реплика без содержания («спасибо», «см. ссылку», «поздравляю!»)",
}
TOPICS = [
    "гитара_и_техника", "аккомпанемент_и_аранжировка", "теория_музыки", "пение_и_голос",
    "суть_авторской_песни", "история_КСП", "барды_и_их_песни", "авторство_и_варианты_песен",
    "конкурсы_и_жюри", "споём_вместе", "гитарная_школа_и_ученики", "работа_ЦАП",
    "фестивали_и_слёты", "память_и_некрологи", "поэзия_и_стихи", "общество_и_политика",
    "юмор", "личное_и_воспоминания", "сайт_и_форум",
]

PROMPT = """Ты размечаешь сообщения Александра Николаевича Костромина (1951–2026) — гитариста,
преподавателя гитарной школы и художественного руководителя Московского центра авторской песни (ЦАП)
— с форума ksp-msk.ru. Разметка нужна для мемориального архива его текстов.

Для каждого сообщения определи:
- kind — одно из:
{kinds}
- topics — 1–3 темы из списка: {topics}
- voice — 0..3, насколько ярко в тексте видна его личность (манера, юмор, взгляды, способ объяснять):
  0 — нет (служебное/чужое), 1 — немного, 2 — заметно, 3 — очень ярко, хороший образец его стиля.
- note — до 12 слов: о чём сообщение по сути.

Ничего не запускай и не ищи — только прочитай текст ниже и ответь JSON-объектом {{"labels": [...]}}, где в массиве объекты
{{"id": <post_id>, "kind": ..., "topics": [...], "voice": ..., "note": ...}} в том же порядке.

Сообщения:
{posts}"""

SCHEMA = {"type": "object", "required": ["labels"], "properties": {"labels": {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "id": {"type": "integer"},
            "kind": {"type": "string", "enum": list(KINDS)},
            "topics": {"type": "array", "items": {"type": "string", "enum": TOPICS}},
            "voice": {"type": "integer", "minimum": 0, "maximum": 3},
            "note": {"type": "string"},
        },
        "required": ["id", "kind", "topics", "voice", "note"],
    },
}}}


def render(post: dict) -> str:
    text = post["text"]
    if len(text) > SNIPPET:
        text = text[:SNIPPET] + f"… [ещё {len(post['text']) - SNIPPET} знаков]"
    lines = [f"### id={post['post_id']} | раздел: {post['forum']} | тема: {post['topic']}"]
    if post.get("reply_to"):
        lines.append(f"(отвечает {post['reply_to']['author']}: «{post['reply_to']['text'][:200]}»)")
    if post.get("quotes"):
        lines.append(f"(цитирует: «{post['quotes'][0][:150]}»)")
    lines.append(text or "[пусто]")
    return "\n".join(lines)


def parse_response(stdout: str):
    data = json.loads(stdout)
    resp = data.get("response", "") if isinstance(data, dict) else data
    if isinstance(resp, str):
        resp = resp.strip()
        if resp.startswith("```"):
            resp = resp.split("\n", 1)[1].rsplit("```", 1)[0]
        resp = json.loads(resp)
    return resp["labels"] if isinstance(resp, dict) else resp


def classify_batch(n: int, batch: list[dict]) -> list[dict]:
    cache = CACHE / f"batch_{n:04d}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    prompt = PROMPT.format(
        kinds="\n".join(f"    {k} — {v}" for k, v in KINDS.items()),
        topics=", ".join(TOPICS),
        posts="\n\n".join(render(p) for p in batch),
    )
    for attempt in range(3):
        res = subprocess.run(["agy", "--sandbox", "--model", MODEL, "--print-timeout", "600s",
                              "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
                              "-p", prompt], cwd=CACHE, capture_output=True, text=True)
        try:
            labels = parse_response(res.stdout)
            got = {l["id"] for l in labels}
            if got >= {p["post_id"] for p in batch}:
                cache.write_text(json.dumps(labels, ensure_ascii=False), encoding="utf-8")
                return labels
            print(f"  пачка {n}: не хватает {len({p['post_id'] for p in batch} - got)} ответов", file=sys.stderr)
        except Exception as e:
            print(f"  пачка {n}, попытка {attempt + 1}: {e}; {res.stderr[-200:]}", file=sys.stderr)
    return []


def main():
    CACHE.mkdir(parents=True, exist_ok=True)
    posts = [json.loads(l) for l in POSTS.read_text(encoding="utf-8").splitlines()]
    batches = [posts[i:i + BATCH] for i in range(0, len(posts), BATCH)]
    labels = {}
    with ThreadPoolExecutor(WORKERS) as pool:
        for n, result in enumerate(pool.map(classify_batch, range(len(batches)), batches), 1):
            for l in result:
                labels[l["id"]] = l
            print(f"  {n}/{len(batches)} пачек, размечено {len(labels)}", flush=True)
    # Ручная перепроверка «пересланных» сообщений (data/repost_review.json): his -> voice, mixed -> mixed
    review = {}
    if (DATA / "repost_review.json").exists():
        review = {r["post_id"]: r for r in json.loads((DATA / "repost_review.json").read_text(encoding="utf-8"))}
    with OUT.open("w", encoding="utf-8") as f:
        for p in posts:
            l = labels.get(p["post_id"], {})
            p.update(kind=l.get("kind"), topics=l.get("topics", []), voice=l.get("voice"), note=l.get("note"))
            r = review.get(p["post_id"])
            if r and l.get("kind") == "repost" and r["verdict"] in ("his", "mixed"):
                p["kind"] = "voice" if r["verdict"] == "his" else "mixed"
                p["note"] = r["note"]
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    print(f"готово: {len(labels)}/{len(posts)} -> {OUT}")


if __name__ == "__main__":
    main()
