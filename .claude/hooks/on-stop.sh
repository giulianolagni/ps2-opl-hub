#!/usr/bin/env bash
# Stop hook: na nuvem, o Claude só encerra com scripts/check.sh passando.
[ "${CLAUDE_CODE_REMOTE:-}" = "true" ] || exit 0
cd "${CLAUDE_PROJECT_DIR:-}" || exit 2

if bash scripts/check.sh > /tmp/check.log 2>&1 < /dev/null; then rm -f /tmp/check.tries; exit 0; fi

# Depois de 3 bloqueios, desiste: evita um laço quando a falha não tem conserto na sessão.
tries=$(( $(cat /tmp/check.tries 2>/dev/null || echo 0) + 1 ))
if [ "$tries" -gt 3 ]; then
  rm -f /tmp/check.tries
  echo '{"systemMessage": "scripts/check.sh continua falhando depois de 3 tentativas. Veja /tmp/check.log."}'
  exit 0
fi
echo "$tries" > /tmp/check.tries

tail -n 80 /tmp/check.log | tail -c 8000 >&2
echo "Checks failed" >&2
exit 2
