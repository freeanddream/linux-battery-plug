#!/usr/bin/env bash
set -euo pipefail

echo "=== linux-battery-plug 제거 중 ==="

if command -v systemctl >/dev/null 2>&1; then
    systemctl --user disable --now battery-plug.timer 2>/dev/null || true
    systemctl --user stop battery-plug.service battery-plug-tray.service 2>/dev/null || true
fi
pkill -f "battery-plug-tray.py" 2>/dev/null || true

rm -f "$HOME/.local/bin/battery-plug"
rm -f "$HOME/.local/bin/battery-plug-tray.py"
rm -f "$HOME/.config/systemd/user/battery-plug.service"
rm -f "$HOME/.config/systemd/user/battery-plug.timer"
rm -f "$HOME/.config/autostart/battery-plug-tray.desktop"
rm -f "$HOME/.local/share/applications/battery-plug-tray.desktop"
rm -rf "$HOME/.local/share/battery-plug"

if command -v systemctl >/dev/null 2>&1; then
    systemctl --user daemon-reload 2>/dev/null || true
fi

echo "프로그램 파일 제거 완료."
echo "설정 파일(~/.config/battery-plug)은 유지되었습니다. 완전 삭제하려면 직접 지워주세요:"
echo "  rm -rf ~/.config/battery-plug"
