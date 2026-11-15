#!/bin/sh
# よく使う実行ファイルをアイドルIOでページキャッシュへ載せる(常駐デーモンは使わない)
ionice -c 3 -n 7 nice -n 19 cat \
  /usr/local/bin/ollama \
  /usr/lib/ai-linux/ai_assistant/*.py \
  /usr/bin/ffmpeg \
  /usr/bin/xfce4-terminal \
  /usr/bin/thunar \
  >/dev/null 2>&1 || true
