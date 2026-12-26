# Servidor UDPBD (opcional e experimental)

Serve uma imagem exFAT como disco pela rede (porta `48573/udp`), com o
[udpbd-server](https://github.com/israpps/udpbd-server) compilado de uma revisão fixa.
**Não foi testado.** Não interfere no fluxo SMB.

```bash
docker compose --profile udpbd up -d --build
```

- A imagem vem de `PS2HUB_UDPBD_IMAGE` (padrão `./data/udpbd/ps2games.img`), precisa
  existir e ser legível por todos (o servidor roda como `nobody`).
- Somente leitura: o que o PS2 gravar é descartado sem aviso.
- A descoberta usa broadcast, que normalmente não atravessa a rede bridge do Docker.
- O OPL oficial não suporta UDPBD: é preciso outro loader.
- Sem autenticação: use apenas na rede local.

Como criar a imagem e o que fazer se o console não encontrar o servidor:
[guia do PS2 na rede](../../docs/GUIA_PS2_REDE.md#4-perfil-opcional-udpbd).
