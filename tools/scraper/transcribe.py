"""Расшифровка видео с разметкой говорящих через agy (Gemini слушает аудио).

Аудио скачивается через yt-dlp и режется на куски по 15 минут; каждый кусок
отдаётся agy только на чтение (без права запускать команды).

    .venv/bin/python scraper/transcribe.py VIDEO_ID [VIDEO_ID ...]
    .venv/bin/python scraper/transcribe.py --assemble  # пересобрать все расшифровки из готовых фрагментов
Результат: data/video/transcripts/VIDEO_ID.md
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VIDEO = ROOT / "data" / "video"
AUDIO = VIDEO / "audio"
OUT = VIDEO / "transcripts"
YTDLP = str(ROOT / ".venv" / "bin" / "yt-dlp")
MODEL = os.environ.get("TRANSCRIBE_MODEL", "gemini-4-hydrogen-high")
# agy read_file отдаёт модели только первые ~3 МБ файла — фрагменты должны быть заметно меньше.
CHUNK = 10 * 60
BITRATE = "32k"          # 10 мин × 32 кбит/с ≈ 2,4 МБ
MAX_CHUNK_BYTES = 2_800_000
CHUNK_DIR = "v2"         # прежние 15-минутные фрагменты (с недослушанными хвостами) лежат уровнем выше

PROMPT = """Прочитай аудиофайл {file} инструментом чтения файлов (read_file) и сделай дословную расшифровку на русском.
Файл уже подготовлен: НЕ запускай никаких команд терминала (ffmpeg, python и т.п.) — они запрещены
и прервут работу. Единственное действие — read_file по {file}, затем ответ текстом.
Это фрагмент {n} из {total} записи «{title}» ({channel}, {date}).
Описание записи: {description}

Главный человек — Александр Николаевич Костромин (гитарист, ведущий, худрук ЦАП; мужской голос, пожилой).
{participants}Правила:
- Каждая реплика — с новой строки в формате: [мм:сс] ГОВОРЯЩИЙ: текст. Время — от начала ЭТОГО файла (00:00–10:00).
- ГОВОРЯЩИЙ: КОСТРОМИН, если уверен, что это он; иначе фамилия участника (заглавными, одинаково во всём
  тексте), если узнаёшь его по голосу или его называют; иначе ДРУГОЙ / ЗАЛ.
- Песни не расшифровывай целиком: одна строка [мм:сс] [ПЕСНЯ: название или первая строка; кто поёт].
- Речь между песнями (рассказы, шутки, объяснения) передавай дословно, ничего не сокращай и не пересказывай.
- Записывай ТОЛЬКО то, что действительно звучит. Если речи нет (музыка, песня, антракт, тишина, шум) —
  одна строка вроде [мм:сс] [МУЗЫКА] или [мм:сс] [ПАУЗА] и дальше по факту. Никогда не досочиняй речь,
  не продолжай мысль за говорящего, не придумывай объявлений, перерывов и концовок.
- Неразборчивое помечай [неразборчиво].
Выведи расшифровку ОДИН раз, только её: без рассуждений, черновиков, проверок, комментариев,
без повторения этой инструкции и без английского текста."""

# Известные участники, если они упомянуты в названии/описании записи, — чтобы не было подписей «ДРУГОЙ»
KNOWN_PARTICIPANTS = {
    "Быстров": "БЫСТРОВА — Наталья Быстрова (Костромина), его жена, женский голос",
    "Кривошеев": "КРИВОШЕЕВ — Максим Кривошеев",
    "Левинсон": "ЛЕВИНСОН — Вита Левинсон, пожилой женский голос",
    "Матюшин": "МАТЮШИН — Дмитрий Матюшин",
    "Евстигнеев": "ЕВСТИГНЕЕВ — Александр Евстигнеев",
    "Городницк": "ГОРОДНИЦКИЙ — Александр Городницкий",
    "Каримов": "КАРИМОВ — Игорь Каримов",
    "Болтянск": "БОЛТЯНСКАЯ — Нателла Болтянская, ведущая, женский голос",
    "Яновск": "ЯНОВСКИЙ — Андрей Яновский",
    "Крылова": "КРЫЛОВА — Галина Крылова, женский голос",
    "Юровск": "ЮРОВСКИЙ — Виктор Юровский",
}


def participants_hint(meta: dict) -> str:
    text = f"{meta.get('title') or ''} {meta.get('description') or ''}"
    found = [v for k, v in KNOWN_PARTICIPANTS.items() if k in text]
    return ("Другие участники записи: " + "; ".join(found) + ".\n") if found else ""


TIME_RE = re.compile(r"^\[(\d{1,2}:\d{2}(?::\d{2})?)\]", flags=re.M)


def to_sec(stamp: str) -> int:
    parts = [int(x) for x in stamp.split(":")]
    return parts[-1] + 60 * parts[-2] + (3600 * parts[-3] if len(parts) == 3 else 0)


def shift_times(text: str, offset: int) -> str:
    """[мм:сс] от начала фрагмента -> [чч:мм:сс] от начала записи.
    Если модель «растянула» время за пределы фрагмента, таймкоды пропорционально сжимаются в него."""
    latest = max((to_sec(m) for m in TIME_RE.findall(text)), default=0)
    scale = CHUNK / latest if latest > CHUNK + 30 else 1.0
    return TIME_RE.sub(lambda m: f"[{hms(round(to_sec(m.group(1)) * scale) + offset)}]", text)


def hms(sec: int) -> str:
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def info(vid: str) -> dict:
    local = AUDIO / f"{vid}.json"  # описание для локальной (не YouTube) записи
    if local.exists():
        return json.loads(local.read_text(encoding="utf-8"))
    catalog = VIDEO / "catalog.jsonl"
    if catalog.exists():
        for line in catalog.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row["id"] == vid:
                return row
    out = subprocess.run([YTDLP, "-q", "--no-warnings", "-J", "--skip-download",
                          f"https://www.youtube.com/watch?v={vid}"], capture_output=True, text=True).stdout
    return json.loads(out)


def chunks(vid: str) -> list[Path]:
    work = AUDIO / vid / CHUNK_DIR
    work.mkdir(parents=True, exist_ok=True)
    parts = sorted(work.glob("part_*.mp3"))
    if not parts:
        src = AUDIO / f"{vid}.m4a"
        if not src.exists():
            subprocess.run([YTDLP, "-q", "--no-warnings", "-f", "bestaudio[ext=m4a]/bestaudio",
                            "-x", "--audio-format", "m4a", "-o", str(AUDIO / "%(id)s.%(ext)s"),
                            f"https://www.youtube.com/watch?v={vid}"], check=True)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(src), "-ac", "1", "-ar", "16000",
                        "-b:a", BITRATE, "-f", "segment", "-segment_time", str(CHUNK),
                        str(work / "part_%03d.mp3")], check=True)
        parts = sorted(work.glob("part_*.mp3"))
    too_big = [p.name for p in parts if p.stat().st_size > MAX_CHUNK_BYTES]
    if too_big:
        raise RuntimeError(f"{vid}: фрагменты больше {MAX_CHUNK_BYTES} байт (модель их не дослушает): {too_big}")
    return parts


def transcribe_part(part: Path, n: int, total: int, meta: dict) -> str:
    prompt = PROMPT.format(file=part.name, n=n, total=total, participants=participants_hint(meta),
                           title=meta.get("title"), channel=meta.get("channel"),
                           date=meta.get("upload_date"),
                           description=(meta.get("description") or "")[:500].replace("\n", " "))
    res = subprocess.run(["agy", "--sandbox", "--model", MODEL, "--print-timeout", "900s",
                          "--output-format", "json", "-p", prompt],
                         cwd=part.parent, capture_output=True, text=True)
    try:
        data = json.loads(res.stdout)
        return (data.get("result") or data).get("response", "").strip()
    except (json.JSONDecodeError, AttributeError):
        return res.stdout.strip() or f"[ошибка agy: {res.stderr.strip()[:300]}]"


# Куски промпта (с учётом регистра — в живой речи бывает «правила:») и служебный вывод модели
PROMPT_LEAK = re.compile(r"Главный человек —|НЕ запускай|read_file|Это фрагмент \d+ из \d+|^Правила:|ГОВОРЯЩИЙ:|"
                         r"total_tokens|prompt_tokens|```|\bthought\b", re.M)


def problems(text: str) -> list[str]:
    """Почему ответ не годится как расшифровка (пустой список — годится)."""
    if not text.strip() or text.startswith("[ошибка"):
        return ["пусто или ошибка"]
    lines = [l for l in text.splitlines() if l.strip()]
    timed = [l for l in lines if TIME_RE.match(l)]
    out = []
    if len(timed) < 2:
        out.append("меньше двух строк с таймкодом")
    if len(lines) - len(timed) > 30:  # стихи, прочитанные со сцены, бывают без таймкодов построчно
        out.append(f"строк без таймкода: {len(lines) - len(timed)}")
    if PROMPT_LEAK.search(text):
        out.append("служебный текст / куски инструкции")
    latin = re.findall(r"\b[A-Za-z]{3,}\b", text)
    if len(latin) > 15:
        out.append(f"английский текст ({len(latin)} слов)")
    secs = [to_sec(m) for m in TIME_RE.findall(text)]
    if sum(1 for a, b in zip(secs, secs[1:]) if b + 60 < a):
        out.append("время откатывается назад (повтор черновика)")
    bodies = [TIME_RE.sub("", l).strip() for l in timed]
    repeats = sum(c - 1 for c in __import__("collections").Counter(b for b in bodies if len(b) > 40).values() if c > 1)
    if repeats >= 3:
        out.append(f"повторяющиеся реплики: {repeats}")
    return out


def looks_valid(text: str) -> bool:
    return not problems(text)


VERIFY_MODEL = os.environ.get("VERIFY_MODEL", "gemini-4-carbon-medium")
VERIFY_PROMPT = """Прочитай аудиофайл {file} инструментом чтения файлов (read_file) и файл {transcript} тем же
инструментом. Никаких команд терминала не запускай. {transcript} — автоматическая расшифровка этого аудио
(время [мм:сс] от начала файла). Расшифровщик иногда ДОСОЧИНЯЕТ речь: гладкие связные фрагменты,
объявления, «окончания занятий», перерывы, рассказы, которых в записи нет, особенно там, где звучит музыка,
песня или тишина. Сверь каждую строку с тем, что реально звучит.
Ответь JSON: {{"fabricated": [список таймкодов строк, которых в записи НЕТ или которые явно не соответствуют
звучащему, в формате "мм:сс"], "comment": "одна фраза"}}. Если всё соответствует — пустой список.
Отмечай только то, в чём уверен: неточности отдельных слов не считаются."""
VERIFY_SCHEMA = {"type": "object", "required": ["fabricated", "comment"],
                 "properties": {"fabricated": {"type": "array", "items": {"type": "string"}},
                                "comment": {"type": "string"}}}


def verify_part(part: Path, text: str) -> tuple[list[str], str]:
    """Вторая модель слушает фрагмент и отмечает строки расшифровки, которых нет на записи."""
    tfile = part.with_suffix(".to_verify.txt")
    tfile.write_text(text, encoding="utf-8")
    res = subprocess.run(["agy", "--sandbox", "--model", VERIFY_MODEL, "--print-timeout", "900s",
                          "--output-format", "json", "--json-schema", json.dumps(VERIFY_SCHEMA),
                          "-p", VERIFY_PROMPT.format(file=part.name, transcript=tfile.name)],
                         cwd=part.parent, capture_output=True, text=True)
    tfile.unlink(missing_ok=True)
    try:
        resp = json.loads(res.stdout).get("response", "")
        data = json.loads(resp) if isinstance(resp, str) else resp
        return [t.strip("[] ") for t in data["fabricated"]], data.get("comment", "")
    except Exception as e:
        raise RuntimeError(f"сверка не удалась: {e}; {res.stderr[-200:]}")


def drop_fabricated(text: str, stamps: list[str]) -> tuple[str, int]:
    """Убирает строки с таймкодами, которые сверка признала отсутствующими на записи."""
    bad = {to_sec(s) for s in stamps if re.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?", s)}
    out, dropped, skipping = [], 0, False
    for line in text.splitlines():
        m = TIME_RE.match(line)
        if m:
            skipping = to_sec(m.group(1)) in bad
        if skipping:
            dropped += line.strip() != ""
            continue
        out.append(line)
    return "\n".join(out), dropped


def clean_part(part: Path, text: str) -> str:
    """Расшифровка фрагмента без строк, которые сверка признала отсутствующими на записи."""
    verified = part.with_suffix(".verify.json")
    if verified.exists():
        text, _ = drop_fabricated(text, json.loads(verified.read_text(encoding="utf-8"))["fabricated"])
    return text


def transcribe(vid: str):
    OUT.mkdir(parents=True, exist_ok=True)
    meta = info(vid)
    target = OUT / f"{vid}.md"
    parts = chunks(vid)
    texts = []
    for n, part in enumerate(parts, 1):
        cache = part.with_suffix(".rel.txt")  # время от начала фрагмента
        for _ in range(3):
            if cache.exists() and looks_valid(cache.read_text(encoding="utf-8")):
                break
            cache.write_text(transcribe_part(part, n, len(parts), meta), encoding="utf-8")
        text = cache.read_text(encoding="utf-8")
        if not looks_valid(text):
            print(f"  {vid}: фрагмент {n} не расшифровался после 3 попыток: {problems(text)}", file=sys.stderr)
            continue
        verified = part.with_suffix(".verify.json")
        if not verified.exists():
            try:
                stamps, comment = verify_part(part, text)
                verified.write_text(json.dumps({"fabricated": stamps, "comment": comment}, ensure_ascii=False),
                                    encoding="utf-8")
            except RuntimeError as e:
                print(f"  {vid}: фрагмент {n}: {e}", file=sys.stderr)
        texts.append(shift_times(clean_part(part, text), (n - 1) * CHUNK))
        print(f"  {vid}: фрагмент {n}/{len(parts)}", flush=True)
    unverified = sum(not p.with_suffix(".verify.json").exists() for p in parts)
    write_transcript(vid, meta, texts, total=len(parts), unverified=unverified)
    print(f"готово -> {target}")


def checked_by_whisper(vid: str) -> int:
    """Сколько фрагментов сверено не второй моделью по звуку, а с независимой расшифровкой Whisper."""
    files = (AUDIO / vid / CHUNK_DIR).glob("*.verify.json")
    return sum(json.loads(f.read_text(encoding="utf-8")).get("by") == "whisper" for f in files)


def write_transcript(vid: str, meta: dict, texts: list[str], total: int, unverified: int = 0):
    note = "" if len(texts) == total else f" — ЧАСТИЧНО: готово {len(texts)} из {total} фрагментов"
    if unverified:
        note += (f"; со записью сверено {total - unverified} из {total} фрагментов"
                 if unverified < total else "; сверка с записью ещё не проводилась")
    if by_whisper := checked_by_whisper(vid):
        note += f"; {by_whisper} из {total} фрагментов проверено по второй расшифровке (Whisper)"
    header = (f"# {meta.get('title')}\n\n{meta.get('url') or 'https://www.youtube.com/watch?v=' + vid}\n"
              f"Канал: {meta.get('channel')}, загружено {meta.get('upload_date')}\n"
              f"Расшифровка: {MODEL}, сверка с записью: {VERIFY_MODEL} (автоматическая, возможны ошибки){note}\n\n")
    (OUT / f"{vid}.md").write_text(header + "\n\n".join(texts) + "\n", encoding="utf-8")


def assemble():
    """Пересобирает расшифровки всех записей из кэша готовых фрагментов, включая незаконченные
    (пропуски допустимы: таймкоды считаются по номеру фрагмента)."""
    OUT.mkdir(parents=True, exist_ok=True)
    for work in sorted(p / CHUNK_DIR for p in AUDIO.iterdir() if (p / CHUNK_DIR).is_dir()):
        parts = sorted(work.glob("part_*.mp3"))
        texts = []
        for n, part in enumerate(parts, 1):
            cache = part.with_suffix(".rel.txt")
            text = cache.read_text(encoding="utf-8") if cache.exists() else ""
            if looks_valid(text):
                texts.append(shift_times(clean_part(part, text), (n - 1) * CHUNK))
        if texts:
            unverified = sum(not p.with_suffix(".verify.json").exists() for p in parts)
            write_transcript(work.parent.name, info(work.parent.name), texts, total=len(parts), unverified=unverified)
            if len(texts) < len(parts):
                print(f"  {work.parent.name}: частично, {len(texts)}/{len(parts)}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
    elif sys.argv[1] in ("--assemble", "--partial"):
        assemble()
    else:
        for vid in sys.argv[1:]:
            transcribe(vid)
