#!/usr/bin/env python3
"""노트북 배터리 잔량 기반 Smart Life (Tuya) 스마트 플러그 자동 제어 도구."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import qrcode
import tinytuya
from tuya_sharing import LoginControl, Manager

CONFIG_DIR = Path.home() / ".config" / "battery-plug"
CONFIG_PATH = CONFIG_DIR / "config.json"
CACHE_DIR = Path.home() / ".cache"
ALERT_STATE_PATH = CACHE_DIR / "battery-plug-last-alert"

# Home Assistant 공식 Tuya Device Sharing QR 로그인 상수
TUYA_CLIENT_ID = "HA_3y9q4ak7g4ephrvke"
TUYA_SCHEMA = "haauthorize"

DEFAULT_CONFIG: dict[str, Any] = {
    "provider": "tuya",
    "name": "",
    "device_id": "",
    "ip": "",
    "local_key": "",
    "version": 3.5,
    "dps_switch": 1,
    "low_threshold": 30,
    "high_threshold": 85,
    "home_ssid": "",
    "notify": True,
    "enabled": True,
}


def find_battery_dir() -> Path:
    ps_dir = Path("/sys/class/power_supply")
    for name in ("BAT0", "BAT1"):
        p = ps_dir / name
        if p.exists():
            return p
    for p in sorted(ps_dir.glob("BAT*")):
        if p.exists():
            return p
    raise FileNotFoundError("배터리 장치(/sys/class/power_supply/BAT*)를 찾을 수 없습니다.")


def read_battery_info() -> dict[str, Any]:
    bat_dir = find_battery_dir()
    capacity = int((bat_dir / "capacity").read_text().strip())
    status = (bat_dir / "status").read_text().strip()

    ac_online: bool | None = None
    ps_dir = Path("/sys/class/power_supply")
    for ac_name in ("AC0", "AC", "ADP0", "ADP1"):
        online_file = ps_dir / ac_name / "online"
        if online_file.exists():
            ac_online = online_file.read_text().strip() == "1"
            break
    if ac_online is None:
        ac_online = status in ("Charging", "Full", "Not charging")

    return {
        "battery": bat_dir.name,
        "capacity": capacity,
        "status": status,
        "ac_online": ac_online,
    }


def get_current_ssid() -> str:
    for cmd in (["iwgetid", "-r"], ["nmcli", "-t", "-f", "active,ssid", "dev", "wifi"]):
        try:
            out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, text=True, timeout=3).strip()
            if cmd[0] == "iwgetid":
                if out:
                    return out
            else:
                for line in out.splitlines():
                    if line.startswith("yes:"):
                        return line.split(":", 1)[1].strip()
        except Exception:
            continue
    return ""


def send_notification(title: str, body: str, urgency: str = "normal") -> None:
    try:
        subprocess.run(
            ["notify-send", "-u", urgency, "-a", "battery-plug", title, body],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except Exception:
        pass


def should_send_error_alert(cooldown_sec: int = 900) -> bool:
    now = time.time()
    try:
        if ALERT_STATE_PATH.exists():
            last = float(ALERT_STATE_PATH.read_text().strip())
            if now - last < cooldown_sec:
                return False
    except Exception:
        pass
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        ALERT_STATE_PATH.write_text(str(now))
    except Exception:
        pass
    return True


def load_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        return dict(DEFAULT_CONFIG)
    data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    merged = dict(DEFAULT_CONFIG)
    merged.update(data)
    return merged


def save_config(cfg: dict[str, Any]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(CONFIG_DIR, 0o700)
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(CONFIG_PATH, 0o600)


def scan_tuya_devices(maxretry: int = 15) -> list[dict[str, Any]]:
    raw = tinytuya.deviceScan(verbose=False, maxretry=maxretry)
    results: list[dict[str, Any]] = []
    for ip, info in sorted(raw.items()):
        gw_id = info.get("gwId") or info.get("id") or ""
        ver_str = str(info.get("version") or "3.3")
        try:
            ver = float(ver_str)
        except ValueError:
            ver = 3.3
        results.append(
            {
                "ip": ip,
                "device_id": gw_id,
                "version": ver,
                "product_key": info.get("productKey") or "",
            }
        )
    return results


def make_tuya_outlet(cfg: dict[str, Any], ip_override: str | None = None) -> tinytuya.OutletDevice:
    dev_id = (cfg.get("device_id") or "").strip()
    ip = (ip_override or cfg.get("ip") or "").strip()
    local_key = (cfg.get("local_key") or "").strip()
    version = float(cfg.get("version") or 3.3)
    if not (dev_id and ip and local_key):
        raise ValueError("Smart Life 플러그 설정이 완료되지 않았습니다. 'battery-plug setup'을 먼저 실행하세요.")
    dev = tinytuya.OutletDevice(dev_id=dev_id, address=ip, local_key=local_key, version=version)
    dev.set_socketTimeout(5)
    dev.set_socketRetryLimit(2)
    return dev


def query_tuya_status(cfg: dict[str, Any], auto_rediscover: bool = True) -> tuple[tinytuya.OutletDevice, dict[str, Any]]:
    dev = make_tuya_outlet(cfg)
    resp = dev.status()
    if isinstance(resp, dict) and "dps" in resp:
        return dev, resp

    if auto_rediscover:
        # DHCP로 IP가 바뀐 경우 같은 device_id를 재탐색
        scanned = scan_tuya_devices(maxretry=6)
        for item in scanned:
            if item["device_id"] == cfg.get("device_id") and item["ip"] != cfg.get("ip"):
                new_ip = item["ip"]
                dev = make_tuya_outlet(cfg, ip_override=new_ip)
                resp2 = dev.status()
                if isinstance(resp2, dict) and "dps" in resp2:
                    cfg["ip"] = new_ip
                    cfg["version"] = item["version"]
                    save_config(cfg)
                    return dev, resp2

    err = resp.get("Error") if isinstance(resp, dict) else str(resp)
    raise RuntimeError(f"Smart Life 플러그({cfg.get('ip')}) 응답 실패: {err}")


def get_switch_state(dps: dict[str, Any], switch_id: int) -> bool:
    key = str(switch_id)
    if key in dps:
        return bool(dps[key])
    # 일부 기기는 스위치 DPS가 1 외의 bool 키일 수 있음
    for k, v in dps.items():
        if isinstance(v, bool):
            return v
    raise KeyError(f"스위치 상태(DPS {switch_id})를 찾을 수 없습니다: {dps}")


def cmd_check(cfg: dict[str, Any], verbose: bool = False) -> int:
    if not (cfg.get("device_id") and cfg.get("ip") and cfg.get("local_key")):
        if verbose:
            print("설정이 완료되지 않았습니다. 'battery-plug setup'을 실행해 주세요.")
        return 0
    if not cfg.get("enabled", True):
        if verbose:
            print("자동 제어가 일시 중지 상태입니다. ('battery-plug resume'으로 재개)")
        return 0

    home_ssid = (cfg.get("home_ssid") or "").strip()
    if home_ssid:
        current_ssid = get_current_ssid()
        if current_ssid and current_ssid != home_ssid:
            if verbose:
                print(f"현재 Wi-Fi({current_ssid})가 홈 Wi-Fi({home_ssid})와 달라 건너뜁니다.")
            return 0

    bat = read_battery_info()
    cap = bat["capacity"]
    ac_online = bat["ac_online"]
    low = int(cfg.get("low_threshold", 30))
    high = int(cfg.get("high_threshold", 85))
    notify = bool(cfg.get("notify", True))
    switch_id = int(cfg.get("dps_switch", 1))

    action: str | None = None
    if cap >= high and ac_online:
        action = "off"
    elif cap <= low and not ac_online:
        action = "on"

    if action is None:
        if verbose:
            print(
                f"배터리 {cap}% ({bat['status']}, AC={'연결' if ac_online else '분리'}) "
                f"- 유지 구간({low}%~{high}%), 동작 없음"
            )
        return 0

    alias = cfg.get("name") or cfg.get("ip")
    try:
        dev, resp = query_tuya_status(cfg)
        is_on = get_switch_state(resp["dps"], switch_id)

        if action == "off":
            if is_on:
                res = dev.turn_off(switch=switch_id)
                if isinstance(res, dict) and "Error" in res:
                    raise RuntimeError(res["Error"])
                msg = f"배터리 {cap}% (상한 {high}% 도달) → '{alias}' 플러그를 껐습니다."
                print(msg)
                if notify:
                    send_notification("충전 차단 완료", msg)
            elif verbose:
                print(f"배터리 {cap}% - 플러그가 이미 꺼져 있습니다.")
        else:
            if not is_on:
                res = dev.turn_on(switch=switch_id)
                if isinstance(res, dict) and "Error" in res:
                    raise RuntimeError(res["Error"])
                msg = f"배터리 {cap}% (하한 {low}% 도달) → '{alias}' 플러그를 켰습니다."
                print(msg)
                if notify:
                    send_notification("충전 시작", msg)
            elif verbose:
                print(f"배터리 {cap}% - 플러그가 이미 켜져 있습니다.")
        return 0
    except Exception as e:
        err_msg = f"Smart Life 플러그({cfg.get('ip')}) 제어 실패: {e}"
        print(err_msg, file=sys.stderr)
        if action == "on" and notify and should_send_error_alert():
            send_notification(
                "배터리 충전 시작 실패",
                f"배터리 {cap}% 이하이지만 스마트 플러그에 연결할 수 없습니다.\n어댑터 상태를 확인해 주세요.",
                urgency="critical",
            )
        return 1


def cmd_power(cfg: dict[str, Any], turn_on: bool) -> int:
    switch_id = int(cfg.get("dps_switch", 1))
    alias = cfg.get("name") or cfg.get("ip")
    try:
        dev, _ = query_tuya_status(cfg)
        res = dev.turn_on(switch=switch_id) if turn_on else dev.turn_off(switch=switch_id)
        if isinstance(res, dict) and "Error" in res:
            raise RuntimeError(res["Error"])
        state_str = "켰습니다" if turn_on else "껐습니다"
        print(f"'{alias}' ({cfg['ip']}, 스위치 {switch_id}) 플러그를 {state_str}.")
        return 0
    except Exception as e:
        print(f"플러그 제어 실패: {e}", file=sys.stderr)
        return 1


def cmd_status(cfg: dict[str, Any], as_json: bool = False) -> int:
    bat = read_battery_info()
    ssid = get_current_ssid()
    home_ssid = (cfg.get("home_ssid") or "").strip()
    outside_home = bool(home_ssid and ssid and ssid != home_ssid)

    configured = bool(cfg.get("device_id") and cfg.get("ip") and cfg.get("local_key"))
    switch_id = int(cfg.get("dps_switch", 1))
    alias = cfg.get("name") or cfg.get("device_id") or ""

    plug_info: dict[str, Any] = {
        "configured": configured,
        "name": alias,
        "ip": cfg.get("ip", ""),
        "version": cfg.get("version", 3.5),
        "dps_switch": switch_id,
        "is_on": None,
        "error": None,
        "outside_home_wifi": outside_home,
    }

    exit_code = 0
    if configured and not outside_home:
        try:
            _, resp = query_tuya_status(cfg)
            plug_info["is_on"] = get_switch_state(resp["dps"], switch_id)
            plug_info["ip"] = cfg.get("ip", "")
        except Exception as e:
            plug_info["error"] = str(e)
            exit_code = 1

    if as_json:
        payload = {
            "battery": bat,
            "ssid": ssid,
            "enabled": bool(cfg.get("enabled", True)),
            "low_threshold": int(cfg.get("low_threshold", 30)),
            "high_threshold": int(cfg.get("high_threshold", 85)),
            "home_ssid": home_ssid,
            "plug": plug_info,
        }
        print(json.dumps(payload, ensure_ascii=False))
        return 0

    print(f"[배터리] {bat['battery']}: {bat['capacity']}% ({bat['status']}, AC={'연결' if bat['ac_online'] else '분리'})")
    print(f"[Wi-Fi]  현재 SSID: {ssid or '(확인 불가/유선)'}")
    print(
        f"[자동화] 상태: {'활성' if cfg.get('enabled', True) else '일시 중지'} | "
        f"충전 구간: {cfg.get('low_threshold', 30)}% ~ {cfg.get('high_threshold', 85)}% | "
        f"홈 SSID 제한: {home_ssid or '없음'}"
    )

    if not configured:
        print("[플러그] 미설정 ('battery-plug setup'으로 Smart Life 플러그를 연결해 주세요)")
        return 0
    if outside_home:
        print(f"[플러그] {alias} — 외부 Wi-Fi({ssid}) 연결 중이라 건너뜀")
        return 0
    if plug_info["error"]:
        print(f"[플러그] 연결 실패 ({cfg.get('ip')}): {plug_info['error']}")
        return exit_code

    print(
        f"[플러그] {alias} ({plug_info['ip']}, v{plug_info['version']}, 스위치 {switch_id}): "
        f"{'ON (켜짐)' if plug_info['is_on'] else 'OFF (꺼짐)'}"
    )
    return 0


def fetch_devices_via_qr() -> dict[str, dict[str, str]]:
    print("\n--- Smart Life 앱 QR 로그인으로 Local Key 자동 가져오기 ---")
    print("1. 스마트폰에서 Smart Life 앱 실행")
    print("2. 우측 하단 '나(Me)' → 우측 상단 톱니바퀴(설정) → '계정 및 보안'")
    print("3. '사용자 코드(User Code)' 확인 후 아래에 입력\n")

    user_code = input("Smart Life 사용자 코드(User Code): ").strip()
    if not user_code:
        raise ValueError("사용자 코드가 입력되지 않았습니다.")

    login_ctrl = LoginControl()
    qr_resp = login_ctrl.qr_code(TUYA_CLIENT_ID, TUYA_SCHEMA, user_code)
    if not qr_resp.get("success"):
        raise RuntimeError(f"QR 코드 발급 실패: {qr_resp}")

    qr_token = qr_resp["result"]["qrcode"]
    qr_url = f"tuyaSmart--qrLogin?token={qr_token}"

    qr = qrcode.QRCode(border=1)
    qr.add_data(qr_url)
    qr.make(fit=True)
    print("\nSmart Life 앱 홈 우측 상단 '+' → '스캔'으로 아래 QR 코드를 스캔한 뒤 로그인을 승인해 주세요:\n")
    qr.print_ascii(invert=True)
    print("\n승인 대기 중 (최대 2분)...", flush=True)

    deadline = time.time() + 120
    token_info: dict[str, Any] | None = None
    while time.time() < deadline:
        ok, ret = login_ctrl.login_result(qr_token, TUYA_CLIENT_ID, user_code)
        if ok:
            token_info = ret
            break
        time.sleep(2)

    if not token_info:
        raise TimeoutError("QR 로그인 승인 시간이 초과되었습니다. 다시 시도해 주세요.")

    print("QR 로그인 승인 완료! 기기 목록과 Local Key를 가져오는 중...")
    manager = Manager(
        TUYA_CLIENT_ID,
        user_code,
        token_info["terminal_id"],
        token_info["endpoint"],
        token_response=token_info,
    )
    manager.update_device_cache()

    devices: dict[str, dict[str, str]] = {}
    for dev_id, dev in manager.device_map.items():
        devices[dev_id] = {
            "id": dev_id,
            "name": getattr(dev, "name", "") or dev_id,
            "local_key": getattr(dev, "local_key", "") or "",
            "product_name": getattr(dev, "product_name", "") or "",
        }
    return devices


def cmd_setup() -> int:
    cfg = load_config()
    print("=== 배터리 연동 Smart Life (Tuya) 스마트 플러그 설정 ===\n")

    print("1단계: 로컬 Wi-Fi에서 Smart Life 기기 자동 검색 중 (약 15초)...")
    scanned = scan_tuya_devices(maxretry=15)
    scanned_by_id = {item["device_id"]: item for item in scanned if item.get("device_id")}

    if scanned:
        print(f"\n로컬 네트워크에서 발견된 Smart Life 기기 ({len(scanned)}개):")
        for idx, item in enumerate(scanned, 1):
            print(f"  {idx}. IP: {item['ip']}  |  ID: {item['device_id']}  |  버전: v{item['version']}")
    else:
        print("\n로컬 네트워크에서 자동 검색된 기기가 없습니다.")

    print("\n2단계: Local Key 및 기기 이름 가져오기")
    print("  1. Smart Life 앱 QR 스캔으로 자동 가져오기 (추천 — 기기 이름으로 선택 가능, 별도 가입 불필요)")
    print("  2. 이미 알고 있는 Local Key 직접 입력")
    mode = input("선택 [기본: 1]: ").strip() or "1"

    selected: dict[str, Any] = {}
    name = cfg.get("name", "")
    local_key = cfg.get("local_key", "")

    if mode == "1":
        try:
            cloud_devs = fetch_devices_via_qr()
        except Exception as e:
            print(f"\nQR 로그인 오류: {e}")
            return 1

        if not cloud_devs:
            print("Smart Life 계정에서 등록된 기기를 찾지 못했습니다.")
            return 1

        # 로컬에서 발견된 기기를 우선 표시하고 이름과 매칭
        candidates: list[dict[str, Any]] = []
        for dev_id, cdev in cloud_devs.items():
            loc = scanned_by_id.get(dev_id)
            candidates.append(
                {
                    "device_id": dev_id,
                    "name": cdev["name"],
                    "local_key": cdev["local_key"],
                    "ip": loc["ip"] if loc else "",
                    "version": loc["version"] if loc else float(cfg.get("version", 3.5)),
                    "found_local": loc is not None,
                }
            )
        candidates.sort(key=lambda x: (not x["found_local"], x["name"]))

        print(f"\n계정의 Smart Life 기기 목록 ({len(candidates)}개):")
        for idx, item in enumerate(candidates, 1):
            loc_str = f"IP: {item['ip']} (v{item['version']})" if item["found_local"] else "로컬 미발견"
            print(f"  {idx}. {item['name']}  |  {loc_str}  |  ID: {item['device_id']}")

        choice = input("\n노트북 충전기가 꽂힌 플러그 번호 선택 [기본: 1]: ").strip()
        idx = int(choice) - 1 if choice.isdigit() and 1 <= int(choice) <= len(candidates) else 0
        picked = candidates[idx]
        name = picked["name"]
        local_key = picked["local_key"]
        ip = picked["ip"]
        if not ip:
            ip = input(f"'{name}'의 로컬 IP 주소 직접 입력: ").strip()
        selected = {"ip": ip, "device_id": picked["device_id"], "version": picked["version"]}
    else:
        if scanned:
            choice = input("\n사용할 기기 번호 입력 [기본: 1]: ").strip()
            idx = int(choice) - 1 if choice.isdigit() and 1 <= int(choice) <= len(scanned) else 0
            selected = scanned[idx]
        else:
            ip = input(f"플러그 IP [기본: {cfg.get('ip', '')}]: ").strip() or cfg.get("ip", "")
            dev_id = input(f"기기 ID [기본: {cfg.get('device_id', '')}]: ").strip() or cfg.get("device_id", "")
            ver_in = input(f"프로토콜 버전 [기본: {cfg.get('version', 3.5)}]: ").strip()
            ver = float(ver_in) if ver_in else float(cfg.get("version", 3.5))
            selected = {"ip": ip, "device_id": dev_id, "version": ver}
        name = input(f"플러그 별칭 [기본: {name or '노트북 충전기'}]: ").strip() or name or "노트북 충전기"
        key_in = input("Local Key (16자리): ").strip()
        if key_in:
            local_key = key_in

    if not (selected.get("ip") and selected.get("device_id") and local_key):
        print("IP, 기기 ID 또는 Local Key가 비어 있어 설정을 취소했습니다.")
        return 1

    low_default = int(cfg.get("low_threshold", 30))
    high_default = int(cfg.get("high_threshold", 85))
    low_in = input(f"\n충전 시작 하한(%) [기본: {low_default}]: ").strip()
    high_in = input(f"충전 차단 상한(%) [기본: {high_default}]: ").strip()
    low = int(low_in) if low_in.isdigit() else low_default
    high = int(high_in) if high_in.isdigit() else high_default
    if not (5 <= low < high <= 100):
        print("오류: 하한은 상한보다 작아야 하며 5~100 범위여야 합니다.")
        return 1

    current_ssid = get_current_ssid()
    home_ssid = cfg.get("home_ssid", "")
    if current_ssid:
        ans = input(
            f"\n현재 Wi-Fi('{current_ssid}')에서만 자동 제어가 동작하도록 제한할까요? (외출 시 오작동 방지) [Y/n]: "
        ).strip().lower()
        home_ssid = current_ssid if ans in ("", "y", "yes") else ""

    new_cfg = {
        "provider": "tuya",
        "name": name or "Smart Life 플러그",
        "device_id": selected["device_id"],
        "ip": selected["ip"],
        "local_key": local_key,
        "version": float(selected["version"]),
        "dps_switch": int(cfg.get("dps_switch", 1)),
        "low_threshold": low,
        "high_threshold": high,
        "home_ssid": home_ssid,
        "notify": True,
        "enabled": True,
    }

    print(f"\n3단계: 로컬 연결 테스트 중 ({new_cfg['ip']}, v{new_cfg['version']})...")
    try:
        _, resp = query_tuya_status(new_cfg, auto_rediscover=False)
        dps = resp["dps"]
        bool_keys = [int(k) for k, v in dps.items() if isinstance(v, bool) and k.isdigit()]
        if len(bool_keys) > 1:
            print(f"복수 스위치(멀티탭)가 감지되었습니다: { {k: ('ON' if dps[str(k)] else 'OFF') for k in bool_keys} }")
            sw_in = input(f"제어할 스위치 번호 입력 [기본: {bool_keys[0]}]: ").strip()
            new_cfg["dps_switch"] = int(sw_in) if sw_in.isdigit() else bool_keys[0]
        elif len(bool_keys) == 1:
            new_cfg["dps_switch"] = bool_keys[0]

        cur_on = get_switch_state(dps, new_cfg["dps_switch"])
        print(
            f"연결 성공! '{new_cfg['name']}' (스위치 {new_cfg['dps_switch']}) 현재 상태: "
            f"{'ON (켜짐)' if cur_on else 'OFF (꺼짐)'}"
        )
    except Exception as e:
        print(f"연결 테스트 실패: {e}")
        save_anyway = input("그래도 설정을 저장할까요? [y/N]: ").strip().lower()
        if save_anyway not in ("y", "yes"):
            return 1

    save_config(new_cfg)
    print(f"\n설정을 안전하게 저장했습니다(권한 600): {CONFIG_PATH}")

    try:
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
        subprocess.run(["systemctl", "--user", "enable", "--now", "battery-plug.timer"], check=False)
        print("백그라운드 자동 점검 타이머(2분 간격)가 활성화되었습니다.")
    except Exception:
        pass

    print("\n자주 쓰는 명령:")
    print("  battery-plug status  # 현재 배터리·플러그 상태 확인")
    print("  battery-plug on      # 플러그 수동 켜기")
    print("  battery-plug off     # 플러그 수동 끄기")
    print("  battery-plug pause   # 외출 전 100% 완충 시 자동 차단 일시 중지")
    print("  battery-plug resume  # 자동 제어 다시 시작")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="battery-plug",
        description="노트북 배터리 잔량에 따라 Smart Life(Tuya) 스마트 플러그를 자동 제어합니다.",
    )
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("setup", help="대화형 초기 설정 (자동 검색 + Smart Life QR 로그인)")
    sub.add_parser("check", help="배터리 상태 점검 후 필요 시 플러그 제어 (기본)")
    p_status = sub.add_parser("status", help="현재 배터리, 자동화 설정 및 플러그 상태 확인")
    p_status.add_argument("--json", action="store_true", help="JSON 형식으로 출력")
    sub.add_parser("on", help="스마트 플러그 수동 켜기")
    sub.add_parser("off", help="스마트 플러그 수동 끄기")
    sub.add_parser("pause", help="자동 제어 일시 중지 (예: 100% 완충 필요 시)")
    sub.add_parser("resume", help="자동 제어 재개")
    p_limits = sub.add_parser("set-limits", help="충전 시작 하한 / 차단 상한 변경")
    p_limits.add_argument("low", type=int, help="충전 시작 하한(%)")
    p_limits.add_argument("high", type=int, help="충전 차단 상한(%)")
    sub.add_parser("discover", help="로컬 네트워크의 Smart Life(Tuya) 기기 검색")

    args = parser.parse_args()
    cmd = args.command or "check"

    if cmd == "setup":
        return cmd_setup()
    if cmd == "discover":
        found = scan_tuya_devices(maxretry=15)
        if not found:
            print("발견된 Smart Life(Tuya) 기기가 없습니다.")
        else:
            for item in found:
                print(f"{item['ip']}\t{item['device_id']}\tv{item['version']}\t{item['product_key']}")
        return 0

    cfg = load_config()
    if cmd == "pause":
        cfg["enabled"] = False
        save_config(cfg)
        print("자동 제어를 일시 중지했습니다. (다시 켜려면 'battery-plug resume')")
        return 0
    if cmd == "resume":
        cfg["enabled"] = True
        save_config(cfg)
        print("자동 제어를 재개했습니다.")
        return 0
    if cmd == "status":
        return cmd_status(cfg, as_json=bool(getattr(args, "json", False)))
    if cmd == "set-limits":
        if not (5 <= args.low < args.high <= 100):
            print("오류: 하한은 상한보다 작아야 하며 5~100 범위여야 합니다.", file=sys.stderr)
            return 1
        cfg["low_threshold"] = args.low
        cfg["high_threshold"] = args.high
        save_config(cfg)
        print(f"충전 구간을 {args.low}% ~ {args.high}%로 변경했습니다.")
        return 0
    if cmd == "on":
        return cmd_power(cfg, True)
    if cmd == "off":
        return cmd_power(cfg, False)
    return cmd_check(cfg, verbose=sys.stdout.isatty())


if __name__ == "__main__":
    raise SystemExit(main())
