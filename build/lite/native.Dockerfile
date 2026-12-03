FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential pkg-config git ca-certificates python3 python3-pyatspi \
    python3-dbus at-spi2-core libgtk-3-dev libwebkit2gtk-4.1-dev \
    xvfb xauth dbus-x11 fonts-dejavu-core fonts-noto-cjk xdg-utils x11-utils \
    openbox xdotool && rm -rf /var/lib/apt/lists/*
ARG FIXTURE_UID=1000
RUN useradd --create-home --uid "$FIXTURE_UID" tester
USER tester
WORKDIR /workspace/magpie-lite
