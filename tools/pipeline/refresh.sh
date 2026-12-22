#!/usr/bin/env bash
# Подключает к поиску всё, что уже расшифровано: пересобирает расшифровки (в том числе незаконченные)
# из готовых фрагментов, пересобирает корпус и дополняет поисковый индекс (векторы — только для новых фрагментов).
set -euo pipefail
cd "$(dirname "$0")/.."
.venv/bin/python scraper/transcribe.py --assemble
.venv/bin/python pipeline/build_about.py > /dev/null
.venv/bin/python pipeline/build_corpus.py
HF_HUB_DISABLE_PROGRESS_BARS=1 TRANSFORMERS_VERBOSITY=error .venv/bin/python pipeline/search.py index 2>&1 \
    | grep -v -E 'Redirects|HF_TOKEN'
.venv/bin/python pipeline/check.py | grep -E "ОШИБКА|^Ошибок"
