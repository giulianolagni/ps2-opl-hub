# syntax=docker/dockerfile:1
# Servidor UDPBD (opcional e experimental), compilado de uma revisão fixa de
# https://github.com/israpps/udpbd-server, o código de Rick Gaiser. O repositório
# não declara licença: os fontes são baixados no build, e não versionados aqui.
FROM debian:trixie-slim AS build
RUN apt-get update \
    && apt-get install -y --no-install-recommends g++ libc6-dev \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
ADD --checksum=sha256:1d0b25257682539b8c28e8494d9fc5a7a5a8b282e6c699f6ed66bba264b4b4fa \
    https://raw.githubusercontent.com/israpps/udpbd-server/63e0eac77687c6f8085fb337af554440f2e1d2b4/main.cpp main.cpp
ADD --checksum=sha256:05accfbb1e41e6f1652f3731255688daa927c6e231b417b84e1d0cd6720fc883 \
    https://raw.githubusercontent.com/israpps/udpbd-server/63e0eac77687c6f8085fb337af554440f2e1d2b4/udpbd.h udpbd.h
RUN g++ -O2 -o udpbd-server main.cpp

FROM debian:trixie-slim
COPY --from=build /src/udpbd-server /usr/local/bin/udpbd-server
COPY entrypoint.sh /usr/local/bin/udpbd-entrypoint
EXPOSE 48573/udp
USER 65534:65534
ENTRYPOINT ["sh", "/usr/local/bin/udpbd-entrypoint"]
