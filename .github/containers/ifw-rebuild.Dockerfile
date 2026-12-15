FROM ubuntu:22.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential cmake ninja-build python3 perl pkg-config ca-certificates \
    libx11-xcb-dev libxcb1-dev libxcb-util-dev libxcb-cursor-dev libxcb-glx0-dev libxcb-icccm4-dev \
    libxcb-image0-dev libxcb-keysyms1-dev libxcb-randr0-dev libxcb-render-util0-dev \
    libxcb-shape0-dev libxcb-shm0-dev libxcb-sync-dev libxcb-xfixes0-dev libxcb-xkb-dev \
    libxkbcommon-x11-dev libxrender-dev libxi-dev libfontconfig1-dev libfreetype-dev \
    zlib1g-dev liblzma-dev libbz2-dev libssl-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /work
