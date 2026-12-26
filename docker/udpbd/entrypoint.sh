#!/bin/sh
# Serve /image.img como dispositivo de blocos UDPBD (porta 48573/udp).
set -eu

IMAGE=/image.img

fail() {
    echo "ps2-udpbd: $*" >&2
    exit 1
}

# Se o caminho não existe no computador, o Docker pode criar uma pasta no lugar.
[ -f "$IMAGE" ] || fail "imagem não encontrada: confira PS2HUB_UDPBD_IMAGE"
[ -r "$IMAGE" ] || fail "sem permissão de leitura na imagem (o servidor roda como nobody)"
[ -s "$IMAGE" ] || fail "a imagem está vazia"

echo "ps2-udpbd: imagem montada somente leitura; o que o PS2 gravar será descartado"
exec udpbd-server "$IMAGE"
