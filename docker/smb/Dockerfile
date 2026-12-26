# Servidor SMBv1 isolado para o OPL. Só este container fala SMBv1.
FROM alpine:3.21
# Sem o OpenRC, ninguém cria os diretórios de execução do Samba do Alpine
# (piddir, lockdir e private): sem eles o testparm e o smbd falham.
RUN apk add --no-cache samba-server samba-common-tools \
    && mkdir -p /run/samba /var/cache/samba /var/lib/samba/private /var/log/samba
COPY smb.conf.template /etc/samba/smb.conf.template
COPY entrypoint.sh /usr/local/bin/ps2-smb-entrypoint
EXPOSE 445
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD netstat -ltn | grep -q ':445 ' || exit 1
ENTRYPOINT ["sh", "/usr/local/bin/ps2-smb-entrypoint"]
