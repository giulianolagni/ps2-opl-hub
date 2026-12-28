# ps2-opl-hub

Gerencia uma biblioteca de PlayStation 2 pela rede, para OPL (Open PS2 Loader) e
wLaunchELF. Arquitetura, variáveis e estrutura de `data/` estão no `README.md`.

## O que ainda não foi validado

- Nada rodou em um PS2 ou cartão SD reais, só contra o FTP simulado e pastas temporárias.
- As imagens Docker nunca foram construídas (o computador de desenvolvimento não tem
  Docker). Os testes de Docker leem os arquivos ou simulam comandos: teste verde não prova
  que a imagem sobe, que o OPL negocia SMBv1 nem que o UDPBD funciona.
- A API não tem autenticação e o frontend não tem testes.
- `COV`, `COV2`, `BG` e `SCR` são JPEG, mas `ethGetImage` do OPL só abre `.png`: essas capas
  podem não aparecer pela rede, apesar de `has_cover=True`. Falta decidir se mudam para PNG.

## Comandos

```bash
bash scripts/check.sh       # tudo: dependências, build do frontend e pytest (Linux e Git Bash)
```

Um teste isolado, a partir da raiz (no Windows, `backend/.venv/Scripts/python`):

```bash
backend/.venv/bin/python -m pytest backend/tests/test_zso.py
```

- Não rode duas sessões de pytest em paralelo: `.pytest_tmp` é apagado a cada execução.
- O smoke test do servidor é pulado sem `frontend/dist`; por isso o `check.sh` faz o build antes.
- A API só registra o frontend se `frontend/dist/index.html` existir ao iniciar.
- Em desenvolvimento, só `http://localhost:5173` pode escrever na API; a porta do Vite é fixa.

Rodar o app com a configuração padrão processa a `data/inbox` real e **remove os
originais** depois de instalar. Para experimentar, aponte `PS2HUB_INBOX_DIR`, `PS2HUB_SMB_DIR`,
`PS2HUB_BACKUPS_DIR`, `PS2HUB_DATABASE_PATH`, `PS2HUB_ART_CACHE_DIR`,
`PS2HUB_METADATA_CACHE_DIR` e `PS2HUB_RUNTIME_SETTINGS_PATH` para uma pasta temporária, e
deixe `PS2HUB_PS2_IP` e `PS2HUB_MX4SIO_MOUNT_DIR` vazios. `data/` não tem cópia no git.

## Git e definição de pronto

Commits em branch de trabalho são livres. Push na `main` e merge ficam com o mantenedor,
que revisa pelo PR. Uma tarefa está pronta quando `scripts/check.sh` passa, o comportamento
novo tem teste e o PR diz o que não pôde ser validado (hardware, Docker).

## Regras de domínio

### Inbox e biblioteca

- A instalação é tudo ou nada e nunca sobrescreve: o original é apagado em seguida, então
  uma falha no meio perderia o jogo.
- Conteúdo inválido vai para `inbox/erro/`; falha do ambiente (`OSError`, SQLite) mantém o
  arquivo na inbox, porque o problema não é dele.
- O watcher também varre a pasta a cada 5 s: eventos de arquivo não atravessam bind mounts
  do Docker Desktop.
- Mídia: acima de 700 MiB é DVD; senão, `CD-XA001` no PVD indica CD. BIN de setores 2352 é
  sempre CD. O OPL procura cada tipo na sua pasta.
- Falha ao buscar capas não afeta a instalação, e o enriquecimento não sobrescreve artes
  existentes, que podem ter sido escolhidas pelo usuário.
- CFG: overrides > arquivo existente > catálogo. O modo N do OPL é o bit `1 << (N-1)` de
  `$Compatibility`; ZSO sempre liga o bit 1.

### FTP (`ps2ftpd` do wLaunchELF)

- O servidor aceita uma conexão por vez. Tudo passa pelo lock do `Ps2FtpClient`; sequências
  usam `client.session()`, que não é reentrante. O lock vive no processo: mantenha uma única
  instância do serviço e um único worker do `uvicorn`.
- `mx4sio`, `bdm` e `mass` são bloqueados porque o acesso pode derrubar o IOP do console.
  Todo caminho remoto passa por `validate_ps2_path`. Arquivos cujo nome só contém "mx4sio"
  (`mx4sio_bd.irx`) são permitidos.
- As respostas não são confiáveis: `CWD` dá 250 para pasta inexistente e um envio
  interrompido pode dar 226. Confira existência por `LIST` e verifique todo envio (tamanho;
  no OPL, também SHA-256 por releitura).
- Um backup só vale com `manifest.json`, gravado por último para denunciar cópias
  incompletas. A restauração exige `confirm=True` e não apaga o que não está no backup.

### MX4SIO

- O cartão é montado no computador, nunca acessado por FTP.
- Sem `.mx4sio-sync.json` na raiz, nada é escrito: é o que impede gravar no disco errado.
- Ordem: validar caminho e marcador, backup de `VMC/*.bin`, copiar. Nada é apagado do cartão.

### API e frontend

- Não registre handler para `ValueError`: ele esconderia bugs como erro do cliente. Só
  exceções do projeto viram status HTTP, em `api/errors.py`.
- Publique eventos SSE só a partir do event loop: `asyncio.Queue` não é segura entre threads.
- Escritas com `Origin` de outro site recebem 403, porque o CORS não barra formulários.
- `data/runtime_settings.json` tem precedência sobre o `.env`. Só `RUNTIME_FIELDS` entram
  ali; segredos usam `SecretStr` e não saem em logs nem respostas.
- `frontend/src/api/types.ts` espelha os schemas do backend: mude os dois juntos.
- Os eventos SSE são nomeados, então `onmessage` não os recebe: use `addEventListener`, no
  `EventSource` único de `hooks/useEvents.tsx`.
- Capa, CFG e título chegam depois do evento `inbox` `done`; por isso a biblioteca recarrega
  algumas vezes em seguida.
- Em `PATCH /api/settings` e `.cfg`, envie só o que mudou, para não fixar valores padrão.

### Docker

- SMBv1 é inseguro e só existe porque o OPL exige: fica no container `ps2-smb`, que monta
  apenas `data/PS2SMB`. Não o habilite no sistema hospedeiro nem o exponha à internet.
- App e Samba gravam `data/PS2SMB` com o mesmo `PS2HUB_PUID`/`PS2HUB_PGID`; senão, um não
  consegue alterar os arquivos do outro.
- O OPL oficial não suporta UDPBD; o perfil `udpbd` é experimental.

## Convenções

- Identificadores em inglês; documentação, comentários e docstrings em português.
- Caminhos vindos de fora (API, arquivos compactados, FTP, `SYSTEM.CNF`, `.cue`) não são
  confiáveis: resolva e exija `is_relative_to(base)` antes de tocar no disco. Nunca use
  `extractall()` sem validar cada membro, como em `core/archive.py`.
- Caminhos relativos da configuração são ancorados na raiz do repositório, para não
  dependerem de onde o processo foi iniciado.
- Use `encoding` explícito ao ler e gravar texto: o padrão do Windows não é UTF-8.
- Importar um módulo não cria pastas nem abre rede, para os testes não tocarem dados reais.
- Testes usam `tmp_path`, sem rede nem `.env`. Imagens de jogos têm direitos autorais e
  nunca são versionadas: gere-as com `tests/fixtures/iso_builder.py`.
- Dependência Python nova entra em `backend/pyproject.toml` e em `backend/requirements.txt`:
  o CI usa o primeiro e o Docker, o segundo.
- Variável `PS2HUB_*` nova também entra em `.env.example` (há teste). O Claude não tem acesso
  a arquivos `.env*`: informe a linha para o mantenedor incluir.
