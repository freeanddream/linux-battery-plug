# linux-battery-plug

BIOS나 EC 펌웨어에서 배터리 충전 제한(`charge_control_end_threshold`)을 지원하지 않는 리눅스 노트북(TongFang 등)을 위해, **Smart Life(Tuya) 스마트 플러그를 로컬 Wi-Fi로 자동 제어해 배터리 수명을 보호**하는 도구입니다.

> **English Summary:** Automatic battery charge-limit controller & system tray applet for Linux laptops that lack hardware/BIOS charge thresholds, using Smart Life (Tuya v3.1–3.5) smart plugs over local Wi-Fi with one-time QR setup (no Tuya developer account required).

## 주요 기능

- **완전 자동 충전 구간 제어**: 기본 **30% 이하에서 충전 시작(ON) / 85% 이상에서 충전 차단(OFF)** (`systemd --user` 2분 주기 점검)
- **별도 개발자 가입 없는 QR 연동**: `battery-plug setup` 실행 시 로컬 네트워크의 Smart Life 기기를 자동 검색하고, Smart Life 앱의 **QR 스캔 1회**로 `Local Key`와 기기 이름을 자동 확보
- **100% 로컬 LAN 직접 제어**: 설정 완료 후에는 클라우드 없이 로컬 Wi-Fi로 직접 제어 (Tuya v3.5 포함 지원)
- **IP 자동 복구**: 공유기 DHCP로 플러그 IP가 바뀌어도 같은 기기 ID로 자동 재탐색
- **외출 시 오작동 방지**: 홈 Wi-Fi SSID 제한 옵션으로 외부 네트워크에서는 자동 건너뜀
- **리눅스 민트(Cinnamon) 통합 시스템 트레이**:
  - 배터리 잔량 · 완충/방전 남은 시간 · 소비 전력(W) · 배터리 건강도(%) 표시
  - 플러그 수동 ON/OFF, **100% 완충 모드**(자동 차단 일시 중지), 충전 구간 프리셋 변경(`30~85%`, `40~80%`, `50~80%`, `20~90%`)

## 요구 사항

- Linux (Linux Mint / Ubuntu 등, `systemd --user`, `python3`, `curl`)
- Smart Life(Tuya) 호환 Wi-Fi 스마트 플러그 (노트북과 같은 Wi-Fi 연결)
- 트레이 앱 사용 시 GTK3 (`python3-gi`, Linux Mint/Ubuntu 데스크톱 기본 내장)

## 설치 방법

`sudo` 권한 없이 사용자 홈 디렉터리(`~/.local/`)에 깔끔하게 설치됩니다.

```bash
git clone https://github.com/freeanddream/linux-battery-plug.git
cd linux-battery-plug
chmod +x install.sh uninstall.sh
./install.sh
```

## 최초 설정 (1회)

```bash
battery-plug setup
```

1. 로컬 Wi-Fi의 Smart Life 기기가 자동 검색됩니다.
2. `1` (Smart Life 앱 QR 스캔)을 선택합니다.
3. 스마트폰 **Smart Life 앱 → 나(Me) → 설정 → 계정 및 보안 → 사용자 코드(User Code)**를 입력합니다.
4. 터미널에 표시되는 QR 코드를 Smart Life 앱 홈 우측 상단 `+ → 스캔`으로 승인합니다.
5. 앱에 등록된 기기 이름 목록에서 노트북 충전기가 꽂힌 플러그를 선택하면 연결 테스트 후 저장됩니다.

> 모든 인증 정보(`local_key`)는 로컬 파일 `~/.config/battery-plug/config.json`에 소유자 전용 권한(`chmod 600`)으로만 저장됩니다.

## CLI 명령어

```bash
battery-plug status           # 배터리 잔량, 자동화 상태, 플러그 ON/OFF 확인
battery-plug status --json    # JSON 형식 출력
battery-plug on               # 스마트 플러그 수동 켜기
battery-plug off              # 스마트 플러그 수동 끄기
battery-plug pause            # 자동 제어 일시 중지 (외출 전 100% 완충 시)
battery-plug resume           # 자동 제어 재개
battery-plug set-limits 40 80 # 충전 유지 구간 변경 (예: 40% ~ 80%)
battery-plug discover         # 로컬 Wi-Fi의 Smart Life 기기 검색
```

## Cinnamon 기본 배터리 애플릿과 통합 사용 팁

트레이 앱(`battery-plug-tray.py`)이 배터리 잔량과 남은 시간·전원 관리 설정 바로가기까지 표시하므로, 리눅스 민트(Cinnamon)에서 패널 우클릭 → **애플릿** → 기본 **전원 관리자(Power Manager)**를 제거하면 중복 없이 깔끔한 단일 배터리 아이콘으로 사용할 수 있습니다.

## 제거 방법

```bash
./uninstall.sh
```

## 라이선스

[MIT License](LICENSE)
