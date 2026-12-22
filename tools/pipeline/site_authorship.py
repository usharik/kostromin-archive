"""Авторство материалов сайта ЦАП (по проверке 10.11.2026, см. audit/2026-11-10_fable_audit.md).

Ключ — имя файла или page_N. Категории:
  его текст         — написано им;
  его выступление   — расшифровка его доклада/лекции, есть реплики других (размечены в тексте);
  совместный        — соавторство;
  не указано        — методички школы без подписи (вероятно его, но не подтверждено);
  справочное        — списки песен, расписания, таблицы, анонсы, оглавления;
  чужой текст       — автор другой человек; он лишь участвовал или редактировал;
  о нём             — текст других людей о нём.
Только первые четыре категории попадают в корпус как «его слова».
"""

import re
from pathlib import Path

HIS = {"page_214", "page_224", "page_230", "page_232", "page_433", "page_468", "page_482", "page_509",
       "page_1244", "page_418", "gorodnit.pdf", "gorodnit2.pdf", "about.pdf", "igr_oku.pdf",
       "igr_vys3.pdf", "igra_vi1.pdf", "stroj.pdf", "yakusheva.pdf", "oboznachen.pdf"}
SPEECH = {"page_1313", "page_524", "page_1315", "page_866", "240720051.doc", "mp.pdf"}
JOINT = {"page_748": "совместно с В. Барке, А. Перминым, Ю. Ревичем (1977)"}
UNKNOWN = {"page_1176", "page_1177", "page_1242", "page_421", "page_408", "Kolesa.doc", "kolesa.doc"}
FOREIGN = {"page_1320": "доклад В. Дашкевича; Костромин — один из задающих вопросы",
           "page_221": "телепередача «Тем временем»; Костромин сверял расшифровку, в эфире не участвовал",
           "TablOsnGl.pdf": "выписка из учебника «Сценическая речь» (ГИТИС)",
           "TablOsnGl.doc": "выписка из учебника «Сценическая речь» (ГИТИС)",
           "12strelnikova.doc": "гимнастика А. Н. Стрельниковой",
           "metry_i_razmery.pdf": "по учебнику И. В. Способина"}
ABOUT = {"page_1209": "вступительное слово И. Хвостовой к его докладу",
         "page_1220": "вступительное слово И. Хвостовой к его докладу"}

# Дубли: тот же текст в другом файле — оставляем лучшую версию (ключ дубля -> ключ основной)
DUPLICATES = {"igraem Vysockogo.pdf": "igr_vys3.pdf", "igra_go2.pdf": "gorodnit.pdf",
              "igra_go4.pdf": "gorodnit2.pdf", "vizbor.pdf": "igra_vi1.pdf", "nastroy.pdf": "stroj.pdf",
              "slushaj.pdf": "yakusheva.pdf", "interval.pdf": "interval.doc", "page_671": "page_420",
              "page_876": "page_870", "page_1165": "page_1177"}

# Служебный мусор страниц сайта — убирается из текста
TRASH = [
    re.compile(r"^(Вернуться к предыдущему докладу|Перейти к списку докладов|Перейти к следующему докладу"
               r"|Вернуться к предыдущей программе|Перейти к списку программ|Перейти к следующей программе)\s*$", re.M),
    re.compile(r"^\s*СТРАНИЦА НАХОДИТСЯ В РАЗРАБОТКЕ!*\s*$", re.M | re.I),
    re.compile(r"^\s*PAGE\s*(\d+)?\s*$", re.M),
    re.compile(r"^.*отопление теплицы.*$", re.M | re.I),
]


def authorship(key: str) -> tuple[str, str]:
    """(категория, пояснение) для материала сайта."""
    if key in HIS:
        return "его текст", ""
    if key in SPEECH:
        return "его выступление", "расшифровка; реплики других участников размечены в тексте"
    if key in JOINT:
        return "совместный", JOINT[key]
    if key in UNKNOWN:
        return "не указано", "методика гитарной школы ЦАП, подписи автора нет"
    if key in FOREIGN:
        return "чужой текст", FOREIGN[key]
    if key in ABOUT:
        return "о нём", ABOUT[key]
    return "справочное", "списки, расписания, таблицы, анонсы"


IN_CORPUS = {"его текст", "его выступление", "совместный", "не указано"}


def clean_trash(text: str) -> str:
    for rx in TRASH:
        text = rx.sub("", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# Вычитанные по скану версии распознанных PDF (data/ocr_fixed/<имя pdf без .pdf>.md: YAML-шапка + текст)
PROOFREAD_DIR = Path(__file__).resolve().parent.parent / "data" / "ocr_fixed"


def proofread(key: str) -> dict | None:
    """{"meta": {...}, "text": ...} для вычитанной версии скана или None."""
    path = PROOFREAD_DIR / (Path(key).stem + ".md")
    if not key.endswith(".pdf") or not path.exists():
        return None
    raw = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n+(.*)$", raw, re.S)
    if not m or len(m.group(2).split()) < 50:
        return None
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip('"\'')
    return {"meta": meta, "text": m.group(2).strip()}
