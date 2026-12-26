# ps2-opl-hub

Gerenciador cross-platform e automatizado de PlayStation 2 via cabo de rede, para
OPL (Open PS2 Loader) + wLaunchELF, com sincronização opcional para MX4SIO.

## Estado atual

- **Fase 0 (fundação)**: configuração, `/api/health` e fixtures de teste.
- **Fase 1 (concluída)**: leitor ISO9660, conversão `.bin/.cue`, extração segura de
  `.zip`/`.7z`, ZSO, catálogo SQLite, processador e watcher da `inbox/`.

- **Fase 2 (concluída)**: catálogo de metadados, conversão de artes para os slots do
  OPL, scraper em cascata, `CFG/<GAME_ID>.cfg` e `ArtService`.

- **Fase 3 (concluída)**: cliente FTP para o wLaunchELF, backup/restauração de Memory
  Cards, atualização do OPL com rollback, `Ps2FtpService` e `GET /api/ps2/ftp/status`.

- **Fase 4 (concluída)**: API REST completa, eventos SSE, sync seguro do MX4SIO e
  `InboxWatcher`/`ArtService` ligados no `lifespan`.

- **Fase 5 (concluída)**: dashboard web (React + TypeScript + Vite + Tailwind) em
  `frontend/`, com as abas Biblioteca, Inbox & Fila, PS2 Rede, MX4SIO Sync e
  Configurações; a API serve o build de `frontend/dist`.

- **Fase 6 (concluída, v1.0.0)**: `Dockerfile` multi-stage, `docker-compose.yml` (app,
  Samba SMBv1 isolado e perfil opcional `udpbd`), `README.md`, `docs/GUIA_PS2_REDE.md` e
  varredura periódica da inbox.

**Pendências:** o frontend não tem testes automatizados. A API **não tem autenticação**.
Nada foi testado em um PS2 ou cartão SD reais, só contra o servidor mock e diretórios
temporários. **As imagens e os containers Docker nunca foram construídos nem executados**
(o host de desenvolvimento não tem Docker): negociação SMBv1 com o OPL, posse de arquivos
em bind mounts e UDPBD estão sem validação.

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

Fluxo de uma imagem nova (o passo 5 depende do `ArtService`):

1. Chega em `data/inbox` e é detectada (watchdog).
2. Validação ISO9660 e leitura do `SYSTEM.CNF` para obter o Game ID.
3. Conversão `.bin/.cue` → `.iso` quando necessário; compressão ZSO opcional (lz4).
4. Nomeação e movimentação para `CD/` ou `DVD/` em `data/PS2SMB`.
5. Registro no SQLite; depois, CFG em `CFG/` e capas (httpx, Pillow) em `ART/`.

Separadamente: transferência e backup via FTP (wLaunchELF) e sync opcional para
cartão MX4SIO.

### Layout do repositório

| Caminho | Conteúdo |
|---|---|
| `backend/app/` | Código da API (`config.py`, `main.py` com `create_app`) |
| `backend/app/core/` | `iso_reader`, `zso`, `bincue`, `archive`, `library` (pastas do OPL) |
| `backend/app/art/` | `catalog` (+ `catalog_data.json`), `image_processor`, `scraper`, `cfg`, `paths` |
| `backend/app/db/` | Catálogo SQLite (`aiosqlite`): `database.py`, `models.py` |
| `backend/app/ps2/` | `paths`, `ftp_client`, `mc_backup`, `opl_updater`, `snapshots` |
| `backend/app/api/` | Routers (`games`, `art`, `inbox`, `ps2_ftp`, `mx4sio`, `settings`, `events`), `deps`, `schemas`, `errors` |
| `backend/app/services/` | `inbox_processor.py`, `watcher.py`, `art_service.py`, `ps2_ftp_service.py`, `mx4sio_sync.py`, `events.py`, `runtime_settings.py` |
| `backend/tests/` | Testes; `fixtures/iso_builder.py` gera imagens e `fixtures/mock_ftp.py` imita o `ps2ftpd` |
| `frontend/` | SPA React: `src/api/` (tipos e cliente), `src/hooks/` (SSE), `src/tabs/`, `src/components/` |
| `Dockerfile`, `docker-compose.yml` | Imagem da aplicação e stack |
| `docker/` | `app/entrypoint.sh`, `smb/` (Samba) e `udpbd/` (opcional) |
| `docs/` | `GUIA_PS2_REDE.md` |
| `data/` | Runtime, **fora do git**: `inbox/`, `PS2SMB/`, `backups/`, `cache/` |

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

- O watcher também varre a inbox a cada 5 s: eventos de arquivo não chegam ao container
  por bind mounts do Docker Desktop. O que continua na inbox depois de processado só é
  repetido se mudar.

### Regras de artes e CFG

- Slots: `COV` 140x200, `COV2` 242x344, `BG` 640x480, `SCR` 250x188 (JPEG); `ICO` 64x64,
  `LGO` 300x125 (PNG RGBA). **Pendência:** no `master` do OPL,
  `ethGetImage` usa `texDiscoverLoad`, que só abre `.png`; assim, `COV`, `COV2`, `BG` e
  `SCR` em JPEG não aparecem via rede, apesar de `has_cover=True`. Decidir se mudam para PNG.
- Cascata: cache → OPL art (por serial) → ps2-covers → Libretro → SteamGridDB → IGDB.
- O enriquecimento não sobrescreve artes existentes, e sua falha não afeta a instalação.
- CFG: precedência overrides > arquivo existente > catálogo; ZSO sempre liga o bit 1
  de `$Compatibility`. Valores de até 255 bytes; `Players=players/N`, `Vmode=vmode/ntsc`.

### Regras do FTP (wLaunchELF / `ps2ftpd`)

- **Uma conexão por vez.** Toda operação passa pelo lock do `Ps2FtpClient`; sequências
  usam `client.session()` (não reentrante). Manter uma única instância do serviço
  (hoje em `app.state`); `uvicorn` com vários workers quebraria essa garantia.
- Todo caminho remoto passa por `validate_ps2_path`. Dispositivos aceitos: `mc`, `hdd`,
  `pfs`. MX4SIO, `bdm` e `mass` são bloqueados (risco de queda do IOP). Arquivos cujo
  nome apenas contém "mx4sio" (p.ex. `mx4sio_bd.irx`) são permitidos.
- O servidor não tem `MLSD`; `CWD` responde 250 até para pasta inexistente; um envio
  interrompido pode responder `226`. Por isso: existência se confere por `LIST` e todo
  envio é verificado (tamanho; no OPL, também SHA-256 por releitura).
- Login: o wLaunchELF inicia o `ps2ftpd` com `-anonymous`, então o padrão (sem usuário) serve.
- Backups: `backups/mc/<slot>/<id>/` e `backups/opl/<id>/`; só valem com `manifest.json`,
  gravado por último. A restauração exige `confirm=True`, confere tudo antes de enviar e
  não apaga arquivos do cartão que não estejam no backup.

### Convenções do OPL

- Game ID no formato `SLUS_203.12` (4 letras, `_`, 3 dígitos, `.`, 2 dígitos).
- Nome `modern`: `Nome do Jogo.iso`. Nome `legacy`: `SLUS_203.12.Nome do Jogo.iso`.
- Capas em `ART/`, nomeadas pelo Game ID (p.ex. `SLUS_203.12_COV.jpg`).

### Regras da API

- Serviços vivem em `app.state`, criados no `lifespan`; importar `app.main` não toca o disco.
- Erros de domínio viram status HTTP em `api/errors.py`. Não registrar handler para `ValueError`.
- Escritas com `Origin` de outro site são recusadas (403): o CORS não barra formulários.
- Uploads para a inbox passam por `inbox/.tmp/` e recusam (não reescrevem) nomes inválidos.
- `PATCH /api/settings` só altera `RUNTIME_FIELDS`, persistidos em
  `data/runtime_settings.json`, que **tem precedência** sobre o `.env`. Nenhum `SecretStr`
  sai em resposta. A troca de IP/porta do PS2 reconfigura a mesma instância do
  `Ps2FtpService` e responde 409 se houver operação em andamento.
- Eventos SSE: tipos `inbox`, `ps2` e `mx4sio`. Publicar só a partir do event loop.
- Com um cliente SSE conectado, o encerramento depende do encadeamento de sinais em
  `main.py`; com `uvicorn` pela linha de comando, `--timeout-graceful-shutdown` é a garantia extra.

### Regras do sync MX4SIO

- O cartão é montado **no computador**; o FTP continua sem acesso ao MX4SIO.
- Sem `.mx4sio-sync.json` (arquivo regular com um objeto JSON) na raiz, nada é escrito.
- Ordem: validar caminho e marcador → backup de `VMC/*.bin` em `backups/vmc/<id>/` → copiar.
- Delta: imagens por tamanho; ART/CFG por conteúdo. Nada é apagado do cartão.
- `mount_path` não pode conter nem estar em `PS2SMB`, `inbox`, `backups` ou na pasta do banco.

## Stack

- **Backend:** Python 3.12, FastAPI, Pydantic v2 (+ pydantic-settings), SQLite,
  watchdog, Pillow, lz4, httpx.
- **Frontend:** React + TypeScript + Vite + Tailwind.
- **Testes:** pytest + pytest-asyncio; `pycdlib` apenas para validar as fixtures.

Dependências entram em `backend/pyproject.toml` **e** `backend/requirements.txt`
(mantenha os dois em sincronia) na fase que passar a usá-las.

## Comandos

```powershell
# a partir de backend/
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt   # Linux/macOS: .venv/bin/python
.venv\Scripts\python -m pytest
# da raiz também funciona (pytest.ini): backend\.venv\Scripts\pytest.exe
.venv\Scripts\python -m uvicorn app.main:app --reload --port 8095
```

Ao subir com `uvicorn` pela linha de comando, host e porta vêm das flags
(`--host`, `--port`); `python -m app.main` usa `PS2HUB_WEB_HOST`/`PS2HUB_WEB_PORT`.

```powershell
# a partir de frontend/
npm install
npm run dev         # http://localhost:5173, com proxy de /api para 127.0.0.1:8095
npm run typecheck   # tsc --noEmit
npm run build       # gera frontend/dist
```

A API só registra o frontend se `frontend/dist/index.html` existir **ao iniciar**: depois
do primeiro build, reinicie o servidor. A porta 5173 é fixa porque só essa origem pode
escrever na API em desenvolvimento.

### Regras do frontend

- `src/api/types.ts` espelha os schemas do backend: mude os dois juntos.
- Os eventos SSE são nomeados (`inbox`, `ps2`, `mx4sio`): usar `addEventListener`, num
  único `EventSource` (`hooks/useEvents.tsx`).
- Capa, CFG e título chegam depois do evento `inbox` `done`: a biblioteca recarrega
  algumas vezes em seguida.
- Modo de compatibilidade N do OPL = bit `1 << (N-1)` de `$Compatibility`.
- `PATCH /api/settings` e `.cfg`: enviar só o que mudou.

## Docker

```powershell
docker compose up -d --build            # app e Samba
docker compose --profile udpbd up -d    # também o UDPBD (experimental)
```

- `docker/` e `*.sh` usam LF (`.gitattributes`); o checkout com CRLF quebra o `sh`.
- `environment` no compose sobrepõe o `.env` no que só vale fora do container (host,
  diretórios, MX4SIO).
- App e Samba gravam `data/PS2SMB` com o mesmo `PS2HUB_PUID`/`PS2HUB_PGID`.
- O `ps2-smb` monta só `./data/PS2SMB` e não usa `env_file`.
- Variáveis só do compose entram **comentadas** no `.env.example` (o teste exige que as
  ativas sejam exatamente os campos de `Settings`).
- `test_docker_stack.py` roda o `entrypoint.sh` do Samba com comandos simulados e um
  `uvicorn` real com o `frontend/dist` (é pulado sem o build).
- OPL oficial não suporta UDPBD.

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
