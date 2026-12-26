#!/bin/sh
# Ajusta a posse de /app/data e executa a aplicação sem privilégios de root.
set -eu

PUID="${PS2HUB_PUID:-1000}"
PGID="${PS2HUB_PGID:-1000}"
DATA_DIR=/app/data

fail() {
    echo "ps2-opl-hub: $*" >&2
    exit 1
}

# Container iniciado com `user:`: não há o que ajustar.
[ "$(id -u)" = "0" ] || exec "$@"

for value in "$PUID" "$PGID"; do
    case "$value" in
        '' | *[!0-9]*) fail "PS2HUB_PUID e PS2HUB_PGID devem ser números" ;;
    esac
    [ "$value" -gt 0 ] || fail "PS2HUB_PUID e PS2HUB_PGID não podem ser 0 (root)"
done

mkdir -p "$DATA_DIR"
# Só o que está com outro dono. O find não segue links, e o chown -h também não.
find "$DATA_DIR" \( ! -user "$PUID" -o ! -group "$PGID" \) \
    -exec chown -h "$PUID:$PGID" {} + ||
    echo "ps2-opl-hub: aviso: não foi possível ajustar a posse de parte de $DATA_DIR" >&2

exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups -- "$@"
