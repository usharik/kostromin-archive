#!/usr/bin/env bash
# Публикует новые данные в архив на GitHub (usharik/kostromin-archive):
# обновляет корпус и индекс, проверяет базу, выгружает архив, коммитит и отправляет изменения.
# Если проверка нашла ошибки — останавливается, ничего не публикуя.
#
#     pipeline/publish.sh            # опубликовать
#     pipeline/publish.sh --dry-run  # показать, что изменится, без коммита
set -euo pipefail
cd "$(dirname "$0")/.."
ARCHIVE="${KOSTROMIN_ARCHIVE:-$HOME/dev/kostromin-archive}"

pipeline/refresh.sh
if ! .venv/bin/python pipeline/check.py | grep -q "^Ошибок: 0"; then
    echo "Проверка базы нашла ошибки — публикация отменена. Подробности: .venv/bin/python pipeline/check.py"
    exit 1
fi
.venv/bin/python pipeline/export.py "$ARCHIVE"
# Код сбора и обработки хранится в архиве рядом с текстами (сырые данные — нет: в них личные контакты)
mkdir -p "$ARCHIVE/tools"
rsync -a --delete --exclude='__pycache__' --exclude='.DS_Store' pipeline scraper requirements.txt "$ARCHIVE/tools/"

cd "$ARCHIVE"
git add -A
if git diff --cached --quiet; then
    echo "Изменений нет."
    exit 0
fi

# Сводка для сообщения коммита: какие документы добавлены и изменены
added=$(git diff --cached --name-only --diff-filter=A -- texts | grep '\.md$' || true)
changed=$(git diff --cached --name-only --diff-filter=M -- texts | grep '\.md$' || true)
removed=$(git diff --cached --name-only --diff-filter=D -- texts | grep '\.md$' || true)
# Документы не должны пропадать молча: удаление публикуется только с явным ALLOW_DELETE=1
if [ -n "$removed" ] && [ "${ALLOW_DELETE:-}" != "1" ]; then
    echo "Из архива пропадают документы — публикация остановлена:"; echo "$removed" | sed 's/^/  - /'
    echo "Если удаление задумано, запустите: ALLOW_DELETE=1 pipeline/publish.sh"
    git reset -q
    exit 1
fi
title() { sed -n 's/^title: "\(.*\)"$/\1/p' "$1" | head -1; }
{
    echo "Обновление архива: +$(echo -n "$added" | grep -c . || true), изменено $(echo -n "$changed" | grep -c . || true), удалено $(echo -n "$removed" | grep -c . || true)"
    echo
    [ -n "$added" ] && { echo "Добавлено:"; while read -r f; do echo "- $(title "$f") ($f)"; done <<< "$added"; echo; }
    # sed, а не head: head закрывает канал раньше времени, и под pipefail скрипт молча падал
    [ -n "$changed" ] && { echo "Изменено:"; sed -n '1,30p' <<< "$changed" | while read -r f; do echo "- $(title "$f")"; done
                           n=$(grep -c . <<< "$changed"); [ "$n" -gt 30 ] && echo "- … и ещё $((n - 30))"; echo; }
    [ -n "$removed" ] && { echo "Удалено:"; echo "$removed" | sed 's/^/- /'; echo; }
    echo "Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>"
} > /tmp/kostromin_commit_msg.txt

git diff --cached --stat | tail -1
if [ "${1:-}" = "--dry-run" ]; then
    cat /tmp/kostromin_commit_msg.txt
    git reset -q
    exit 0
fi
git commit -q -F /tmp/kostromin_commit_msg.txt
git push -q
echo "Опубликовано: $(git log -1 --format='%h %s')"
