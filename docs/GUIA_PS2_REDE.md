# Guia do PS2 na rede

Os nomes de menu abaixo estão em inglês, como aparecem no OPL e no wLaunchELF. Foram
conferidos no código-fonte dos projetos, não em um console: podem variar entre versões.

Nos exemplos, troque `<IP-DO-PC>`, `<IP-DO-PS2>`, `<MASCARA>` e `<GATEWAY>` pelos
valores da sua rede.

## Antes de começar

- PS2 e computador na mesma rede local, de preferência por cabo.
- Hub no ar (`docker compose up -d --build`, veja o [README](../README.md)).
- IPs fixos ou reservados no roteador, para não precisar reconfigurar.
- No firewall do computador, libere na rede local a porta web e a porta SMB.

A aba **PS2 Rede** do dashboard tem o card **Dados para digitar no OPL**, com botões para
copiar cada valor (a senha não é exibida).

## 1. OPL: Network Settings

### Ligar a rede

No menu principal, abra **Settings** e ajuste **ETH Start Mode** para `Auto` (inicia com o
OPL) ou `Manual` (inicia ao entrar na lista ETH). Confirme com **OK**.

### Configurar a conexão

No menu principal, abra **Network Settings** e marque **Advanced Options** para poder
editar a porta.

Seção **PS2**:

| Campo | Valor |
|---|---|
| IP Address Type | `Static` (ou `DHCP`, se o roteador distribui os IPs) |
| IP Address | `<IP-DO-PS2>` |
| Mask | `<MASCARA>` |
| Gateway | `<GATEWAY>` |
| DNS Server | o mesmo do gateway serve |

Com `DHCP`, os quatro campos de endereço são preenchidos automaticamente.

Seção **SMB Server**:

| Campo | Valor |
|---|---|
| Address Type | `IP` (o padrão é NetBIOS: troque) |
| Address | `<IP-DO-PC>` |
| Port | `445`, ou o valor de `PS2HUB_SMB_PORT` se você mudou |
| Share | `PS2SMB`, ou o valor de `PS2HUB_SMB_SHARE_NAME` |
| User | o valor de `PS2HUB_SMB_USERNAME`; no acesso guest, `GUEST` |
| Password | o valor de `PS2HUB_SMB_PASSWORD`; no acesso guest, vazio |

Saia com **OK** (ou **Reconnect**), volte ao menu principal e escolha **Save Changes**.
Sem salvar, a configuração se perde ao desligar.

Abra a lista de jogos **ETH**. Os jogos de `CD/` e `DVD/` devem aparecer.

### Se não conectar

| Mensagem do OPL | O que conferir |
|---|---|
| `No network connection` | cabo, adaptador de rede e roteador |
| `Cannot connect to SMB server` | IP, porta, firewall e `docker compose ps` |
| `Cannot log into SMB server` | usuário e senha; prefira senha de até 14 caracteres |
| `Cannot open SMB share` | nome do share |
| Lista vazia | imagens em `CD/` ou `DVD/`; veja a aba **Inbox & Fila** |

Os logs do servidor saem em `docker compose logs -f ps2-smb`.

## 2. wLaunchELF: PS2Net (FTP)

O FTP é usado para backup de Memory Cards e atualização do OPL. O OPL e o wLaunchELF não
rodam ao mesmo tempo: para usar o FTP, o console precisa estar no wLaunchELF.

### Configurar o IPCONFIG.DAT

O wLaunchELF lê o endereço do console do arquivo `IPCONFIG.DAT`. Ele procura primeiro na
pasta de onde o próprio wLaunchELF foi iniciado e só depois em `mc0:/SYS-CONF/` e
`mc1:/SYS-CONF/`: se houver um `IPCONFIG.DAT` antigo junto do ELF, é ele que vale.
O caminho usual é `mc0:/SYS-CONF/IPCONFIG.DAT`, um arquivo de texto com uma linha,
separada por espaços:

```
<IP-DO-PS2> <MASCARA> <GATEWAY>
```

Você pode criar o arquivo com o editor de texto do wLaunchELF, ou usar a tela de
configuração dele, em **Network Settings**, e salvar.

### Iniciar o servidor

1. No wLaunchELF, abra `MISC` e escolha **PS2Net**.
2. Aguarde `Loading NetFS and FTP Server Modules...`.
3. A tela mostra `Net Config:` seguido do IP, da máscara e do gateway. Confira o IP.
4. Deixe o console nessa tela enquanto usa o dashboard.

### Conferir no dashboard

1. Em **Configurações** (ou em `PS2HUB_PS2_IP` no `.env`), informe `<IP-DO-PS2>`. A porta
   padrão é `21`.
2. Em **PS2 Rede**, clique em **Atualizar** no card **Console (wLaunchELF / FTP)**.
3. O estado deve ser **Online**.

O login padrão é anônimo. Se aparecer `530 Login incorrect`, tente `ps2dev` como usuário
e senha (`PS2HUB_PS2_FTP_USERNAME` e `PS2HUB_PS2_FTP_PASSWORD`).

O servidor FTP do console aceita **uma conexão por vez**: feche outros clientes FTP.

## 3. Memory Cards e atualização do OPL

### Backup

1. Com o PS2Net ativo, abra **PS2 Rede**.
2. Clique em **Backup mc0:/** ou **Backup mc1:/**.
3. Espere terminar, sem desligar o console. O backup vai para
   `data/backups/mc/<slot>/<id>/` e só é considerado válido com o `manifest.json`.

Faça um backup antes de qualquer restauração ou atualização.

### Restauração

1. Na tabela de backups, clique em **Restaurar** e confirme.
2. Os arquivos do backup **sobrescrevem** os saves do mesmo slot. O que existe no cartão e
   não está no backup não é apagado.
3. Os arquivos são conferidos antes do envio, e cada envio é verificado.

### Atualizar o OPNPS2LD.ELF

1. Confira `PS2HUB_PS2_OPL_ELF_PATH`: tem que ser o caminho do OPL que o seu console
   realmente inicia (padrão `/mc/0/BOOT/OPNPS2LD.ELF`).
2. Em **Atualização do OPL**, clique em **Enviar OPNPS2LD.ELF** e confirme.
3. O arquivo atual é salvo em `data/backups/opl/<id>/`, o novo é enviado e relido para
   conferir o SHA-256. Se falhar, o anterior é restaurado.

Se aparecer **o rollback falhou**, não desligue o console: confira o arquivo no
wLaunchELF e use a cópia em `data/backups/opl/`.

### Editar o conf_opl.cfg

1. Clique em **Carregar conf_opl.cfg** (caminho em `PS2HUB_PS2_OPL_CFG_PATH`).
2. Edite e clique em **Gravar no PS2**. Há o mesmo backup prévio e rollback.

## 4. Perfil opcional UDPBD

**Experimental e não testado.** Leia antes de tentar:

- **O OPL oficial não suporta UDPBD.** No PS2 é preciso um loader que suporte, como o
  [Neutrino](https://github.com/rickgaiser/neutrino) (`-bsd=udpbd`) ou uma compilação não
  oficial. Siga a documentação do loader escolhido para os passos no console; o protocolo
  precisa ser compatível com o do `udpbd-server`.
- O servidor apresenta a imagem como um disco, **somente leitura**. Gravações do PS2 (como
  saves em VMC) são descartadas **sem avisar o console**. Não use para saves.
- Os jogos da imagem são independentes da biblioteca SMB: a inbox não copia nada para ela.

O fluxo SMB continua funcionando do mesmo jeito, com o perfil ligado ou não.

### Criar a imagem exFAT

No Linux (pacote `exfatprogs`), ajustando o tamanho:

```bash
mkdir -p data/udpbd
truncate -s 8G data/udpbd/ps2games.img
mkfs.exfat data/udpbd/ps2games.img
sudo mount -o loop data/udpbd/ps2games.img /mnt
sudo mkdir /mnt/CD /mnt/DVD
sudo cp "data/PS2SMB/DVD/Nome do Jogo.iso" /mnt/DVD/
sudo umount /mnt
```

No Windows: em **Gerenciamento de Disco**, crie um VHD de **tamanho fixo**, inicialize como
MBR, crie um volume exFAT, copie os jogos, desanexe o VHD e aponte
`PS2HUB_UDPBD_IMAGE` para o arquivo.

### Subir o servidor

```bash
docker compose --profile udpbd up -d --build
docker compose --profile udpbd logs -f ps2-udpbd
```

A imagem precisa ser legível por todos (o servidor roda como `nobody`).

O console procura o servidor por **broadcast**, que normalmente **não atravessa** a porta
publicada por uma rede bridge do Docker. Se o loader não encontrar o servidor:

- **Linux:** rode o container na rede do computador:

  ```bash
  docker build -t ps2-udpbd docker/udpbd
  docker run --rm --network host -v "$PWD/data/udpbd/ps2games.img:/image.img:ro" ps2-udpbd
  ```

- **Windows/macOS:** o Docker Desktop não repassa o broadcast. Execute o
  [udpbd-server](https://github.com/israpps/udpbd-server) direto no computador.

Libere a porta `48573/udp` no firewall apenas para a rede local.

Para parar só este serviço: `docker compose --profile udpbd stop ps2-udpbd`.

## 5. MX4SIO Sync

O cartão SD é conectado **ao computador**, sincronizado, e só depois volta para o PS2.

### Preparar o cartão

1. Formate em **exFAT** (FAT32 não aceita arquivos de 4 GiB ou mais).
2. Crie na raiz o arquivo `.mx4sio-sync.json` com um objeto JSON:

```powershell
# PowerShell (troque E: pela letra do cartão)
Set-Content -Path E:\.mx4sio-sync.json -Value '{}' -Encoding ascii
```

```bash
# Linux/macOS
echo '{}' > /media/ps2sd/.mx4sio-sync.json
```

Sem esse arquivo, o hub **não escreve nada**. Ele evita que um disco errado seja alterado.

### Sincronizar

1. Em **Configurações** (ou em `PS2HUB_MX4SIO_MOUNT_DIR`), informe o caminho do cartão.
2. Abra **MX4SIO Sync**, confira o cartão, escolha os jogos e sincronize.
3. Antes de copiar, todos os `VMC/*.bin` do cartão são salvos em `data/backups/vmc/<id>/`.
4. São copiadas as imagens, as capas e os CFG dos jogos escolhidos. Nada é apagado.
5. **Ejete o cartão com segurança** antes de removê-lo.

### Com o Docker Compose

O container não enxerga o cartão. Crie um `docker-compose.override.yml` na raiz (não o
versione), com o caminho do seu cartão à esquerda:

```yaml
services:
  ps2-opl-hub:
    environment:
      PS2HUB_MX4SIO_MOUNT_DIR: /mnt/ps2sd
    volumes:
      - "E:/:/mnt/ps2sd"
```

Recrie com `docker compose up -d`, e de novo ao trocar o cartão. No Linux, monte o cartão
com o mesmo UID de `PS2HUB_PUID`. No Docker Desktop, o compartilhamento de unidades
removíveis pode não funcionar; nesse caso, rode o hub sem Docker para sincronizar.

### Por que nunca acessar o MX4SIO por FTP

O driver do MX4SIO divide o barramento do Memory Card, e acessá-lo pelo servidor FTP do
wLaunchELF pode travar o **IOP**, o processador de entrada e saída do PS2, com risco de
corromper dados no cartão. Por isso o hub recusa caminhos de MX4SIO, `bdm` e `mass` via
FTP. Não faça isso também com outros clientes FTP.
