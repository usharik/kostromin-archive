"""Видео с участием А.Н. Костромина на YouTube.

    .venv/bin/python scraper/youtube.py catalog    # список видео -> data/video/catalog.jsonl
    .venv/bin/python scraper/youtube.py subs       # автосубтитры (ru) -> data/video/subs/

Источники: каналы, где выкладывают записи ЦАПа, и поиск YouTube
(сырые списки собираются в data/video/channels.tsv и search.tsv).
"""

import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VIDEO = ROOT / "data" / "video"
CATALOG = VIDEO / "catalog.jsonl"
SUBS = VIDEO / "subs"
YTDLP = str(ROOT / ".venv" / "bin" / "yt-dlp")

CHANNELS = {
    "UCruw9s3riiYPUsaZP8jdJsg": "Центр Авторской Песни КСП",
    "UC11N1UG5DZ3DSSoHI_2w9Fg": "Boris Felikson",
    "UCRZtLRgyGPTkMR9nSODpgdA": "Twopizza22",
}
SEARCHES = [
    "Александр Костромин", "Костромин ЦАП", "Костромин концерт 2026",
    "Костромин Споём вместе", "Костромин гитарная школа",
]

KOSTROMIN = re.compile(r"Костромин")
SPOEM = re.compile(r"сп[оё][её]м\s+вместе", re.I)
# однофамильцы: Игорь Костромин (Израиль), поп-исполнитель Kostromin
EXCLUDE = re.compile(r"Игорь\s+Костромин|Kostromin|Страна FM", re.I)


def ytdlp(*args) -> list[str]:
    res = subprocess.run([YTDLP, "-q", "--no-warnings", *args], capture_output=True, text=True)
    return [l for l in res.stdout.splitlines() if l.strip()]


def list_sources():
    VIDEO.mkdir(parents=True, exist_ok=True)
    rows = []
    for cid in CHANNELS:
        for tab in ("videos", "streams"):
            rows += [f"{cid}\t{l}" for l in ytdlp("--flat-playlist", "--print", "%(id)s\t%(title)s",
                                                 f"https://www.youtube.com/channel/{cid}/{tab}")]
    (VIDEO / "channels.tsv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    rows = []
    for q in SEARCHES:
        rows += [f"search\t{l}" for l in ytdlp("--flat-playlist", "--print", "%(id)s\t%(title)s\t%(channel)s",
                                              f"ytsearch60:{q}")]
    (VIDEO / "search.tsv").write_text("\n".join(rows) + "\n", encoding="utf-8")


def catalog():
    if not (VIDEO / "channels.tsv").exists():
        list_sources()
    candidates = {}
    for name in ("channels.tsv", "search.tsv"):
        for line in (VIDEO / name).read_text(encoding="utf-8").splitlines():
            parts = line.split("\t")
            if len(parts) < 3:
                continue
            vid, title = parts[1], parts[2]
            if EXCLUDE.search(title) or vid in candidates:
                continue
            if KOSTROMIN.search(title):
                candidates[vid] = "участник"
            elif SPOEM.search(title):
                candidates[vid] = "Споём вместе"
    print(f"кандидатов: {len(candidates)}, загружаю метаданные…")

    done = set()
    if CATALOG.exists():
        done = {json.loads(l)["id"] for l in CATALOG.read_text(encoding="utf-8").splitlines()}
    with CATALOG.open("a", encoding="utf-8") as f:
        for n, (vid, kind) in enumerate(candidates.items(), 1):
            if vid in done:
                continue
            out = ytdlp("--skip-download", "-J", f"https://www.youtube.com/watch?v={vid}")
            if not out:
                print(f"  {vid}: недоступно", file=sys.stderr)
                continue
            info = json.loads(out[0])
            if not info:
                print(f"  {vid}: недоступно", file=sys.stderr)
                continue
            f.write(json.dumps({
                "id": vid,
                "url": f"https://www.youtube.com/watch?v={vid}",
                "kind": kind,
                "title": info.get("title"),
                "channel": info.get("channel"),
                "upload_date": info.get("upload_date"),
                "duration": info.get("duration"),
                "description": info.get("description"),
                "has_auto_ru": "ru" in (info.get("automatic_captions") or {}),
                "has_subs_ru": "ru" in (info.get("subtitles") or {}),
            }, ensure_ascii=False) + "\n")
            f.flush()
            if n % 20 == 0:
                print(f"  {n}/{len(candidates)}", flush=True)
            time.sleep(1)
    print(f"готово -> {CATALOG}")


def json3_to_text(path: Path) -> list[dict]:
    """Автосубтитры YouTube (json3) -> список фраз с таймкодами."""
    data = json.loads(path.read_text(encoding="utf-8"))
    out = []
    for ev in data.get("events", []):
        text = "".join(s.get("utf8", "") for s in ev.get("segs") or []).strip()
        if text:
            out.append({"t": round(ev.get("tStartMs", 0) / 1000), "text": text})
    return out


def subs():
    SUBS.mkdir(parents=True, exist_ok=True)
    videos = [json.loads(l) for l in CATALOG.read_text(encoding="utf-8").splitlines()]
    for n, v in enumerate(videos, 1):
        target = SUBS / f"{v['id']}.json"
        if target.exists() or not (v["has_auto_ru"] or v["has_subs_ru"]):
            continue
        ytdlp("--skip-download", "--write-subs", "--write-auto-subs", "--sub-langs", "ru,ru-orig",
              "--sub-format", "json3", "--sleep-subtitles", "3",
              "-o", str(SUBS / "%(id)s.%(ext)s"), v["url"])
        raw = sorted(SUBS.glob(f"{v['id']}.*.json3"))
        if not raw:
            print(f"  {v['id']}: субтитры не скачались", file=sys.stderr)
            continue
        target.write_text(json.dumps(json3_to_text(raw[0]), ensure_ascii=False), encoding="utf-8")
        for r in raw:
            r.unlink()
        print(f"  {n}/{len(videos)} {v['title'][:70]}", flush=True)
        time.sleep(3)


if __name__ == "__main__":
    {"catalog": catalog, "subs": subs}.get(
        sys.argv[1] if len(sys.argv) > 1 else "", lambda: print(__doc__))()
