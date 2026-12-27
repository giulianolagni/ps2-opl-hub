# Changelog

O formato segue o [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e o projeto
adota o [Versionamento Semântico](https://semver.org/lang/pt-BR/).

## [Não lançado]

### Adicionado

- Workflow de CI no GitHub Actions com os testes do backend e o build do frontend.
- Este changelog.

## [1.0.0] - 2026-12-26

Primeira versão. Validada com testes automatizados, servidor FTP simulado e diretórios
temporários; ainda não testada em um PS2 real, cartão SD real ou containers em execução.

### Adicionado

- Configuração por variáveis `PS2HUB_*`, `/api/health` e fixtures ISO9660.
- Leitor ISO9660, conversão `.bin/.cue`, extração segura de `.zip`/`.7z`, ZSO, catálogo
  SQLite, processador e watcher da `inbox/`.
- Catálogo de metadados, scraper de capas em cascata, conversão para os slots do OPL e
  geração de `CFG/<GAME_ID>.cfg`.
- Cliente FTP para o wLaunchELF, backup e restauração de Memory Cards e atualização do
  OPL com rollback.
- API REST, eventos SSE e sincronização do cartão MX4SIO.
- Dashboard web em React, TypeScript, Vite e Tailwind.
- Docker Compose com Samba SMBv1 isolado, perfil opcional `udpbd`, varredura periódica da
  inbox, README e guia do PS2 na rede.
