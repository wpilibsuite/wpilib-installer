# Build only: none of the SDK or compiler ships in the application.
FROM ubuntu:22.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && date -u +%Y%m%dT%H%M%SZ > /etc/wpilib-apt-date \
    && apt-get install -y --no-install-recommends ca-certificates curl git clang zlib1g-dev libssl3 python3 \
    && rm -rf /var/lib/apt/lists/*
RUN mkdir /dotnet && curl -fsSL https://builds.dotnet.microsoft.com/dotnet/Sdk/11.0.100/dotnet-sdk-11.0.100-linux-x64.tar.gz | tar -xz -C /dotnet
ENV PATH=/dotnet:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin DOTNET_ROOT=/dotnet DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1
WORKDIR /work
