# ps2-opl-hub

Gerenciador cross-platform e automatizado de PlayStation 2 via cabo de rede, para
OPL (Open PS2 Loader) + wLaunchELF, com sincronização opcional para MX4SIO.

## Estado atual

- **Fase 0 (fundação)**: configuração, `/api/health` e fixtures de teste.
- **Fase 1 (concluída)**: leitor ISO9660, conversão `.bin/.cue`, extração segura de
  `.zip`/`.7z`, ZSO, catálogo SQLite, processador e watcher da `inbox/`.

**Ainda não existem**: capas/metadados (`ART/`), FTP, sync MX4SIO, container Samba,
frontend e endpoints além de `/api/health`. O `InboxWatcher` ainda **não é iniciado
pela API** (`app/main.py`).

## Arquitetura

```
                 ┌──────────────┐   HTTP    ┌────────────────────────┐
  Navegador ───► │  frontend/   │ ────────► │  backend/ (FastAPI)    │
                 └──────────────┘           │  SQLite (catálogo)     │
                                            └───┬──────────┬─────────┘
                     data/inbox ── watchdog ────┘          │ grava
                                                           ▼
                                                     data/PS2SMB
                                                           │ somente este diretório
                                             ┌─────────────▼─────────┐
  PS2 (OPL) ◄──── SMBv1 ─────────────────────┤ container Samba       │
                                             └───────────────────────┘
  PS2 (wLaunchELF) ◄──── FTP ──── backend
```

Fluxo de uma imagem nova (o passo 5, exceto o registro no SQLite, ainda não existe):

1. Chega em `data/inbox` e é detectada (watchdog).
2. Validação ISO9660 e leitura do `SYSTEM.CNF` para obter o Game ID.
3. Conversão `.bin/.cue` → `.iso` quando necessário; compressão ZSO opcional (lz4).
4. Nomeação e movimentação para `CD/` ou `DVD/` em `data/PS2SMB`.
5. Capas e metadados (httpx, Pillow) em `ART/`; registro no SQLite.

Separadamente: transferência e backup via FTP (wLaunchELF) e sync opcional para
cartão MX4SIO.

### Layout do repositório

| Caminho | Conteúdo |
|---|---|
| `backend/app/` | Código da API (`config.py`, `main.py`) |
| `backend/app/core/` | `iso_reader`, `zso`, `bincue`, `archive`, `library` (pastas do OPL) |
| `backend/app/db/` | Catálogo SQLite (`aiosqlite`): `database.py`, `models.py` |
| `backend/app/services/` | `inbox_processor.py`, `watcher.py` |
| `backend/tests/` | Testes; `fixtures/iso_builder.py` gera imagens sintéticas |
| `frontend/` | SPA React (a criar) |
| `docker/` | Containers, incluindo o Samba (a criar) |
| `docs/` | Documentação complementar |
| `data/` | Runtime, **fora do git**: `inbox/`, `PS2SMB/`, `backups/` |

### Regras do processamento da inbox

- Só arquivos diretamente em `inbox/` (`.iso`, `.zso`, `.cue`, `.zip`, `.7z`); outras
  extensões são ignoradas. Um `.cue` espera os arquivos que referencia.
- Trabalho intermediário em `inbox/.tmp/`; conteúdo inválido ou nome já existente na
  biblioteca vai para `inbox/erro/`. Falhas do ambiente (`OSError`, SQLite) mantêm o
  arquivo na inbox.
- A instalação é tudo ou nada (arquivos e registros): uma falha desfaz o que foi movido.
- O original é **removido** depois que o jogo entra na biblioteca. Nada é sobrescrito.
- Mídia: acima de 700 MiB é DVD; senão `CD-XA001` no PVD indica CD. BIN de setores
  2352 é sempre CD.
- ZSO: cabeçalho `<4sIQIBBH` (24 bytes).

### Convenções do OPL

- Game ID no formato `SLUS_203.12` (4 letras, `_`, 3 dígitos, `.`, 2 dígitos).
- Nome `modern`: `Nome do Jogo.iso`. Nome `legacy`: `SLUS_203.12.Nome do Jogo.iso`.
- Capas em `ART/`, nomeadas pelo Game ID (p.ex. `SLUS_203.12_COV.jpg`).

## Stack

- **Backend:** Python 3.12, FastAPI, Pydantic v2 (+ pydantic-settings), SQLite,
  watchdog, Pillow, lz4, httpx.
- **Frontend:** React + TypeScript + Vite + Tailwind.
- **Testes:** pytest + pytest-asyncio; `pycdlib` apenas para validar as fixtures.

Dependências entram em `backend/pyproject.toml` **e** `backend/requirements.txt`
(mantenha os dois em sincronia) na fase que passar a usá-las. Pillow ainda não está
declarado.

## Comandos

```powershell
# a partir de backend/
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt   # Linux/macOS: .venv/bin/python
.venv\Scripts\python -m pytest
.venv\Scripts\python -m uvicorn app.main:app --reload
```

Ao subir com `uvicorn` pela linha de comando, host e porta vêm das flags
(`--host`, `--port`); `python -m app.main` usa `PS2HUB_WEB_HOST`/`PS2HUB_WEB_PORT`.

## Convenções de código

- `pathlib.Path` para todos os caminhos; nada de concatenar strings ou `os.path`.
- Caminhos relativos da configuração são ancorados na raiz do repositório, nunca
  no diretório de trabalho atual.
- Configuração só via `app.config.get_settings()`, com variáveis `PS2HUB_*`. Toda
  variável nova vai também para `.env.example` (há teste que verifica isso).
- Importar um módulo não pode ter efeitos colaterais (criar diretórios, abrir rede).
- Type hints em todo o código. Identificadores em inglês; documentação,
  comentários e docstrings em português.
- Leitura e escrita de texto com `encoding` explícito (o padrão do Windows não é UTF-8).
- Testes não dependem de rede, de um PS2 real nem do `.env` local, e usam `tmp_path`.
  Nunca versionar imagens de jogos; use o `iso_builder`.

## Regras de segurança

### Caminhos e arquivos

- Todo caminho vindo de fora (API, nome de arquivo, arquivo compactado, FTP,
  `SYSTEM.CNF`, `.cue`) é **não confiável**.
- **Path traversal:** resolver com `Path.resolve()` e exigir
  `resolved.is_relative_to(base.resolve())` antes de qualquer leitura, escrita,
  movimentação ou exclusão. Rejeitar caminhos absolutos, `..` e nomes com separador
  onde se espera só um nome de arquivo.
- **Zip-slip:** nunca usar `extractall()` sem validação. Checar cada membro com a
  regra acima, rejeitar links simbólicos e limitar o tamanho total extraído.
- Subprocessos com lista de argumentos, nunca `shell=True`.

### Segredos e rede

- Nenhuma senha, chave ou IP fixo no código. Tudo vem do `.env`.
- Segredos usam `SecretStr` e nunca aparecem em logs ou respostas da API.
- A API escuta em `127.0.0.1` por padrão.
- **SMBv1 é inseguro** e existe só porque o OPL exige: roda **isolado em container**,
  expõe apenas `data/PS2SMB`, somente na rede local, nunca na internet. Não habilitar
  SMBv1 no sistema hospedeiro.

## Git

Commits são feitos pelo Tech Lead após revisão: não execute `git commit`.
