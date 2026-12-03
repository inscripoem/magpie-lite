#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
cc -std=c11 -fPIC -shared -O2 -Wall -Wextra -Werror $(pkg-config --cflags libcurl) \
  "$here/providers.c" -o "$here/libproviders.so" $(pkg-config --libs libcurl) \
  -l:libtcl8.6.so -l:libjson-c.so.5
