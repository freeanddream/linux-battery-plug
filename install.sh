#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$HOME/.local/share/battery-plug"
VENV_DIR="$APP_DIR/venv"
BIN_DIR="$HOME/.local/bin"
SYSTEMD_DIR="$HOME/.config/systemd/user"
AUTOSTART_DIR="$HOME/.config/autostart"
APPS_DIR="$HOME/.local/share/applications"

echo "=== linux-battery-plug 설치 시작 ==="

mkdir -p "$APP_DIR" "$BIN_DIR" "$SYSTEMD_DIR" "$AUTOSTART_DIR" "$APPS_DIR"

# 1. Python 전용 가상환경 생성 (python3-venv 없이도 동작하도록 fallback 지원)
if [ ! -x "$VENV_DIR/bin/python" ]; then
    echo "[1/4] Python 가상환경 생성 중..."
    if ! python3 -m venv "$VENV_DIR" 2>/dev/null; then
        rm -rf "$VENV_DIR"
        python3 -m venv --without-pip "$VENV_DIR"
        TMP_PIP="$(mktemp /tmp/get-pip.XXXXXX.py)"
        curl -fsSL https://bootstrap.pypa.io/get-pip.py -o "$TMP_PIP"
        "$VENV_DIR/bin/python" "$TMP_PIP"
        rm -f "$TMP_PIP"
    fi
fi

echo "[2/4] 필수 패키지 설치 중 (tinytuya, tuya-device-sharing-sdk, qrcode)..."
"$VENV_DIR/bin/pip" install --quiet --upgrade tinytuya tuya-device-sharing-sdk qrcode

# 2. 스크립트 및 CLI 설치
echo "[3/4] 제어 스크립트 및 트레이 앱 설치 중..."
install -m 755 "$SCRIPT_DIR/controller.py" "$APP_DIR/controller.py"
install -m 755 "$SCRIPT_DIR/tray.py" "$BIN_DIR/battery-plug-tray.py"

cat > "$BIN_DIR/battery-plug" <<'EOF'
#!/usr/bin/env bash
exec "$HOME/.local/share/battery-plug/venv/bin/python" "$HOME/.local/share/battery-plug/controller.py" "$@"
EOF
chmod +x "$BIN_DIR/battery-plug"

# 3. systemd --user 타이머 등록
echo "[4/4] 백그라운드 타이머 및 자동 시작 바로가기 등록 중..."
install -m 644 "$SCRIPT_DIR/systemd/battery-plug.service" "$SYSTEMD_DIR/battery-plug.service"
install -m 644 "$SCRIPT_DIR/systemd/battery-plug.timer" "$SYSTEMD_DIR/battery-plug.timer"

cat > "$AUTOSTART_DIR/battery-plug-tray.desktop" <<EOF
[Desktop Entry]
Name=배터리 스마트 플러그 (트레이)
Comment=시스템 트레이에서 배터리 충전 상태와 스마트 플러그를 제어합니다
Exec=$BIN_DIR/battery-plug-tray.py
Icon=battery-good-charging-symbolic
Terminal=false
Type=Application
Categories=Utility;
X-GNOME-Autostart-enabled=true
EOF

cat > "$APPS_DIR/battery-plug-tray.desktop" <<EOF
[Desktop Entry]
Name=배터리 스마트 플러그 (트레이)
Comment=시스템 트레이에서 배터리 충전 상태와 스마트 플러그를 제어합니다
Exec=$BIN_DIR/battery-plug-tray.py
Icon=battery-good-charging-symbolic
Terminal=false
Type=Application
Categories=Utility;
EOF
chmod +x "$APPS_DIR/battery-plug-tray.desktop"

if command -v systemctl >/dev/null 2>&1; then
    systemctl --user daemon-reload || true
    systemctl --user enable --now battery-plug.timer || true
fi

echo ""
echo "=== 설치 완료 ==="
echo "1) 스마트 플러그 최초 연결 설정 (Smart Life 앱 QR 스캔):"
echo "   $BIN_DIR/battery-plug setup"
echo "2) 트레이 아이콘 바로 실행:"
echo "   $BIN_DIR/battery-plug-tray.py &"
echo ""
echo "※ ~/.local/bin 이 PATH에 포함되어 있지 않다면 ~/.bashrc 에 추가해 주세요."
