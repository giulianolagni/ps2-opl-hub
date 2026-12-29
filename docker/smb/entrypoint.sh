#!/bin/sh
# Prepara o compartilhamento do OPL e inicia o smbd em primeiro plano.
set -eu

SHARE_DIR=/ps2smb
CONFIG=/etc/samba/smb.conf
SHARE_NAME="${PS2HUB_SMB_SHARE_NAME:-PS2SMB}"
# O Samba procura primeiro o nome em minúsculas: a conta é criada assim.
USERNAME="$(printf '%s' "${PS2HUB_SMB_USERNAME:-}" | tr '[:upper:]' '[:lower:]')"
PASSWORD="${PS2HUB_SMB_PASSWORD:-}"
PUID="${PS2HUB_PUID:-1000}"
PGID="${PS2HUB_PGID:-1000}"

fail() {
    echo "ps2-smb: $*" >&2
    exit 1
}

# Validação: estes valores entram no smb.conf e na criação de contas.
case "$SHARE_NAME" in
    *[!A-Za-z0-9_-]*) fail "PS2HUB_SMB_SHARE_NAME aceita apenas letras, números, _ e -" ;;
esac
case "$(printf '%s' "$SHARE_NAME" | tr '[:upper:]' '[:lower:]')" in
    global | homes | printers) fail "PS2HUB_SMB_SHARE_NAME usa um nome reservado do Samba" ;;
esac
for value in "$PUID" "$PGID"; do
    case "$value" in
        '' | *[!0-9]*) fail "PS2HUB_PUID e PS2HUB_PGID devem ser números" ;;
    esac
    [ "$value" -gt 0 ] || fail "PS2HUB_PUID e PS2HUB_PGID não podem ser 0 (root)"
done

if [ -n "$USERNAME" ]; then
    case "$USERNAME" in
        -* | *[!a-z0-9_-]*) fail "PS2HUB_SMB_USERNAME aceita apenas letras, números, _ e -" ;;
        *[!0-9]*) ;;
        *) fail "PS2HUB_SMB_USERNAME não pode ser só números" ;;
    esac
    [ "${#USERNAME}" -le 32 ] || fail "PS2HUB_SMB_USERNAME tem mais de 32 caracteres"
    # Nunca cai para guest quando um usuário foi pedido.
    [ -n "$PASSWORD" ] || fail "defina PS2HUB_SMB_PASSWORD para o usuário configurado"
    [ "$(printf '%s' "$PASSWORD" | wc -l)" -eq 0 ] || fail "PS2HUB_SMB_PASSWORD não pode ter quebra de linha"
    ACCOUNT="$USERNAME"
    GUEST_ACCOUNT=nobody
    MAP_TO_GUEST=Never
    GUEST_OK=no
    VALID_USERS="valid users = $USERNAME"
else
    [ -z "$PASSWORD" ] || fail "há senha sem usuário: defina PS2HUB_SMB_USERNAME ou apague a senha"
    # Guest tem escrita no share: só com opt-in explícito.
    [ "${SMB_ALLOW_GUEST:-}" = 1 ] ||
        fail "defina PS2HUB_SMB_USERNAME e PS2HUB_SMB_PASSWORD, ou SMB_ALLOW_GUEST=1 para liberar guest"
    ACCOUNT=ps2hub
    GUEST_ACCOUNT=ps2hub
    MAP_TO_GUEST='Bad User'
    GUEST_OK=yes
    VALID_USERS=''
fi

# Conta sem login com o mesmo UID/GID da aplicação. Um restart a reaproveita.
GROUP="$(getent group "$PGID" | cut -d: -f1)"
if [ -z "$GROUP" ]; then
    GROUP=ps2share
    addgroup -g "$PGID" "$GROUP"
fi
if getent passwd "$ACCOUNT" >/dev/null; then
    [ "$(id -u "$ACCOUNT")" = "$PUID" ] || fail "'$ACCOUNT' é um usuário reservado do sistema"
else
    ! getent passwd "$PUID" >/dev/null || fail "PS2HUB_PUID=$PUID já pertence a outro usuário"
    adduser -D -H -s /sbin/nologin -u "$PUID" -G "$GROUP" "$ACCOUNT"
fi

# Pastas padrão do OPL.
for name in CD DVD ART CFG VMC CHT THM APPS; do
    mkdir -p "$SHARE_DIR/$name"
done
# Em bind mounts do Windows o chown pode não ter efeito; isso não é um erro.
find "$SHARE_DIR" \( ! -user "$PUID" -o ! -group "$PGID" \) \
    -exec chown -h "$PUID:$PGID" {} + ||
    echo "ps2-smb: aviso: não foi possível ajustar a posse de parte do share" >&2
chmod u+rwx,g+rwx "$SHARE_DIR" "$SHARE_DIR"/CD "$SHARE_DIR"/DVD "$SHARE_DIR"/ART \
    "$SHARE_DIR"/CFG "$SHARE_DIR"/VMC "$SHARE_DIR"/CHT "$SHARE_DIR"/THM "$SHARE_DIR"/APPS ||
    echo "ps2-smb: aviso: não foi possível ajustar as permissões do share" >&2

sed -e "s|@SHARE_NAME@|$SHARE_NAME|g" \
    -e "s|@SHARE_USER@|$ACCOUNT|g" \
    -e "s|@SHARE_GROUP@|$GROUP|g" \
    -e "s|@GUEST_ACCOUNT@|$GUEST_ACCOUNT|g" \
    -e "s|@MAP_TO_GUEST@|$MAP_TO_GUEST|g" \
    -e "s|@GUEST_OK@|$GUEST_OK|g" \
    -e "s|@VALID_USERS@|$VALID_USERS|g" \
    "$CONFIG.template" >"$CONFIG"

if [ -n "$USERNAME" ]; then
    # A senha vai pela entrada padrão: nunca em argumentos, arquivos ou logs.
    printf '%s\n%s\n' "$PASSWORD" "$PASSWORD" | smbpasswd -c "$CONFIG" -s -a "$ACCOUNT" >/dev/null
    echo "ps2-smb: share [$SHARE_NAME] com acesso autenticado"
else
    echo "ps2-smb: share [$SHARE_NAME] com acesso guest (sem senha)"
fi
unset PASSWORD PS2HUB_SMB_PASSWORD

testparm -s "$CONFIG" >/dev/null || fail "smb.conf inválido"
exec smbd --foreground --no-process-group --debug-stdout --configfile="$CONFIG"
