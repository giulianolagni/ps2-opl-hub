# ps2-opl-hub

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/giulianochiochetta)

Gerenciador de PlayStation 2 pela rede, para [OPL (Open PS2 Loader)](https://github.com/ps2homebrew/Open-PS2-Loader)
e [wLaunchELF](https://github.com/ps2homebrew/wLaunchELF): você coloca a imagem do jogo em uma
pasta, ele organiza a biblioteca, compartilha por SMBv1 isolado e cuida de capas,
configurações, backups e do cartão MX4SIO.

> **Versão 1.0.0.** Testada com testes automatizados, um servidor FTP simulado e
> diretórios temporários. **Ainda não foi testada em um PS2 real, em um cartão SD real
> nem com os containers Docker em execução.** Faça backup antes de usar com dados que
> você não queira perder.

## Arquitetura

```
                 ┌──────────────┐   HTTP    ┌────────────────────────┐
  Navegador ───► │  Dashboard   │ ────────► │  API (FastAPI)         │  serviço ps2-opl-hub
                 └──────────────┘           │  SQLite (catálogo)     │
                                            └───┬──────────┬─────────┘
                     data/inbox ────────────────┘          │ grava
                                                           ▼
                                                     data/PS2SMB
                                                           │ somente este diretório
                                             ┌─────────────▼─────────┐
  PS2 (OPL) ◄──────── SMBv1 ─────────────────┤ Samba isolado         │  serviço ps2-smb
                                             └───────────────────────┘
  PS2 (wLaunchELF) ◄──── FTP ──── API
  Cartão SD (MX4SIO) montado no computador ◄──── API
  Loader com UDPBD ◄──── UDP 48573 ──── imagem exFAT               serviço ps2-udpbd (opcional)
```

## Funcionalidades

- **Inbox sem trabalho manual:** `.iso`, `.zso`, `.bin/.cue`, `.zip` e `.7z` são
  validados (ISO9660 e Game ID), convertidos se preciso, nomeados e movidos para `CD/`
  ou `DVD/`. Compressão ZSO opcional.
- **SMBv1 isolado:** o protocolo inseguro que o OPL exige roda só em um container, que
  enxerga apenas `data/PS2SMB`.
- **ART e CFG automáticos:** capas buscadas em várias fontes e `CFG/<GAME_ID>.cfg`
  gerado a partir do catálogo.
- **FTP com o wLaunchELF:** backup e restauração de Memory Cards e atualização do OPL
  com backup prévio e rollback.
- **MX4SIO Sync:** copia jogos para o cartão SD montado no computador, com backup dos
  Memory Cards virtuais.
- **Dashboard web:** Biblioteca, Inbox & Fila, PS2 Rede, MX4SIO Sync e Configurações.

## Subindo com Docker Compose

Requer Docker com Compose 2.24 ou mais novo.

```bash
cp .env.example .env          # PowerShell: Copy-Item .env.example .env
# edite o .env (veja abaixo)
docker compose up -d --build
```

Antes de subir, ajuste no `.env`:

1. `PS2HUB_SMB_ADVERTISE_HOST`: o IP **do computador** na rede local. Sem isso o
   dashboard mostra um endereço interno do container, que o PS2 não alcança.
2. `PS2HUB_SMB_PORT`: **no Windows a porta 445 costuma estar ocupada** pelo próprio
   sistema e o serviço `ps2-smb` não sobe. Use, por exemplo, `1445` e configure a mesma
   porta no OPL.
3. `PS2HUB_SMB_USERNAME` e `PS2HUB_SMB_PASSWORD`: vazios liberam acesso guest a
   qualquer aparelho da rede.
4. `PS2HUB_PS2_IP`: o IP do console, para as funções de FTP.
5. No Linux, se o seu usuário não for o 1000, defina `PS2HUB_PUID` e `PS2HUB_PGID`.
   O container passa a posse dos arquivos de `./data` para esse usuário.

Depois abra `http://localhost:8095` (ou `http://<IP-DO-PC>:8095` de outro aparelho) e
libere as portas web e SMB no firewall para a rede local.

```bash
docker compose ps             # estado e healthchecks
docker compose logs -f
docker compose down
```

Depois de mudar o `.env`, rode `docker compose up -d` de novo.

### Diferenças ao rodar no Docker

- Share, porta e usuário SMB são alterados no `.env`. A aba **Configurações** muda o que
  o dashboard mostra, mas não reconfigura o Samba. O que foi salvo ali fica em
  `data/runtime_settings.json` e **tem precedência** sobre o `.env`.
- Os diretórios de dados são sempre `./data`; as variáveis de caminho do `.env` são
  ignoradas.
- No Docker Desktop (Windows/macOS), prefira enviar imagens pelo dashboard. Uma cópia
  grande feita direto em `data/inbox` pode parecer terminada antes da hora; se for
  copiar, copie para outra pasta do mesmo disco e depois **mova** para a inbox.
- O MX4SIO precisa de um volume extra: veja o [guia](docs/GUIA_PS2_REDE.md#5-mx4sio-sync).

## Executando sem Docker

Requer Python 3.12 e Node 22 (ou 20.19+). O servidor SMB **não** é iniciado: compartilhe
`data/PS2SMB` com um servidor SMBv1 isolado.

```powershell
# 1. Dashboard (antes de iniciar o backend)
cd frontend
npm ci
npm run build

# 2. Backend
cd ..\backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt   # Linux/macOS: .venv/bin/python
.venv\Scripts\python -m app.main
```

Abra `http://127.0.0.1:8095`. Para desenvolvimento:

```powershell
# em backend/
.venv\Scripts\python -m uvicorn app.main:app --reload --port 8095
# em frontend/ (http://localhost:5173, com proxy de /api para a porta 8095)
npm run dev
```

Testes: `backend\.venv\Scripts\pytest.exe`, a partir da raiz.

## Variáveis de ambiente

Todas são opcionais e documentadas em [`.env.example`](.env.example).

| Variável | Padrão | Uso |
|---|---|---|
| `PS2HUB_WEB_HOST` | `127.0.0.1` | Endereço da API (no Compose é sempre `0.0.0.0`) |
| `PS2HUB_WEB_PORT` | `8095` | Porta da API e do dashboard |
| `PS2HUB_INBOX_DIR` | `data/inbox` | Entrada de imagens |
| `PS2HUB_SMB_DIR` | `data/PS2SMB` | Biblioteca compartilhada com o OPL |
| `PS2HUB_BACKUPS_DIR` | `data/backups` | Backups |
| `PS2HUB_DATABASE_PATH` | `data/ps2hub.db` | Catálogo SQLite |
| `PS2HUB_ART_CACHE_DIR` | `data/cache/art` | Cache de capas |
| `PS2HUB_METADATA_CACHE_DIR` | `data/cache/metadata` | Índices JSON extras do catálogo |
| `PS2HUB_RUNTIME_SETTINGS_PATH` | `data/runtime_settings.json` | Ajustes feitos pela interface |
| `PS2HUB_INBOX_STABILITY_SECONDS` | `5` | Tempo sem mudanças para processar um arquivo |
| `PS2HUB_ARCHIVE_MAX_EXTRACTED_BYTES` | 10 GiB | Limite extraído de `.zip`/`.7z` |
| `PS2HUB_UPLOAD_MAX_BYTES` | 10 GiB | Limite de envio pela interface |
| `PS2HUB_MX4SIO_MOUNT_DIR` | vazio | Onde o cartão SD está montado |
| `PS2HUB_SMB_SHARE_NAME` | `PS2SMB` | Nome do share |
| `PS2HUB_SMB_PORT` | `445` | Porta SMB publicada |
| `PS2HUB_SMB_USERNAME` | vazio | Vazio = guest |
| `PS2HUB_SMB_PASSWORD` | vazio | Obrigatória se houver usuário |
| `PS2HUB_SMB_ADVERTISE_HOST` | detectado | IP mostrado para configurar o OPL |
| `PS2HUB_PS2_IP` | vazio | IP do console; vazio desativa o FTP |
| `PS2HUB_PS2_FTP_PORT` | `21` | Porta FTP do console |
| `PS2HUB_PS2_FTP_USERNAME` | vazio | Vazio = anônimo |
| `PS2HUB_PS2_FTP_PASSWORD` | vazio | Senha FTP |
| `PS2HUB_PS2_OPL_ELF_PATH` | `/mc/0/BOOT/OPNPS2LD.ELF` | Onde está o OPL no console |
| `PS2HUB_PS2_OPL_CFG_PATH` | `/mc/0/OPL/conf_opl.cfg` | Configuração do OPL |
| `PS2HUB_FTP_CONNECT_TIMEOUT_SECONDS` | `10` | Timeout de conexão FTP |
| `PS2HUB_FTP_TRANSFER_TIMEOUT_SECONDS` | `120` | Timeout de transferência FTP |
| `PS2HUB_HTTP_TIMEOUT_SECONDS` | `15` | Timeout das fontes de capas |
| `PS2HUB_NAMING_FORMAT` | `modern` | `modern` ou `legacy` |
| `PS2HUB_ZSO_AUTO_COMPRESS` | `false` | Comprimir para ZSO |
| `PS2HUB_STEAMGRIDDB_API_KEY` | vazio | Fonte extra de capas |
| `PS2HUB_IGDB_CLIENT_ID` | vazio | IGDB (credencial da Twitch) |
| `PS2HUB_IGDB_CLIENT_SECRET` | vazio | IGDB (credencial da Twitch) |

Somente para o Docker Compose:

| Variável | Padrão | Uso |
|---|---|---|
| `PS2HUB_PUID` / `PS2HUB_PGID` | `1000` | Dono dos arquivos em `./data` |
| `PS2HUB_UDPBD_IMAGE` | `./data/udpbd/ps2games.img` | Imagem do perfil `udpbd` |

## Estrutura de dados

Criada automaticamente. `data/` fica fora do git.

```
data/
├── inbox/              entrada; .tmp/ (trabalho) e erro/ (rejeitados)
├── PS2SMB/             a única pasta compartilhada com o PS2
│   ├── CD/   DVD/      imagens
│   ├── ART/  CFG/      capas e configurações por jogo
│   ├── VMC/            Memory Cards virtuais
│   └── CHT/  THM/  APPS/
├── backups/
│   ├── mc/<slot>/<id>/ Memory Cards físicos (mc0, mc1)
│   ├── opl/<id>/       OPL e conf_opl.cfg anteriores a cada atualização
│   └── vmc/<id>/       VMC/*.bin copiados antes de cada sync do MX4SIO
├── cache/              capas e metadados
├── ps2hub.db           catálogo
└── runtime_settings.json
```

## Segurança

- **A API não tem autenticação.** No Compose a porta web só é publicada em `127.0.0.1`.
  Para acesso por LAN ou Tailscale, defina no `.env` `APP_BIND` (ex.: `0.0.0.0`) e
  `ALLOWED_HOSTS` (nomes e IPs usados no navegador, separados por vírgula): quem alcançar a
  porta pode usar tudo, inclusive restaurar um Memory Card.
- **O SMB também fica em `127.0.0.1`.** Para o PS2 acessar, defina `SMB_BIND`. Usuário e
  senha são obrigatórios; para guest (sem senha), defina `SMB_ALLOW_GUEST=1`.
- **SMBv1 é inseguro.** Fica isolado no container `ps2-smb`, em rede própria, montando
  apenas `data/PS2SMB`. **Nunca exponha à internet** (nada de redirecionar portas no
  roteador) e não habilite SMBv1 no sistema do computador.
- **UDPBD não tem autenticação**: quem estiver na rede pode ler a imagem.
- **MX4SIO é bloqueado via FTP**, porque o acesso pode travar o IOP do console.
- **Trava do cartão:** sem o arquivo `.mx4sio-sync.json` na raiz, nada é escrito.
- **Anti zip-slip:** cada item de um `.zip`/`.7z` é validado, links são recusados e o
  total extraído é limitado.
- **Anti CSRF:** escritas vindas de outra origem recebem 403.
- Segredos só vêm do `.env` e não aparecem em respostas da API.

## Limitações conhecidas

- As capas `COV`, `COV2`, `BG` e `SCR` são gravadas em JPEG. Pelo código atual do OPL, o
  modo ETH só abre `.png`, então **essas capas podem não aparecer pela rede**, mesmo
  marcadas como presentes no dashboard.
- O OPL oficial não suporta UDPBD (veja o [guia](docs/GUIA_PS2_REDE.md#4-perfil-opcional-udpbd)).
- O frontend não tem testes automatizados.

## Documentação

- [Guia do PS2 na rede](docs/GUIA_PS2_REDE.md): OPL, wLaunchELF, backups, UDPBD e MX4SIO.
- [Changelog](CHANGELOG.md): mudanças por versão.
