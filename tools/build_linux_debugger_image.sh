#!/usr/bin/env bash
# Reproduce the build environment used for the locked v2027-1-gdb2 payload.
# Preserve the upstream recipe in the corresponding-source archive. Only the
# Ubuntu package origin is fixed here, before its first apt-get invocation.
set -euo pipefail
context=$(mktemp -d)
trap 'rm -rf "$context"' EXIT
cp /etc/ssl/certs/ca-certificates.crt "$context/"
recipe=packaging/toolchains/linux-gdb/Dockerfile
{
    sed -n '1,/^FROM /p' "$recipe"
    cat <<'SNAPSHOT'
COPY ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
RUN sed -i -E 's#http://(archive|security)[.]ubuntu[.]com/ubuntu/? #https://snapshot.ubuntu.com/ubuntu/20261129T020000Z/ #g' /etc/apt/sources.list
SNAPSHOT
    sed '1,/^FROM /d' "$recipe"
} > "$context/Dockerfile"
docker build -t "${1:-wpilib-gdb-builder:22.04}" "$context"
