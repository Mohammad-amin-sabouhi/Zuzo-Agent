#!/usr/bin/env bash
# Zuzo installer for Linux servers.
# Usage: bash install.sh   or   curl -fsSL https://raw.githubusercontent.com/Mohammad-amin-sabouhi/Zuzo-Agent/main/install.sh | bash
set -euo pipefail

REPO="${ZUZO_REPO:-https://github.com/Mohammad-amin-sabouhi/Zuzo-Agent.git}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}" 2>/dev/null || echo .)" && pwd)"

if [ -d "$SCRIPT_DIR/src/zuzo" ]; then
  DIR="$SCRIPT_DIR"
else
  DIR="${ZUZO_DIR:-$HOME/.zuzo-agent}"
  if ! command -v git >/dev/null 2>&1; then
    echo "❌ git لازم است. نصب: apt install -y git" >&2
    exit 1
  fi
  if [ -d "$DIR/.git" ]; then
    echo "🔄 بروزرسانی سورس موجود در $DIR ..."
    git -C "$DIR" pull --ff-only || true
  else
    echo "📥 دریافت Zuzo از گیت‌هاب ..."
    git clone --depth 1 "$REPO" "$DIR"
  fi
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "❌ Python 3.10 یا بالاتر لازم است." >&2
  exit 1
fi
PY_OK="$(python3 -c 'import sys; print(1 if sys.version_info >= (3,10) else 0)')"
if [ "$PY_OK" != "1" ]; then
  echo "❌ نسخه Python باید 3.10 یا بالاتر باشد." >&2
  exit 1
fi

chmod +x "$DIR/zuzo" "$DIR/install.sh" 2>/dev/null || true
BIN_DIR="${ZUZO_BIN_DIR:-$HOME/.local/bin}"
mkdir -p "$BIN_DIR"
ln -sf "$DIR/zuzo" "$BIN_DIR/zuzo"

PROFILE=""
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *)
    for rc in "$HOME/.bashrc" "$HOME/.zshrc"; do
      if [ -f "$rc" ] && ! grep -qs "$BIN_DIR" "$rc"; then
        echo "export PATH=\"$BIN_DIR:\$PATH\"" >> "$rc"
      fi
    done
    PROFILE="export PATH=\"$BIN_DIR:\$PATH\""
    ;;
esac

echo ""
echo "🦊 Zuzo نصب شد: $DIR"
[ -n "$PROFILE" ] && echo "   برای دسترسی از همه‌جا: $PROFILE (یا ترمینال را دوباره باز کن)"
echo ""
echo "شروع سریع:"
echo "  zuzo                # چت در ترمینال"
echo "  zuzo serve          # اجرای بات‌های تلگرام و بله"
echo "  zuzo login telegram # اتصال بات تلگرام"
echo "  zuzo login bale     # اتصال بات بله"
echo "  zuzo help           # راهنما"
echo ""
