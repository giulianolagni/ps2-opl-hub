#!/usr/bin/env bash
# Verificação completa do repositório, a partir de um clone novo (Linux ou Git Bash).
# Instala o que faltar, roda tudo e lista as falhas no fim. Não cobre o build do Docker.
set -u
cd "$(dirname "$0")/.." || exit 1

failures=()

step() {
  local name=$1
  shift
  echo "==> $name"
  "$@" || failures+=("$name")
}

# Recebe pares "nome" "função argumentos", roda todos ao mesmo tempo e espera.
parallel_steps() {
  local logs names=() pids=() i
  logs=$(mktemp -d) || { failures+=("mktemp"); return; }
  while [ $# -gt 0 ]; do
    $2 >"$logs/${#pids[@]}" 2>&1 &
    pids+=($!)
    names+=("$1")
    shift 2
  done
  for i in "${!pids[@]}"; do
    wait "${pids[$i]}" || failures+=("${names[$i]}")
    echo "==> ${names[$i]}"
    cat "$logs/$i"
  done
  rm -rf "$logs"
}

venv_python() {
  local candidate
  for candidate in backend/.venv/bin/python backend/.venv/Scripts/python.exe; do
    [ -x "$candidate" ] && echo "$candidate" && return
  done
  return 1
}

create_venv() {
  local candidate
  for candidate in python3.12 python3 python; do
    if "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
      "$candidate" -m venv backend/.venv && return
      rm -rf backend/.venv # um venv pela metade enganaria a próxima execução
      return 1
    fi
  done
  echo "Python 3.12 ou mais novo não encontrado"
  return 1
}

python_deps() {
  venv_python >/dev/null || create_venv || return 1
  local marker=backend/.venv/.check-deps
  [ "$marker" -nt backend/requirements.txt ] && return
  "$(venv_python)" -m pip install -q --disable-pip-version-check \
    -r backend/requirements.txt && touch "$marker"
}

deps_in_sync() {
  "$(venv_python)" - <<'PY'
import sys
import tomllib
from pathlib import Path

project = tomllib.loads(Path("backend/pyproject.toml").read_text(encoding="utf-8"))["project"]
declared = {*project["dependencies"], *project["optional-dependencies"]["dev"]}
lines = Path("backend/requirements.txt").read_text(encoding="utf-8").splitlines()
required = {line.strip() for line in lines if line.strip() and not line.startswith("#")}
if declared != required:
    sys.exit(f"pyproject.toml e requirements.txt diferem: {sorted(declared ^ required)}")
PY
}

no_game_images() {
  local tracked
  tracked=$(git ls-files) || return 1
  ! grep -iE '\.(iso|zso|bin|cue)$' <<<"$tracked"
}

# Antes do pytest: sem frontend/dist, o smoke test do servidor real é pulado.
frontend_build() (
  cd frontend || exit 1
  if [ ! node_modules/.package-lock.json -nt package-lock.json ]; then
    npm ci --no-audit --no-fund || exit 1
  fi
  npm run build
)

# Parte $1 de $SHARDS: os arquivos de teste são distribuídos em rodízio. Cada parte tem
# seu basetemp, porque o pytest apaga o dele ao começar.
SHARDS=3
backend_tests() {
  local file files=() i=0
  for file in backend/tests/test_*.py; do
    [ $((i++ % SHARDS)) -eq "$1" ] && files+=("$file")
  done
  "$(venv_python)" -m pytest -q -rs -p no:cacheprovider \
    --basetemp=".pytest_tmp/check-$1" "${files[@]}"
}

step "nenhuma imagem de jogo versionada" no_game_images
parallel_steps \
  "build do frontend" frontend_build \
  "dependências Python" python_deps
if venv_python >/dev/null; then
  step "pyproject.toml e requirements.txt em sincronia" deps_in_sync
  mkdir -p .pytest_tmp
  parallel_steps \
    "testes do backend (1/3)" "backend_tests 0" \
    "testes do backend (2/3)" "backend_tests 1" \
    "testes do backend (3/3)" "backend_tests 2"
fi

echo
if [ ${#failures[@]} -gt 0 ]; then
  echo "Falhou:"
  printf -- '- %s\n' "${failures[@]}"
  exit 1
fi
echo "Tudo certo."
