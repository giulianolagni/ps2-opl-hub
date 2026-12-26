# Resumo de Entrega — `ps2-opl-hub` v1.0.0

Entrega completa das **Fases 0 a 6**, orquestrada com QA independente em todas as etapas e 1 commit limpo por fase.

---

## 1. Arquitetura Final

```text
                 ┌──────────────┐   HTTP    ┌────────────────────────┐
  Navegador ───► │  Dashboard   │ ────────► │  API FastAPI + SQLite  │  serviço ps2-opl-hub (porta 8095)
                 │ (React/Vite) │ ◄── SSE ─ │  InboxWatcher + Art/CFG│
                 └──────────────┘           └───┬──────────┬─────────┘
                     data/inbox ────────────────┘          │ grava
                                                           ▼
                                                     data/PS2SMB
                                                           │ somente este volume (rede isolada)
                                             ┌─────────────▼─────────┐
  PS2 (OPL) ◄──────── SMBv1 ─────────────────┤ Samba isolado         │  serviço ps2-smb (porta 445/custom)
                                             └───────────────────────┘
  PS2 (wLaunchELF) ◄──── FTP (1 conexão) ──── API (backups mc0/mc1 + update OPNPS2LD.ELF / conf_opl.cfg)
  Cartão SD (MX4SIO) montado no host ◄──── API (trava .mx4sio-sync.json + backup VMC + sync delta)
  Loader UDPBD ◄──── UDP 48573 ──── imagem exFAT :ro                 serviço ps2-udpbd (perfil opcional)
```

### Componentes Principais
- **Motor de Ingestão (`backend/app/core/`, `backend/app/services/inbox_processor.py`, `watcher.py`):**
  - Parser ISO9660 puro sem montar imagem (`.iso` e leitura aleatória direta de `.zso`), extração de `SYSTEM.CNF` (`Game ID`, `VMODE`, `VER`), detecção `CD`/`DVD` e nomenclatura OPL `modern` / `legacy`.
  - Extração segura `.zip`/`.7z` com proteção contra zip-slip, symlinks e zip bomb.
  - Conversor `.bin/.cue` (`MODE1/2352`, `MODE2/2352`, `MODE1/2048`) → `.iso` em streaming com validação contra path traversal no `.cue`.
  - Compressor/descompressor `.zso` (formato ZISO/LZ4 compatível com OPL) com validação de cabeçalho e round-trip validado.
  - Watcher `watchdog` + varredura periódica de 5s (compatibilidade com Docker Desktop no Windows), debounce de estabilidade e quarentena em `data/inbox/erro/`.
- **Pipeline de Metadados, `ART/` e `CFG/` (`backend/app/art/`, `services/art_service.py`):**
  - Catálogo local embarcado + sobreposição em `data/cache/metadata/`.
  - Scraper assíncrono em cascata: cache local → OPL Art / PS2 Covers / Libretro → fallback opcional SteamGridDB / IGDB (sem chave paga obrigatória).
  - Processador Pillow nas 6 especificações oficiais do OPL (`_COV` 140x200 JPG, `_COV2` 242x344 JPG, `_BG` 640x480 JPG, `_ICO` 64x64 PNG RGBA, `_LGO` 300x125 PNG RGBA, `_SCR` 250x188 JPG) + upload manual.
  - Parser/gerador `CFG/<GAME_ID>.cfg` com `$Compatibility=1` automático (OR bitwise) para jogos `.zso`.
- **Módulo PS2 Rede via FTP (`backend/app/ps2/`, `services/ps2_ftp_service.py`):**
  - Cliente FTP dedicado ao `ps2ftpd` do wLaunchELF: **conexão única serializada via `asyncio.Lock`**, apenas `LIST`/`NLST` (sem `MLSD`), retry/reconexão limpa, bloqueio explícito de `mx4sio`, `bdm` e `mass` (proteção contra queda do IOP).
  - Backup versionado de `mc0:/` e `mc1:/` com manifesto SHA-256 + restauração exigindo `confirm=True`.
  - Update de `OPNPS2LD.ELF` (validação `\x7fELF`) e `conf_opl.cfg` com backup prévio, verificação pós-envio por SHA-256 e **rollback automático** em caso de falha.
- **API REST, SSE e MX4SIO Sync (`backend/app/api/`, `services/mx4sio_sync.py`, `services/events.py`):**
  - Endpoints completos `/api/health`, `/api/games`, `/api/art`, `/api/inbox`, `/api/ps2/ftp/*`, `/api/mx4sio/*`, `/api/settings` (nunca expõe `SecretStr` + card `opl_network_card`) e `/api/events` (SSE).
  - Proteção anti-CSRF em requisições de escrita cross-origin e bloqueio de caminhos UNC no Windows.
  - `Mx4sioSyncService`: exige `.mx4sio-sync.json` válido na raiz do cartão, faz backup prévio de `VMC/*.bin` com SHA-256 e executa sync incremental (delta).
- **Dashboard Web (`frontend/`):**
  - React 19 + TypeScript strict + Vite 8 + Tailwind CSS 4 (tema dark, PT-BR) com as 5 abas: **Biblioteca**, **Inbox & Fila**, **PS2 Rede**, **MX4SIO Sync** e **Configurações**, servido diretamente pelo FastAPI a partir de `frontend/dist`.
- **Docker & Documentação:**
  - `Dockerfile` multi-stage (`node:22-alpine` → `python:3.12-slim`), `docker-compose.yml` (`ps2-opl-hub`, `ps2-smb` isolado em SMBv1 e perfil opcional `udpbd`), `README.md` e `docs/GUIA_PS2_REDE.md`.

---

## 2. Validações Executadas (Exit Code `0`)

| Validação | Comando | Resultado |
| :--- | :--- | :--- |
| TypeScript check | `cd frontend && npx tsc --noEmit` | **Exit 0** (0 erros) |
| Build produção frontend | `cd frontend && npm run build` | **Exit 0** (`dist/index.html`, CSS 29.91 kB, JS 277.00 kB em 869ms) |
| Suíte `pytest` completa | `backend\.venv\Scripts\pytest.exe` (core/API/frontend + `test_docker_stack.py`) | **597 passed, 1 skipped, 0 failed** |
| Smoke test HTTP real | `test_smoke_real_server` (Uvicorn real servindo `frontend/dist`, `/`, `/api/health`, `/api/settings`) | **Passed** |
| Validação `docker-compose.yml`, `Dockerfile`, `smb.conf.template` e `entrypoint.sh` | `backend\.venv\Scripts\pytest.exe backend/tests/test_docker_stack.py -v` | **30/30 passed** em 4.15s |

> **Nota sobre o 1 teste `skipped`:** teste de criação de symlink em disco no Windows (requer privilégio de administrador/Developer Mode).

---

## 3. Comandos de Subida

### Com Docker Compose (recomendado em host com Docker ≥ 2.24)
```bash
cp .env.example .env
# Ajuste PS2HUB_SMB_ADVERTISE_HOST (IP do PC na LAN), PS2HUB_PS2_IP e credenciais SMB
# No Windows, se a porta 445 estiver ocupada, use PS2HUB_SMB_PORT=1445
docker compose up -d --build
```
- **Dashboard Web:** `http://localhost:8095`
- **Perfil opcional UDPBD:** `docker compose --profile udpbd up -d --build`

### Local sem Docker (Python 3.12 + Node 22)
```powershell
cd frontend
npm ci
npm run build

cd ..\backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m app.main
```

---

## 4. Pendências Conhecidas e Itens Não Validados Neste Ambiente

1. **Docker CLI ausente neste host Windows:** o binário `docker` e o WSL não estavam instalados nesta máquina. Foram validados estaticamente o YAML/schema do `docker-compose.yml`, a sintaxe `sh -n` dos 3 `entrypoint.sh`, a lógica do `docker/smb/entrypoint.sh` com stubs em `sh`, o download de wheels Linux Python 3.12, o `npm ci` limpo e o smoke test HTTP real com Uvicorn + `frontend/dist`. **Pendente executar em um host com Docker:** `docker compose config`, `docker compose up -d --build` e teste de conexão real do `smbd` SMBv1.
2. **Hardware real (PS2 + cartão SD MX4SIO):** todos os fluxos de ISO/ZSO, FTP (`wLaunchELF`/`ps2ftpd`) e MX4SIO foram testados contra fixtures ISO9660 sintéticas, servidor FTP mock simulando o `ps2ftpd` e diretórios temporários — ainda não validados em console físico.
3. **Formato JPEG vs PNG de capas no OPL via SMB (`ETH`):** conforme especificado, `_COV`, `_COV2`, `_BG` e `_SCR` são salvos em JPEG e `_ICO`/`_LGO` em PNG. Em compilações recentes do OPL `master`, o carregador ETH pode procurar apenas `.png`. Caso sua versão do OPL não exiba as capas JPEG pela rede, basta ajustar a tabela `SLOTS` em `backend/app/art/image_processor.py` para `"PNG"`.
4. **Testes automatizados do frontend:** o frontend foi validado com `tsc --noEmit`, `vite build` e smoke test de servidor real, mas não possui suíte Vitest/Playwright versionada.

---

## 5. Consolidado de Telemetria (`TELEMETRIA.md`)

| Fase | Esforço | Turnos | Duração | Cache Read (Sonnet) | Output (Sonnet) | Custo Total (USD) | Commit |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| Fase 0 — Fundação e Fixtures | `high` | 25 | 330.9s | 613.504 | 31.101 | $1.2220 | `chore(fase-0): bootstrap do projeto e fixtures iso9660` |
| Fase 1 — Motor ISO9660 e Watcher | `high` | 21 | 785.6s | 1.796.804 | 88.150 | $2.7501 | `feat(fase-1): motor iso9660, conversao e watcher inbox` |
| Fase 2 — Artes OPL e Gerador CFG | `medium` | 18 | 706.7s | 1.528.342 | 49.047 | $3.1348 | `feat(fase-2): pipeline de artes opl e gerador de cfg` |
| Fase 3 — Cliente FTP e Backups MC/OPL | `high` | 30 | 909.6s | 1.607.455 | 83.931 | $2.5950 | `feat(fase-3): cliente ftp wlaunchelf, backup mc e update opl` |
| Fase 4 — API FastAPI, SSE e MX4SIO | `medium` | 17 | 738.3s | 1.347.439 | 59.703 | $2.7798 | `feat(fase-4): api fastapi, eventos sse e sync seguro mx4sio` |
| Fase 5 — Dashboard Web React + Tailwind | `medium` | 36 | 827.2s | 3.108.548 | 58.763 | $2.9552 | `feat(fase-5): dashboard web completo` |
| Fase 6 — Docker SMBv1, Docs e Entrega | `high` | 34 | 872.8s | 2.782.078 | 67.884 | $3.1516 | `chore(fase-6): stack docker smbv1, docs e entrega v1.0.0` |
| **Total** | — | **181** | **5.171.1s** | **12.784.170** | **438.579** | **$18.5886** | **7 commits** |

Detalhamento completo por modelo (`sonnet`, `opus`, `haiku`) e IDs de sessão disponível em [`TELEMETRIA.md`](TELEMETRIA.md).
