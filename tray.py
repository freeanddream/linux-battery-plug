#!/usr/bin/env python3
"""리눅스 민트(Cinnamon) 통합 배터리 · Smart Life 스마트 플러그 시스템 트레이 앱."""

from __future__ import annotations

import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

# 리눅스 민트(Cinnamon) 환경에 맞는 트레이 라이브러리 자동 선택
INDICATOR_TYPE = None
try:
    gi.require_version("XApp", "1.0")
    from gi.repository import XApp

    INDICATOR_TYPE = "xapp"
except Exception:
    try:
        gi.require_version("AyatanaAppIndicator3", "0.1")
        from gi.repository import AyatanaAppIndicator3 as AppIndicator

        INDICATOR_TYPE = "ayatana"
    except Exception:
        try:
            gi.require_version("AppIndicator3", "0.1")
            from gi.repository import AppIndicator3 as AppIndicator

            INDICATOR_TYPE = "appindicator"
        except Exception:
            INDICATOR_TYPE = "statusicon"

BATTERY_PLUG_BIN = str(Path.home() / ".local" / "bin" / "battery-plug")
LOCK_PATH = Path("/tmp") / f"battery-plug-tray-{os.getuid()}.lock"

LIMIT_PRESETS = [
    (30, 85),
    (40, 80),
    (50, 80),
    (20, 90),
]

STATUS_KR = {
    "Charging": "충전 중",
    "Discharging": "방전 중",
    "Full": "완충",
    "Not charging": "충전 대기",
    "Unknown": "알 수 없음",
}


def format_duration_kr(raw: str) -> str:
    """upower의 '25.1 minutes', '3.4 hours' 문자열을 한국어로 변환."""
    m = re.match(r"([0-9.]+)\s*(\w+)", raw.strip())
    if not m:
        return raw.strip()
    val = float(m.group(1))
    unit = m.group(2).lower()
    if unit.startswith("hour"):
        total_min = int(round(val * 60))
    elif unit.startswith("min"):
        total_min = int(round(val))
    elif unit.startswith("sec"):
        return f"{int(round(val))}초"
    else:
        return raw.strip()
    hours, mins = divmod(total_min, 60)
    if hours > 0 and mins > 0:
        return f"{hours}시간 {mins}분"
    if hours > 0:
        return f"{hours}시간"
    return f"{mins}분"


def read_upower_details(bat_name: str = "BAT0") -> dict[str, str]:
    details: dict[str, str] = {}
    try:
        out = subprocess.check_output(
            ["upower", "-i", f"/org/freedesktop/UPower/devices/battery_{bat_name}"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        )
        for line in out.splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            k = k.strip().lower()
            v = v.strip()
            if k == "time to full":
                details["time_label"] = f"완충까지 약 {format_duration_kr(v)}"
            elif k == "time to empty":
                details["time_label"] = f"남은 시간 약 {format_duration_kr(v)}"
            elif k == "energy-rate":
                m = re.match(r"([0-9.]+)", v)
                if m and float(m.group(1)) > 0.1:
                    details["power_w"] = f"{float(m.group(1)):.1f}W"
            elif k == "capacity":
                m = re.match(r"([0-9.]+)", v)
                if m:
                    details["health"] = f"{float(m.group(1)):.1f}%"
    except Exception:
        pass
    return details


def read_local_battery() -> dict[str, Any] | None:
    ps_dir = Path("/sys/class/power_supply")
    bat_dir = None
    for name in ("BAT0", "BAT1"):
        if (ps_dir / name).exists():
            bat_dir = ps_dir / name
            break
    if bat_dir is None:
        return None
    try:
        cap = int((bat_dir / "capacity").read_text().strip())
        status = (bat_dir / "status").read_text().strip()
        ac_online = status in ("Charging", "Full", "Not charging")
        for ac_name in ("AC0", "AC", "ADP0", "ADP1"):
            f = ps_dir / ac_name / "online"
            if f.exists():
                ac_online = f.read_text().strip() == "1"
                break
        extra = read_upower_details(bat_dir.name)
        return {
            "battery": bat_dir.name,
            "capacity": cap,
            "status": status,
            "ac_online": ac_online,
            **extra,
        }
    except Exception:
        return None


def pick_battery_icon(capacity: int, charging: bool, error: bool = False) -> str:
    if error:
        return "battery-caution-symbolic"
    if capacity >= 90:
        level = "full"
    elif capacity >= 50:
        level = "good"
    elif capacity >= 20:
        level = "low"
    else:
        level = "caution"
    return f"battery-{level}-charging-symbolic" if charging else f"battery-{level}-symbolic"


class BatteryPlugTray:
    def __init__(self) -> None:
        self.state: dict[str, Any] = {
            "battery": read_local_battery() or {"capacity": 0, "status": "Unknown", "ac_online": False},
            "ssid": "",
            "enabled": True,
            "low_threshold": 30,
            "high_threshold": 85,
            "home_ssid": "",
            "plug": {
                "configured": False,
                "name": "",
                "ip": "",
                "is_on": None,
                "error": None,
                "outside_home_wifi": False,
            },
        }
        self.busy = False
        self._lock = threading.Lock()

        self.menu = Gtk.Menu()

        # 배터리 및 플러그 상태 표시 영역
        self.item_battery = Gtk.MenuItem(label="🔋 배터리: 확인 중...")
        self.item_battery.set_sensitive(False)
        self.menu.append(self.item_battery)

        self.item_battery_detail = Gtk.MenuItem(label="   상세 정보 확인 중...")
        self.item_battery_detail.set_sensitive(False)
        self.menu.append(self.item_battery_detail)

        self.item_plug = Gtk.MenuItem(label="🔌 플러그: 확인 중...")
        self.item_plug.set_sensitive(False)
        self.menu.append(self.item_plug)

        self.item_auto = Gtk.MenuItem(label="⚙️ 자동 제어: 확인 중...")
        self.item_auto.set_sensitive(False)
        self.menu.append(self.item_auto)

        self.menu.append(Gtk.SeparatorMenuItem())

        # 스마트 플러그 수동 제어
        self.item_on = Gtk.MenuItem(label="⚡ 플러그 켜기 (충전 시작)")
        self.item_on.connect("activate", lambda _: self.run_action(["on"], "플러그 켜는 중..."))
        self.menu.append(self.item_on)

        self.item_off = Gtk.MenuItem(label="⛔ 플러그 끄기 (충전 차단)")
        self.item_off.connect("activate", lambda _: self.run_action(["off"], "플러그 끄는 중..."))
        self.menu.append(self.item_off)

        # 자동 제어 토글 / 100% 완충 모드
        self.item_toggle_auto = Gtk.MenuItem(label="🔋 100% 완충 모드 (자동 차단 중지 + 켜기)")
        self.item_toggle_auto.connect("activate", self.on_toggle_auto)
        self.menu.append(self.item_toggle_auto)

        self.menu.append(Gtk.SeparatorMenuItem())

        # 충전 구간 프리셋 서브메뉴
        limits_submenu = Gtk.Menu()
        self.item_limits_parent = Gtk.MenuItem(label="🎚️ 충전 구간 변경")
        self.item_limits_parent.set_submenu(limits_submenu)
        self.limit_items: dict[tuple[int, int], Gtk.MenuItem] = {}
        for low, high in LIMIT_PRESETS:
            mi = Gtk.MenuItem(label=f"{low}% ~ {high}%")
            mi.connect("activate", lambda _, lo=low, hi=high: self.on_set_limits(lo, hi))
            limits_submenu.append(mi)
            self.limit_items[(low, high)] = mi
        self.menu.append(self.item_limits_parent)

        # 새로고침 & 시스템 전원 설정 바로가기
        self.item_refresh = Gtk.MenuItem(label="🔄 지금 상태 새로고침")
        self.item_refresh.connect("activate", lambda _: self.refresh_async(force=True))
        self.menu.append(self.item_refresh)

        self.item_power_settings = Gtk.MenuItem(label="🖥️ 전원 관리 설정 열기")
        self.item_power_settings.connect("activate", self.on_open_power_settings)
        self.menu.append(self.item_power_settings)

        self.menu.append(Gtk.SeparatorMenuItem())

        item_quit = Gtk.MenuItem(label="트레이 종료 (자동 제어는 계속 유지)")
        item_quit.connect("activate", self.quit_app)
        self.menu.append(item_quit)

        self.menu.show_all()

        # 트레이 아이콘 초기화
        init_icon = "battery-good-symbolic"
        if INDICATOR_TYPE == "xapp":
            self.xapp_icon = XApp.StatusIcon()
            self.xapp_icon.set_name("battery-plug-tray")
            self.xapp_icon.set_icon_name(init_icon)
            self.xapp_icon.set_tooltip_text("배터리 · 스마트 플러그 상태 확인 중...")
            self.xapp_icon.set_primary_menu(self.menu)
            self.xapp_icon.set_secondary_menu(self.menu)
            self.xapp_icon.set_visible(True)
        elif INDICATOR_TYPE in ("ayatana", "appindicator"):
            self.indicator = AppIndicator.Indicator.new(
                "battery-plug-tray",
                init_icon,
                AppIndicator.IndicatorCategory.HARDWARE,
            )
            self.indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
            self.indicator.set_menu(self.menu)
        else:
            self.status_icon = Gtk.StatusIcon()
            self.status_icon.set_from_icon_name(init_icon)
            self.status_icon.set_tooltip_text("배터리 · 스마트 플러그")
            self.status_icon.connect("popup-menu", self.on_popup_menu)
            self.status_icon.connect("activate", lambda icon: self.on_popup_menu(icon, 1, Gtk.get_current_event_time()))

        self.render_ui()
        GLib.idle_add(self.refresh_async, True)
        GLib.timeout_add_seconds(15, self.on_local_tick)
        GLib.timeout_add_seconds(60, self.on_full_tick)

    def on_popup_menu(self, _icon, button, activate_time) -> None:
        self.menu.popup(None, None, None, None, button, activate_time)

    def on_open_power_settings(self, _item) -> None:
        try:
            subprocess.Popen(["cinnamon-settings", "power"])
        except Exception:
            pass

    def set_tray_visual(self, icon_name: str, tooltip: str, label: str) -> None:
        if INDICATOR_TYPE == "xapp":
            self.xapp_icon.set_icon_name(icon_name)
            self.xapp_icon.set_tooltip_text(tooltip)
            self.xapp_icon.set_label(label)
        elif INDICATOR_TYPE in ("ayatana", "appindicator"):
            self.indicator.set_icon_full(icon_name, tooltip)
            if hasattr(self.indicator, "set_label"):
                self.indicator.set_label(label, "")
        else:
            self.status_icon.set_from_icon_name(icon_name)
            self.status_icon.set_tooltip_text(tooltip)

    def render_ui(self, status_hint: str | None = None) -> None:
        bat = self.state.get("battery") or {}
        cap = int(bat.get("capacity", 0))
        bat_status = bat.get("status", "Unknown")
        bat_status_kr = STATUS_KR.get(bat_status, bat_status)
        ac_online = bool(bat.get("ac_online", False))
        time_label = bat.get("time_label", "")
        power_w = bat.get("power_w", "")
        health = bat.get("health", "")

        enabled = bool(self.state.get("enabled", True))
        low = int(self.state.get("low_threshold", 30))
        high = int(self.state.get("high_threshold", 85))

        plug = self.state.get("plug") or {}
        plug_name = plug.get("name") or "스마트 플러그"
        plug_ip = plug.get("ip") or ""
        plug_is_on = plug.get("is_on")
        plug_err = plug.get("error")
        outside_home = bool(plug.get("outside_home_wifi", False))
        configured = bool(plug.get("configured", False))

        # 배터리 메뉴 표시
        self.item_battery.set_label(f"🔋 배터리: {cap}% ({bat_status_kr})")
        detail_parts = [p for p in (time_label, power_w, f"건강도 {health}" if health else "") if p]
        if detail_parts:
            self.item_battery_detail.set_label("   " + " · ".join(detail_parts))
            self.item_battery_detail.show()
        else:
            self.item_battery_detail.hide()

        if status_hint:
            self.item_plug.set_label(f"⏳ {status_hint}")
        elif not configured:
            self.item_plug.set_label("🔌 플러그: 미설정 (battery-plug setup 필요)")
        elif outside_home:
            self.item_plug.set_label(f"🔌 플러그({plug_name}): 외부 Wi-Fi (대기)")
        elif plug_err:
            self.item_plug.set_label(f"⚠️ 플러그({plug_name}): 연결 실패")
        elif plug_is_on is True:
            self.item_plug.set_label(f"🔌 플러그({plug_name}): ON (켜짐)")
        elif plug_is_on is False:
            self.item_plug.set_label(f"🔌 플러그({plug_name}): OFF (꺼짐)")
        else:
            self.item_plug.set_label(f"🔌 플러그({plug_name}): 확인 중...")

        auto_str = f"활성 ({low}% ~ {high}%)" if enabled else "일시 중지 (100% 완충 모드)"
        self.item_auto.set_label(f"⚙️ 자동 제어: {auto_str}")

        can_control = configured and not outside_home and not self.busy
        self.item_on.set_sensitive(can_control and plug_is_on is not True)
        self.item_off.set_sensitive(can_control and plug_is_on is not False)
        self.item_toggle_auto.set_sensitive(configured and not self.busy)
        self.item_refresh.set_sensitive(not self.busy)
        self.item_limits_parent.set_sensitive(not self.busy)

        if enabled:
            self.item_toggle_auto.set_label("🔋 100% 완충 모드 (자동 차단 중지 + 켜기)")
        else:
            self.item_toggle_auto.set_label(f"▶️ 자동 제어 재개 ({low}% ~ {high}%)")

        for (lo, hi), mi in self.limit_items.items():
            prefix = "✓ " if (lo == low and hi == high) else "   "
            mi.set_label(f"{prefix}{lo}% ~ {hi}%")

        # 기본 Cinnamon 배터리처럼 깔끔한 패널 표시 ([배터리 아이콘] 82%)
        charging_visual = ac_online or plug_is_on is True
        icon_name = pick_battery_icon(cap, charging_visual, error=bool(plug_err))

        if self.busy:
            short_label = f"{cap}% ⏳"
        elif not enabled:
            short_label = f"{cap}% ⏸"
        elif plug_err:
            short_label = f"{cap}%!"
        else:
            short_label = f"{cap}%"

        plug_state_tip = (
            "미설정"
            if not configured
            else "외부 Wi-Fi 대기"
            if outside_home
            else f"연결 실패 ({plug_err})"
            if plug_err
            else "ON (켜짐)"
            if plug_is_on is True
            else "OFF (꺼짐)"
            if plug_is_on is False
            else "확인 중"
        )
        tip_lines = [f"배터리: {cap}% ({bat_status_kr})"]
        if detail_parts:
            tip_lines.append(" · ".join(detail_parts))
        tip_lines.append(f"플러그({plug_name}): {plug_state_tip}" + (f" [{plug_ip}]" if plug_ip else ""))
        tip_lines.append(f"자동 제어: {auto_str}")
        self.set_tray_visual(icon_name, "\n".join(tip_lines), short_label)

    def on_local_tick(self) -> bool:
        bat = read_local_battery()
        if bat is not None:
            self.state["battery"] = bat
            self.render_ui()
        return True

    def on_full_tick(self) -> bool:
        self.refresh_async(force=False)
        return True

    def refresh_async(self, force: bool = False) -> bool:
        if self.busy and not force:
            return False

        def worker() -> None:
            with self._lock:
                try:
                    out = subprocess.check_output(
                        [BATTERY_PLUG_BIN, "status", "--json"],
                        stderr=subprocess.DEVNULL,
                        text=True,
                        timeout=15,
                    ).strip()
                    if out:
                        data = json.loads(out)
                        bat_extra = read_local_battery()
                        if bat_extra:
                            data["battery"].update(bat_extra)
                        GLib.idle_add(self._apply_state, data)
                except Exception:
                    bat = read_local_battery()
                    if bat is not None:
                        self.state["battery"] = bat
                    GLib.idle_add(self.render_ui)

        threading.Thread(target=worker, daemon=True).start()
        return False

    def _apply_state(self, data: dict[str, Any]) -> bool:
        self.state = data
        self.busy = False
        self.render_ui()
        return False

    def _run_commands_then_refresh(self, commands: list[list[str]], hint: str) -> None:
        if self.busy:
            return
        self.busy = True
        self.render_ui(status_hint=hint)

        def worker() -> None:
            with self._lock:
                for cmd in commands:
                    try:
                        subprocess.run(
                            [BATTERY_PLUG_BIN, *cmd],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            timeout=15,
                            check=False,
                        )
                    except Exception:
                        pass
                try:
                    out = subprocess.check_output(
                        [BATTERY_PLUG_BIN, "status", "--json"],
                        stderr=subprocess.DEVNULL,
                        text=True,
                        timeout=15,
                    ).strip()
                    if out:
                        data = json.loads(out)
                        bat_extra = read_local_battery()
                        if bat_extra:
                            data["battery"].update(bat_extra)
                        GLib.idle_add(self._apply_state, data)
                        return
                except Exception:
                    pass
                GLib.idle_add(self._clear_busy)

        threading.Thread(target=worker, daemon=True).start()

    def _clear_busy(self) -> bool:
        self.busy = False
        self.render_ui()
        return False

    def run_action(self, args: list[str], hint: str) -> None:
        self._run_commands_then_refresh([args], hint)

    def on_toggle_auto(self, _item) -> None:
        if self.state.get("enabled", True):
            cmds = [["pause"]]
            if not (self.state.get("plug") or {}).get("outside_home_wifi"):
                cmds.append(["on"])
            self._run_commands_then_refresh(cmds, "완충 모드 전환 중...")
        else:
            self._run_commands_then_refresh([["resume"], ["check"]], "자동 제어 재개 중...")

    def on_set_limits(self, low: int, high: int) -> None:
        self._run_commands_then_refresh(
            [["set-limits", str(low), str(high)], ["check"]],
            f"구간 변경({low}%~{high}%) 중...",
        )

    def quit_app(self, _item) -> None:
        Gtk.main_quit()


def acquire_single_instance_lock():
    lock_file = open(LOCK_PATH, "w")
    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("battery-plug-tray가 이미 실행 중입니다.", file=sys.stderr)
        sys.exit(0)
    return lock_file


def main() -> int:
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    _lock_file = acquire_single_instance_lock()
    BatteryPlugTray()
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
