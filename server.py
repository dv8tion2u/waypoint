#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Waypoint — Minimal Linux desktop automation MCP server (Wayland-first + X11/MX Linux).

Uses only native compositor and kernel primitives (zero cloud, zero app connectors):
- Pure Wayland (KDE Plasma, Hyprland, Sway, wlroots, GNOME):
  - Input: `ydotool` + `ydotoold` (/dev/uinput)
  - Screen info & screenshots (auto-detected by compositor):
    - KDE Plasma (KWin): `kscreen-doctor -j`, `spectacle`, KWin D-Bus flat accel
    - Hyprland:          `hyprctl monitors -j`, `grim`, `hyprctl keyword` flat accel
    - Sway:              `swaymsg -t get_outputs`, `grim`, `swaymsg input` flat accel
    - Generic wlroots:   `wlr-randr --json`, `grim` (River, Wayfire, LabWC, Niri, etc.)
    - GNOME (Mutter):    `busctl` `Mutter.DisplayConfig`, `gnome-screenshot` / Shell D-Bus
- Legacy X11 / MX Linux / SysVinit fallback (no systemd required):
  - Screen info: `xrandr --query`
  - Screenshots: `xfce4-screenshooter` / `scrot` / `import`
  - Input:       `xdotool`
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Literal

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import TextContent
from PIL import Image as PILImage

mcp = MCPServer(
    name="waypoint",
    instructions=(
        "Waypoint: native Linux desktop automation server (KDE Plasma, Hyprland, "
        "Sway, wlroots, GNOME on Wayland, plus X11/MX Linux fallback). All coordinates "
        "for mouse_move and click are in logical screen pixels matching "
        "screen_info().screen and default screenshot() dimensions 1:1."
    ),
)

_SUPPORTED_BACKENDS = ("kde", "hyprland", "sway", "wlroots", "gnome", "x11")
_INPUT_CODES_HEADER = Path("/usr/include/linux/input-event-codes.h")
_VERIFIED_SOCKET_KEY: tuple[int, int] | None = None
_LAST_SOCKET_KEY: tuple[int, int] | None = None
_FLAT_ACCEL_ATTEMPTS = 0
_MAX_FLAT_ACCEL_ATTEMPTS = 3

_BUTTON_CODES: dict[str, str] = {
    "left": "0xC0",
    "right": "0xC1",
    "middle": "0xC2",
}

_KEY_ALIASES: dict[str, str] = {
    "ctrl": "LEFTCTRL",
    "control": "LEFTCTRL",
    "lctrl": "LEFTCTRL",
    "rctrl": "RIGHTCTRL",
    "alt": "LEFTALT",
    "lalt": "LEFTALT",
    "ralt": "RIGHTALT",
    "altgr": "RIGHTALT",
    "shift": "LEFTSHIFT",
    "lshift": "LEFTSHIFT",
    "rshift": "RIGHTSHIFT",
    "super": "LEFTMETA",
    "meta": "LEFTMETA",
    "win": "LEFTMETA",
    "cmd": "LEFTMETA",
    "lsuper": "LEFTMETA",
    "rsuper": "RIGHTMETA",
    "return": "ENTER",
    "enter": "ENTER",
    "esc": "ESC",
    "escape": "ESC",
    "backspace": "BACKSPACE",
    "bs": "BACKSPACE",
    "del": "DELETE",
    "delete": "DELETE",
    "ins": "INSERT",
    "insert": "INSERT",
    "tab": "TAB",
    "space": "SPACE",
    "pgup": "PAGEUP",
    "page_up": "PAGEUP",
    "pageup": "PAGEUP",
    "pgdn": "PAGEDOWN",
    "pgdown": "PAGEDOWN",
    "page_down": "PAGEDOWN",
    "pagedown": "PAGEDOWN",
    "home": "HOME",
    "end": "END",
    "up": "UP",
    "down": "DOWN",
    "left": "LEFT",
    "right": "RIGHT",
    "capslock": "CAPSLOCK",
    "caps": "CAPSLOCK",
    "prtsc": "SYSRQ",
    "print": "SYSRQ",
    "menu": "COMPOSE",
    "minus": "MINUS",
    "-": "MINUS",
    "equal": "EQUAL",
    "equals": "EQUAL",
    "=": "EQUAL",
    "plus": "KPPLUS",
    "[": "LEFTBRACE",
    "]": "RIGHTBRACE",
    ";": "SEMICOLON",
    "'": "APOSTROPHE",
    "`": "GRAVE",
    "\\": "BACKSLASH",
    ",": "COMMA",
    ".": "DOT",
    "/": "SLASH",
}


def _load_keycodes() -> dict[str, int]:
    """Load Linux KEY_* constants from /usr/include/linux/input-event-codes.h."""
    codes: dict[str, int] = {}
    if _INPUT_CODES_HEADER.is_file():
        pattern = re.compile(r"^#define\s+KEY_([A-Z0-9_]+)\s+(0x[0-9a-fA-F]+|\d+)")
        for line in _INPUT_CODES_HEADER.read_text(encoding="utf-8", errors="ignore").splitlines():
            match = pattern.match(line)
            if match:
                codes[match.group(1)] = int(match.group(2), 0)
    return codes


_KEYCODES: dict[str, int] = _load_keycodes()


def _runtime_dir() -> str:
    return os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"


def _kill_lock_path() -> Path:
    cache_home = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(cache_home) / "waypoint" / "kill.lock"


def _check_kill_switch() -> None:
    """Refuse all input actions while the universal Kill Switch lockfile exists."""
    lock = _kill_lock_path()
    if lock.exists():
        raise ToolError(
            "Waypoint Kill Switch is active — all AI mouse and keyboard input is locked. "
            f"Run 'Waypoint Resume' (or remove {lock}) when ready to re-enable input."
        )


def _ydotool_socket() -> str:
    return os.environ.get("YDOTOOL_SOCKET") or os.path.join(_runtime_dir(), ".ydotool_socket")


_SESSION_VARS = (
    "DISPLAY",
    "XAUTHORITY",
    "WAYLAND_DISPLAY",
    "XDG_RUNTIME_DIR",
    "XDG_SESSION_TYPE",
    "XDG_CURRENT_DESKTOP",
    "XDG_SESSION_DESKTOP",
    "DBUS_SESSION_BUS_ADDRESS",
    "HYPRLAND_INSTANCE_SIGNATURE",
    "SWAYSOCK",
)


def _parent_pid(pid: int) -> int:
    # The command name in /proc/<pid>/stat may itself contain spaces or ")".
    stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    return int(stat.rpartition(")")[2].split()[1])


def _recover_session_env() -> None:
    """Restore display variables that the MCP client did not pass on.

    MCP SDK clients start servers with little more than HOME and PATH, which hides
    the desktop from every backend. The client itself still has the variables, so
    copy the missing ones from the nearest ancestor process that has a display.
    """
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return
    pid = os.getppid()
    try:
        while pid > 1:
            raw = Path(f"/proc/{pid}/environ").read_bytes()
            env = dict(
                item.split("=", 1)
                for item in raw.decode("utf-8", errors="surrogateescape").split("\0")
                if "=" in item
            )
            if env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"):
                for name in _SESSION_VARS:
                    if env.get(name):
                        os.environ.setdefault(name, env[name])
                return
            pid = _parent_pid(pid)
    except (OSError, ValueError, IndexError):
        return  # Ancestor exited or belongs to another user.


def _base_env() -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault("XDG_RUNTIME_DIR", _runtime_dir())
    env["YDOTOOL_SOCKET"] = _ydotool_socket()
    if env.get("WAYLAND_DISPLAY"):
        env.setdefault("QT_QPA_PLATFORM", "wayland")
    return env


def _env_delay_s(names: tuple[str, ...], default_ms: float) -> float:
    for name in names:
        raw = os.environ.get(name)
        if raw is not None and raw.strip():
            try:
                ms = float(raw)
            except ValueError:
                return default_ms / 1000.0
            return max(0.0, min(ms, 1000.0)) / 1000.0
    return default_ms / 1000.0


_MOVE_SETTLE_S = _env_delay_s(("WAYPOINT_MOVE_SETTLE_MS", "KDE_MCP_MOVE_SETTLE_MS"), 15.0)
_CLICK_SETTLE_S = _env_delay_s(("WAYPOINT_CLICK_SETTLE_MS", "KDE_MCP_CLICK_SETTLE_MS"), 20.0)


def _detect_backend(env: dict[str, str] | None = None) -> str:
    """Detect the active Linux desktop backend (Wayland-first, with X11/MX Linux fallback).

    Respects `WAYPOINT_BACKEND` if set (`kde`, `hyprland`, `sway`, `wlroots`, `gnome`, `x11`),
    otherwise inspects session environment variables and available system binaries.
    """
    e = os.environ if env is None else env
    override = (e.get("WAYPOINT_BACKEND") or "").strip().lower()
    if override:
        if override not in _SUPPORTED_BACKENDS:
            raise ToolError(
                f"Invalid WAYPOINT_BACKEND={override!r}; expected one of: {', '.join(_SUPPORTED_BACKENDS)}"
            )
        return override

    session_type = (e.get("XDG_SESSION_TYPE") or "").strip().lower()
    if session_type == "x11":
        return "x11"

    if e.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return "hyprland"
    if e.get("SWAYSOCK"):
        return "sway"

    if session_type != "wayland" and e.get("DISPLAY") and not e.get("WAYLAND_DISPLAY"):
        return "x11"

    desktops = {
        part.strip().lower()
        for part in f"{e.get('XDG_CURRENT_DESKTOP', '')}:{e.get('XDG_SESSION_DESKTOP', '')}".split(":")
        if part.strip()
    }
    if desktops & {"kde", "plasma"}:
        return "kde"
    if "hyprland" in desktops:
        return "hyprland"
    if "sway" in desktops:
        return "sway"
    if desktops & {"gnome", "ubuntu", "ubuntu:gnome", "pop"}:
        return "gnome"
    if desktops & {"river", "wayfire", "labwc", "niri", "wlroots", "cosmic"}:
        return "wlroots"
    if desktops & {"xfce", "fluxbox", "mate", "cinnamon", "lxqt", "lxde", "i3", "openbox"}:
        return "x11"

    # Binary probe fallback for minimal environments without XDG_CURRENT_DESKTOP
    if shutil.which("kscreen-doctor") and shutil.which("spectacle"):
        return "kde"
    if shutil.which("hyprctl") and shutil.which("grim"):
        return "hyprland"
    if shutil.which("swaymsg") and shutil.which("grim"):
        return "sway"
    if shutil.which("wlr-randr") and shutil.which("grim"):
        return "wlroots"
    if shutil.which("busctl") and (shutil.which("gnome-screenshot") or shutil.which("gdbus")):
        return "gnome"
    if shutil.which("xrandr") and shutil.which("xdotool"):
        return "x11"

    raise ToolError(
        "Could not detect a supported Linux desktop backend. "
        "Supported backends: kde, hyprland, sway, wlroots, gnome (Wayland), or x11 (MX Linux/Xfce/Mint). "
        "Set WAYPOINT_BACKEND explicitly to override."
    )


def _run(
    cmd: list[str],
    *,
    input_bytes: bytes | None = None,
    timeout: float = 15.0,
) -> subprocess.CompletedProcess[bytes]:
    try:
        proc = subprocess.run(
            cmd,
            input=input_bytes,
            capture_output=True,
            env=_base_env(),
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ToolError(f"Required binary not found: {cmd[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"Command timed out after {timeout}s: {' '.join(cmd)}") from exc

    if proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        stdout = proc.stdout.decode("utf-8", errors="replace").strip()
        detail = stderr or stdout or f"exit code {proc.returncode}"
        raise ToolError(f"Command failed ({' '.join(cmd)}): {detail}")
    return proc


def _ensure_flat_accel_kde() -> bool:
    """Pin KWin's libinput profile for ydotoold virtual device to Flat."""
    out = subprocess.check_output(
        [
            "busctl",
            "--user",
            "get-property",
            "org.kde.KWin",
            "/org/kde/KWin/InputDevice",
            "org.kde.KWin.InputDeviceManager",
            "devicesSysNames",
        ],
        env=_base_env(),
        text=True,
        timeout=3.0,
    )
    for sys_name in re.findall(r'"(event\d+)"', out):
        name_out = subprocess.check_output(
            [
                "busctl",
                "--user",
                "get-property",
                "org.kde.KWin",
                f"/org/kde/KWin/InputDevice/{sys_name}",
                "org.kde.KWin.InputDevice",
                "name",
            ],
            env=_base_env(),
            text=True,
            timeout=2.0,
        )
        if "ydotoold virtual device" in name_out:
            res = subprocess.run(
                [
                    "busctl",
                    "--user",
                    "set-property",
                    "org.kde.KWin",
                    f"/org/kde/KWin/InputDevice/{sys_name}",
                    "org.kde.KWin.InputDevice",
                    "pointerAccelerationProfileFlat",
                    "b",
                    "true",
                ],
                env=_base_env(),
                check=False,
                timeout=2.0,
            )
            return res.returncode == 0
    return False


def _ensure_flat_accel_hyprland() -> bool:
    """Pin Hyprland's libinput profile for ydotoold virtual device to Flat."""
    res = subprocess.run(
        ["hyprctl", "keyword", "device[ydotoold-virtual-device]:accel_profile", "flat"],
        env=_base_env(),
        capture_output=True,
        check=False,
        timeout=2.0,
    )
    return res.returncode == 0


def _ensure_flat_accel_sway() -> bool:
    """Pin Sway's libinput profile for ydotoold virtual device to Flat."""
    res = subprocess.run(
        ["swaymsg", 'input "ydotoold virtual device" accel_profile flat'],
        env=_base_env(),
        capture_output=True,
        check=False,
        timeout=2.0,
    )
    return res.returncode == 0


def _ensure_ydotool_ready() -> None:
    """Verify ydotoold socket exists and configure flat acceleration where supported."""
    global _VERIFIED_SOCKET_KEY, _LAST_SOCKET_KEY, _FLAT_ACCEL_ATTEMPTS
    sock = _ydotool_socket()
    try:
        st = os.stat(sock)
    except FileNotFoundError as exc:
        raise ToolError(
            f"ydotoold socket not found at {sock}: input is stopped. "
            "Do not restart it yourself; ask the user to run Waypoint Resume "
            "if they want input back."
        ) from exc

    sock_key = (st.st_ino, st.st_mtime_ns)
    if sock_key == _VERIFIED_SOCKET_KEY:
        return
    if sock_key != _LAST_SOCKET_KEY:
        _LAST_SOCKET_KEY = sock_key
        _FLAT_ACCEL_ATTEMPTS = 0
    if _FLAT_ACCEL_ATTEMPTS >= _MAX_FLAT_ACCEL_ATTEMPTS:
        return
    _FLAT_ACCEL_ATTEMPTS += 1

    try:
        backend = _detect_backend()
        ok = False
        if backend == "kde":
            ok = _ensure_flat_accel_kde()
        elif backend == "hyprland":
            ok = _ensure_flat_accel_hyprland()
        elif backend == "sway":
            ok = _ensure_flat_accel_sway()
        else:
            # Generic wlroots / GNOME have no universal per-device runtime toggle;
            # mark verified so we don't retry on every call.
            ok = True
        if ok:
            _VERIFIED_SOCKET_KEY = sock_key
    except Exception:
        # Non-fatal if compositor IPC isn't reachable.
        pass


def _bounding_screen_size(outputs: list[dict[str, Any]]) -> dict[str, int]:
    """Compute total logical desktop bounding box across enabled outputs."""
    enabled = [o for o in outputs if o.get("enabled")]
    if not enabled:
        return {"width": 0, "height": 0}
    min_x = min(int(o["position"]["x"]) for o in enabled)
    min_y = min(int(o["position"]["y"]) for o in enabled)
    max_x = max(int(o["position"]["x"]) + int(o["logical_size"]["width"]) for o in enabled)
    max_y = max(int(o["position"]["y"]) + int(o["logical_size"]["height"]) for o in enabled)
    return {"width": max(0, max_x - min_x), "height": max(0, max_y - min_y)}


def _is_quarter_turn(transform: Any) -> bool:
    if isinstance(transform, int):
        return transform in (1, 3, 5, 7)
    if isinstance(transform, str):
        return transform.lower() in ("90", "270", "flipped-90", "flipped-270")
    return False


def _parse_screen_info_kde(raw: dict[str, Any]) -> dict[str, Any]:
    screen_size = raw.get("screen", {}).get("currentSize", {})
    outputs: list[dict[str, Any]] = []
    for out in raw.get("outputs", []):
        scale = float(out.get("scale", 1.0))
        phys_w = int(out.get("size", {}).get("width", 0))
        phys_h = int(out.get("size", {}).get("height", 0))
        current_mode_id = out.get("currentModeId")
        refresh_rate = None
        for mode in out.get("modes", []):
            if mode.get("id") == current_mode_id:
                refresh_rate = mode.get("refreshRate")
                break
        outputs.append(
            {
                "name": out.get("name"),
                "enabled": bool(out.get("enabled", False)),
                "connected": bool(out.get("connected", False)),
                "primary": out.get("priority") == 1,
                "position": out.get("pos", {"x": 0, "y": 0}),
                "scale": scale,
                "physical_size": {"width": phys_w, "height": phys_h},
                "logical_size": {
                    "width": round(phys_w / scale) if scale else phys_w,
                    "height": round(phys_h / scale) if scale else phys_h,
                },
                "refresh_rate": refresh_rate,
                "rotation": out.get("rotation"),
            }
        )

    return {
        "backend": "kde",
        "coordinate_space": "logical",
        "screen": {
            "width": int(screen_size.get("width", 0)),
            "height": int(screen_size.get("height", 0)),
        },
        "outputs": outputs,
    }


def _parse_screen_info_hyprland(raw: list[dict[str, Any]]) -> dict[str, Any]:
    outputs: list[dict[str, Any]] = []
    for out in raw:
        scale = float(out.get("scale", 1.0)) or 1.0
        phys_w = int(out.get("width", 0))
        phys_h = int(out.get("height", 0))
        transform = out.get("transform", 0)
        rot_w, rot_h = (phys_h, phys_w) if _is_quarter_turn(transform) else (phys_w, phys_h)
        outputs.append(
            {
                "name": out.get("name"),
                "enabled": not bool(out.get("disabled", False)),
                "connected": True,
                "primary": bool(out.get("focused", False)),
                "position": {"x": int(out.get("x", 0)), "y": int(out.get("y", 0))},
                "scale": scale,
                "physical_size": {"width": phys_w, "height": phys_h},
                "logical_size": {
                    "width": round(rot_w / scale),
                    "height": round(rot_h / scale),
                },
                "refresh_rate": out.get("refreshRate"),
                "rotation": transform,
            }
        )
    return {
        "backend": "hyprland",
        "coordinate_space": "logical",
        "screen": _bounding_screen_size(outputs),
        "outputs": outputs,
    }


def _parse_screen_info_sway(raw: list[dict[str, Any]]) -> dict[str, Any]:
    outputs: list[dict[str, Any]] = []
    for out in raw:
        scale = float(out.get("scale", 1.0)) or 1.0
        rect = out.get("rect") or {}
        mode = out.get("current_mode") or {}
        phys_w = int(mode.get("width", rect.get("width", 0)))
        phys_h = int(mode.get("height", rect.get("height", 0)))
        refresh_mhz = mode.get("refresh")
        refresh_hz = round(refresh_mhz / 1000.0, 3) if isinstance(refresh_mhz, (int, float)) else None
        outputs.append(
            {
                "name": out.get("name"),
                "enabled": bool(out.get("active", False)),
                "connected": True,
                "primary": bool(out.get("focused", False)),
                "position": {"x": int(rect.get("x", 0)), "y": int(rect.get("y", 0))},
                "scale": scale,
                "physical_size": {"width": phys_w, "height": phys_h},
                "logical_size": {
                    "width": int(rect.get("width", round(phys_w / scale))),
                    "height": int(rect.get("height", round(phys_h / scale))),
                },
                "refresh_rate": refresh_hz,
                "rotation": out.get("transform"),
            }
        )
    return {
        "backend": "sway",
        "coordinate_space": "logical",
        "screen": _bounding_screen_size(outputs),
        "outputs": outputs,
    }


def _parse_screen_info_wlroots(raw: list[dict[str, Any]]) -> dict[str, Any]:
    outputs: list[dict[str, Any]] = []
    for idx, out in enumerate(raw):
        scale = float(out.get("scale", 1.0)) or 1.0
        pos = out.get("position") or {"x": 0, "y": 0}
        transform = out.get("transform", "normal")
        phys_w = 0
        phys_h = 0
        refresh_rate = None
        for mode in out.get("modes", []):
            if mode.get("current"):
                phys_w = int(mode.get("width", 0))
                phys_h = int(mode.get("height", 0))
                refresh_rate = mode.get("refresh")
                break
        rot_w, rot_h = (phys_h, phys_w) if _is_quarter_turn(transform) else (phys_w, phys_h)
        outputs.append(
            {
                "name": out.get("name"),
                "enabled": bool(out.get("enabled", False)),
                "connected": True,
                "primary": idx == 0,
                "position": {"x": int(pos.get("x", 0)), "y": int(pos.get("y", 0))},
                "scale": scale,
                "physical_size": {"width": phys_w, "height": phys_h},
                "logical_size": {
                    "width": round(rot_w / scale),
                    "height": round(rot_h / scale),
                },
                "refresh_rate": refresh_rate,
                "rotation": transform,
            }
        )
    return {
        "backend": "wlroots",
        "coordinate_space": "logical",
        "screen": _bounding_screen_size(outputs),
        "outputs": outputs,
    }


def _parse_screen_info_gnome(raw: dict[str, Any]) -> dict[str, Any]:
    """Parse `busctl --user --json=short call ... Mutter.DisplayConfig GetCurrentState`."""
    data = raw.get("data")
    if not isinstance(data, list) or len(data) < 3:
        raise ToolError("Unexpected Mutter.DisplayConfig.GetCurrentState payload")

    monitors_raw = data[1] or []
    logical_raw = data[2] or []

    # Map connector -> (phys_w, phys_h, refresh_rate)
    phys_by_connector: dict[str, tuple[int, int, float | None]] = {}
    for mon in monitors_raw:
        if not isinstance(mon, list) or len(mon) < 2:
            continue
        spec, modes = mon[0], mon[1]
        connector = spec[0] if isinstance(spec, list) and spec else None
        if not connector:
            continue
        phys_w, phys_h, refresh = 0, 0, None
        for mode in modes or []:
            if not isinstance(mode, list) or len(mode) < 7:
                continue
            props = mode[6] if isinstance(mode[6], dict) else {}
            is_curr = props.get("is-current")
            if isinstance(is_curr, dict):
                is_curr = is_curr.get("data")
            if is_curr:
                phys_w, phys_h = int(mode[1]), int(mode[2])
                refresh = float(mode[3]) if mode[3] is not None else None
                break
        phys_by_connector[connector] = (phys_w, phys_h, refresh)

    outputs: list[dict[str, Any]] = []
    seen_connectors: set[str] = set()
    for lmon in logical_raw:
        if not isinstance(lmon, list) or len(lmon) < 6:
            continue
        x, y, scale, transform, primary, attached = (
            int(lmon[0]),
            int(lmon[1]),
            float(lmon[2]) or 1.0,
            lmon[3],
            bool(lmon[4]),
            lmon[5] or [],
        )
        for spec in attached:
            connector = spec[0] if isinstance(spec, list) and spec else None
            if not connector:
                continue
            seen_connectors.add(connector)
            phys_w, phys_h, refresh = phys_by_connector.get(connector, (0, 0, None))
            rot_w, rot_h = (phys_h, phys_w) if _is_quarter_turn(transform) else (phys_w, phys_h)
            outputs.append(
                {
                    "name": connector,
                    "enabled": True,
                    "connected": True,
                    "primary": primary,
                    "position": {"x": x, "y": y},
                    "scale": scale,
                    "physical_size": {"width": phys_w, "height": phys_h},
                    "logical_size": {
                        "width": round(rot_w / scale),
                        "height": round(rot_h / scale),
                    },
                    "refresh_rate": refresh,
                    "rotation": transform,
                }
            )

    for connector, (phys_w, phys_h, refresh) in phys_by_connector.items():
        if connector not in seen_connectors:
            outputs.append(
                {
                    "name": connector,
                    "enabled": False,
                    "connected": True,
                    "primary": False,
                    "position": {"x": 0, "y": 0},
                    "scale": 1.0,
                    "physical_size": {"width": phys_w, "height": phys_h},
                    "logical_size": {"width": phys_w, "height": phys_h},
                    "refresh_rate": refresh,
                    "rotation": 0,
                }
            )

    return {
        "backend": "gnome",
        "coordinate_space": "logical",
        "screen": _bounding_screen_size(outputs),
        "outputs": outputs,
    }


def _parse_screen_info_x11(raw_text: str) -> dict[str, Any]:
    """Parse `xrandr --query` output for X11 desktops (MX Linux, Xfce, Mint, etc.)."""
    screen_w, screen_h = 0, 0
    screen_match = re.search(r"current\s+(\d+)\s*x\s*(\d+)", raw_text)
    if screen_match:
        screen_w, screen_h = int(screen_match.group(1)), int(screen_match.group(2))

    outputs: list[dict[str, Any]] = []
    current_output: dict[str, Any] | None = None
    out_re = re.compile(
        r"^(\S+)\s+(connected|disconnected)\s*(primary\s+)?(?:(\d+)x(\d+)\+(-?\d+)\+(-?\d+))?"
    )
    rate_re = re.compile(r"(\d+(?:\.\d+)?)\*")

    for line in raw_text.splitlines():
        m = out_re.match(line)
        if m:
            name, state, primary, w_s, h_s, x_s, y_s = m.groups()
            connected = state == "connected"
            enabled = connected and w_s is not None and h_s is not None
            w = int(w_s) if w_s else 0
            h = int(h_s) if h_s else 0
            x = int(x_s) if x_s else 0
            y = int(y_s) if y_s else 0
            current_output = {
                "name": name,
                "enabled": enabled,
                "connected": connected,
                "primary": bool(primary),
                "position": {"x": x, "y": y},
                "scale": 1.0,
                "physical_size": {"width": w, "height": h},
                "logical_size": {"width": w, "height": h},
                "refresh_rate": None,
                "rotation": "normal",
            }
            if connected:
                outputs.append(current_output)
        elif current_output is not None and line.startswith(" "):
            rm = rate_re.search(line)
            if rm and current_output["refresh_rate"] is None:
                current_output["refresh_rate"] = float(rm.group(1))

    screen = (
        {"width": screen_w, "height": screen_h}
        if screen_w > 0 and screen_h > 0
        else _bounding_screen_size(outputs)
    )
    return {
        "backend": "x11",
        "coordinate_space": "logical",
        "screen": screen,
        "outputs": outputs,
    }


def _get_screen_info() -> dict[str, Any]:
    backend = _detect_backend()
    if backend == "kde":
        proc = _run(["kscreen-doctor", "-j"])
        try:
            return _parse_screen_info_kde(json.loads(proc.stdout.decode("utf-8")))
        except json.JSONDecodeError as exc:
            raise ToolError(f"Failed to parse kscreen-doctor JSON: {exc}") from exc

    if backend == "hyprland":
        proc = _run(["hyprctl", "monitors", "-j"])
        try:
            return _parse_screen_info_hyprland(json.loads(proc.stdout.decode("utf-8")))
        except json.JSONDecodeError as exc:
            raise ToolError(f"Failed to parse hyprctl monitors JSON: {exc}") from exc

    if backend == "sway":
        proc = _run(["swaymsg", "-t", "get_outputs"])
        try:
            return _parse_screen_info_sway(json.loads(proc.stdout.decode("utf-8")))
        except json.JSONDecodeError as exc:
            raise ToolError(f"Failed to parse swaymsg get_outputs JSON: {exc}") from exc

    if backend == "wlroots":
        proc = _run(["wlr-randr", "--json"])
        try:
            return _parse_screen_info_wlroots(json.loads(proc.stdout.decode("utf-8")))
        except json.JSONDecodeError as exc:
            raise ToolError(f"Failed to parse wlr-randr JSON: {exc}") from exc

    if backend == "gnome":
        proc = _run(
            [
                "busctl",
                "--user",
                "--json=short",
                "call",
                "org.gnome.Mutter.DisplayConfig",
                "/org/gnome/Mutter/DisplayConfig",
                "org.gnome.Mutter.DisplayConfig",
                "GetCurrentState",
            ]
        )
        try:
            return _parse_screen_info_gnome(json.loads(proc.stdout.decode("utf-8")))
        except json.JSONDecodeError as exc:
            raise ToolError(f"Failed to parse Mutter.DisplayConfig JSON: {exc}") from exc

    if backend == "x11":
        proc = _run(["xrandr", "--query"])
        return _parse_screen_info_x11(proc.stdout.decode("utf-8", errors="replace"))

    raise ToolError(f"Unsupported backend: {backend}")


def _capture_screenshot_file(
    backend: str,
    tmp_path: str,
    *,
    include_pointer: bool,
    native_resolution: bool,
) -> None:
    if backend == "kde":
        cmd = ["spectacle", "-i", "-f", "-b", "-n"]
        if not native_resolution:
            cmd.append("--scaled")
        if include_pointer:
            cmd.append("-p")
        cmd.extend(["-o", tmp_path])
        _run(cmd, timeout=20.0)
        return

    if backend in ("hyprland", "sway", "wlroots"):
        cmd = ["grim"]
        if include_pointer:
            cmd.append("-c")
        cmd.append(tmp_path)
        _run(cmd, timeout=20.0)
        return

    if backend == "gnome":
        if shutil.which("gnome-screenshot"):
            cmd = ["gnome-screenshot", "-f", tmp_path]
            if include_pointer:
                cmd.append("-p")
            _run(cmd, timeout=20.0)
            return
        _run(
            [
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.gnome.Shell.Screenshot",
                "--object-path",
                "/org/gnome/Shell/Screenshot",
                "--method",
                "org.gnome.Shell.Screenshot.Screenshot",
                "true" if include_pointer else "false",
                "false",
                tmp_path,
            ],
            timeout=20.0,
        )
        return

    if backend == "x11":
        if shutil.which("xfce4-screenshooter"):
            cmd = ["xfce4-screenshooter", "-f", "-s", tmp_path]
            if include_pointer:
                cmd.insert(2, "-m")
            _run(cmd, timeout=20.0)
            return
        if shutil.which("gnome-screenshot"):
            cmd = ["gnome-screenshot", "-f", tmp_path]
            if include_pointer:
                cmd.append("-p")
            _run(cmd, timeout=20.0)
            return
        if shutil.which("scrot"):
            cmd = ["scrot", "-o"]
            if include_pointer:
                cmd.append("-p")
            cmd.append(tmp_path)
            _run(cmd, timeout=20.0)
            return
        if shutil.which("import"):
            _run(["import", "-window", "root", tmp_path], timeout=20.0)
            return
        raise ToolError(
            "X11 screenshot requires xfce4-screenshooter, gnome-screenshot, scrot, or ImageMagick (import)."
        )

    raise ToolError(f"Unsupported screenshot backend: {backend}")


def _resolve_keycode(token: str) -> int:
    """Resolve a human key name, KEY_* name, or numeric keycode to an evdev keycode."""
    cleaned = token.strip()
    if not cleaned:
        raise ToolError("Empty key token")
    # Single digits are the number keys ("1" -> KEY_1); evdev codes 1-9 are
    # Esc and the top row, so treat only multi-digit tokens as raw keycodes.
    if cleaned.isdigit() and len(cleaned) > 1:
        return int(cleaned)
    if not _KEYCODES:
        raise ToolError(
            f"Linux keycode header not found at {_INPUT_CODES_HEADER}. "
            "Install kernel headers (Arch: linux-api-headers, Fedora: kernel-headers, "
            "Debian/Ubuntu: linux-libc-dev), or pass numeric evdev keycodes."
        )
    lower = cleaned.lower()
    if lower in _KEY_ALIASES:
        name = _KEY_ALIASES[lower]
    else:
        name = cleaned.upper()
        if name.startswith("KEY_"):
            name = name[4:]
    if name in _KEYCODES:
        return _KEYCODES[name]
    raise ToolError(
        f"Unknown key {token!r}. Use names like 'Return', 'Ctrl+c', 'Alt+Tab', 'F5', "
        "a Linux KEY_* name, or a numeric evdev keycode."
    )


def _parse_key_spec(keys: str) -> list[str]:
    """Convert a key expression into ydotool `<keycode>:<1|0>` arguments.

    Supports:
    - Raw ydotool tokens: `"28:1 28:0"`
    - Single keys: `"Return"`, `"Escape"`, `"a"`, `"F5"`, `"28"`
    - Chords: `"Ctrl+c"`, `"Ctrl+Shift+t"`, `"Alt+Tab"`, `"Super+d"`
    - Space-separated sequences: `"Ctrl+l BackSpace Return"`
    """
    tokens = keys.strip().split()
    if not tokens:
        raise ToolError("keys must not be empty")

    # Pass raw `<int>:<0|1>` tokens straight through.
    if all(re.fullmatch(r"\d+:[01]", tok) for tok in tokens):
        return tokens

    ydo_events: list[str] = []
    for tok in tokens:
        if re.fullmatch(r"\d+:[01]", tok):
            ydo_events.append(tok)
            continue
        # Handle literal "+" key vs chord separator
        if tok == "+":
            parts = ["plus"]
        else:
            parts = [p for p in tok.split("+") if p]
            if tok.endswith("++"):
                parts.append("plus")
        codes = [_resolve_keycode(part) for part in parts]
        for code in codes:
            ydo_events.append(f"{code}:1")
        for code in reversed(codes):
            ydo_events.append(f"{code}:0")
    return ydo_events


_X11_KEY_ALIASES: dict[str, str] = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "lctrl": "Control_L",
    "rctrl": "Control_R",
    "alt": "alt",
    "lalt": "Alt_L",
    "ralt": "Alt_R",
    "altgr": "ISO_Level3_Shift",
    "shift": "shift",
    "lshift": "Shift_L",
    "rshift": "Shift_R",
    "super": "super",
    "meta": "super",
    "win": "super",
    "cmd": "super",
    "return": "Return",
    "enter": "Return",
    "esc": "Escape",
    "escape": "Escape",
    "backspace": "BackSpace",
    "bs": "BackSpace",
    "del": "Delete",
    "delete": "Delete",
    "ins": "Insert",
    "insert": "Insert",
    "tab": "Tab",
    "space": "space",
    "pgup": "Prior",
    "pageup": "Prior",
    "page_up": "Prior",
    "pgdn": "Next",
    "pgdown": "Next",
    "pagedown": "Next",
    "page_down": "Next",
    "home": "Home",
    "end": "End",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "capslock": "Caps_Lock",
    "caps": "Caps_Lock",
    "prtsc": "Print",
    "print": "Print",
    "menu": "Menu",
    "minus": "minus",
    "-": "minus",
    "equal": "equal",
    "equals": "equal",
    "=": "equal",
    "plus": "plus",
    "[": "bracketleft",
    "]": "bracketright",
    ";": "semicolon",
    "'": "apostrophe",
    "`": "grave",
    "\\": "backslash",
    ",": "comma",
    ".": "period",
    "/": "slash",
}

_X11_BUTTONS: dict[str, str] = {
    "left": "1",
    "middle": "2",
    "right": "3",
}


def _parse_x11_key_spec(keys: str) -> list[str]:
    """Convert Waypoint key expressions into xdotool key arguments."""
    tokens = keys.strip().split()
    if not tokens:
        raise ToolError("keys must not be empty")
    result: list[str] = []
    for tok in tokens:
        if tok == "+":
            result.append("plus")
            continue
        parts = [p for p in tok.split("+") if p]
        if tok.endswith("++"):
            parts.append("plus")
        mapped = [_X11_KEY_ALIASES.get(p.lower(), p) for p in parts]
        result.append("+".join(mapped))
    return result


# On X11 there is no daemon for the Kill Switch to stop, so long actions are sent in
# pieces with the lockfile checked before each one. Pieces always end on a key or
# button release; killing xdotool midway could leave a key held down.
_X11_PIECE_MS = 250


def _x11_pieces(total: int, per_item_ms: int) -> list[slice]:
    size = max(1, min(50, _X11_PIECE_MS // max(per_item_ms, 1)))
    return [slice(i, min(i + size, total)) for i in range(0, total, size)]


def _x11_repeat_click(button: str, count: int, delay_ms: int) -> None:
    for piece in _x11_pieces(count, delay_ms):
        _check_kill_switch()
        n = piece.stop - piece.start
        _run(["xdotool", "click", "--repeat", str(n), "--delay", str(delay_ms), button])


def _screen_size() -> tuple[int, int]:
    """Logical (width, height) of the coordinate space used by mouse_move/click."""
    screen = _get_screen_info()["screen"]
    return int(screen["width"]), int(screen["height"])


def _move_pointer_abs(x: int, y: int) -> None:
    """Move pointer to exact logical coordinates (x, y).

    On Wayland, separates `ydotool mousemove -a -x 0 -y 0` and relative offset by
    15 ms with flat pointer acceleration to avoid compositor event coalescing.
    On X11/MX Linux, uses `xdotool mousemove --sync`.
    """
    _check_kill_switch()
    if _detect_backend() == "x11":
        _run(["xdotool", "mousemove", "--sync", str(x), str(y)])
        return

    _ensure_ydotool_ready()
    _run(["ydotool", "mousemove", "-a", "-x", "0", "-y", "0"])
    if x != 0 or y != 0:
        if _MOVE_SETTLE_S > 0:
            time.sleep(_MOVE_SETTLE_S)
        _run(["ydotool", "mousemove", "-x", str(x), "-y", str(y)])


@mcp.tool()
def screen_info() -> dict[str, Any]:
    """Return Wayland monitor geometry, resolution, and scaling for the active compositor.

    The returned `screen.width` x `screen.height` defines the logical coordinate
    space used by `mouse_move`, `click`, and default `screenshot()` images.
    """
    return _get_screen_info()


@mcp.tool()
def screenshot(
    include_pointer: bool = False,
    native_resolution: bool = False,
) -> list[TextContent | Image]:
    """Capture the Wayland desktop silently using the active compositor's native tool.

    Args:
        include_pointer: Include the mouse cursor in the screenshot.
        native_resolution: If False (default), returns an image whose pixels match
            logical screen coordinates (`mouse_move`/`click`) 1:1.
            If True, captures at full physical panel resolution.

    Returns:
        Text metadata with image & screen dimensions, followed by the PNG image.
    """
    info = _get_screen_info()
    backend = info["backend"]
    logical_w = int(info["screen"]["width"])
    logical_h = int(info["screen"]["height"])

    fd, tmp_path = tempfile.mkstemp(prefix="waypoint_mcp_", suffix=".png")
    os.close(fd)
    try:
        _capture_screenshot_file(
            backend,
            tmp_path,
            include_pointer=include_pointer,
            native_resolution=native_resolution,
        )

        with PILImage.open(tmp_path) as img:
            img_w, img_h = img.size
            if (
                not native_resolution
                and logical_w > 0
                and logical_h > 0
                and (img_w, img_h) != (logical_w, logical_h)
            ):
                resized = img.resize((logical_w, logical_h), PILImage.Resampling.LANCZOS)
                buf = io.BytesIO()
                resized.save(buf, format="PNG")
                png_bytes = buf.getvalue()
                img_w, img_h = logical_w, logical_h
            else:
                png_bytes = Path(tmp_path).read_bytes()
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass

    meta = {
        "backend": backend,
        "image_size": {"width": img_w, "height": img_h},
        "logical_screen": info["screen"],
        "coordinate_space": "physical" if native_resolution else "logical (1:1 with mouse_move/click)",
        "outputs": [
            {
                "name": o["name"],
                "scale": o["scale"],
                "physical_size": o["physical_size"],
                "logical_size": o["logical_size"],
            }
            for o in info["outputs"]
            if o["enabled"]
        ],
    }
    return [
        TextContent(type="text", text=json.dumps(meta, indent=2)),
        Image(data=png_bytes, format="png"),
    ]


@mcp.tool()
def mouse_move(x: int, y: int) -> dict[str, Any]:
    """Move the mouse cursor to absolute logical screen coordinates (x, y).

    Coordinates are in logical pixels matching `screen_info().screen` and
    default `screenshot()` images (0, 0 is top-left). Off-screen targets are
    clamped to the screen edge; the result reports the position actually used
    and sets `clamped` when it differs from the request.
    """
    _check_kill_switch()
    width, height = _screen_size()
    cx = min(max(x, 0), width - 1)
    cy = min(max(y, 0), height - 1)
    _move_pointer_abs(cx, cy)
    return {
        "ok": True,
        "x": cx,
        "y": cy,
        "requested": {"x": x, "y": y},
        "clamped": (cx, cy) != (x, y),
    }


@mcp.tool()
def click(
    x: int | None = None,
    y: int | None = None,
    button: Literal["left", "right", "middle"] = "left",
    count: int = 1,
) -> dict[str, Any]:
    """Click a mouse button, optionally moving to logical coordinates (x, y) first.

    Args:
        x: Optional logical X coordinate to move to before clicking.
        y: Optional logical Y coordinate to move to before clicking.
        button: Mouse button (`left`, `right`, or `middle`).
        count: Number of clicks (e.g. `2` for double-click).
    """
    if (x is None) != (y is None):
        raise ToolError("Provide both x and y, or omit both to click at the current pointer position.")
    if button not in _BUTTON_CODES:
        raise ToolError(f"Invalid button {button!r}; expected one of: {', '.join(_BUTTON_CODES)}")
    if count < 1 or count > 10:
        raise ToolError(f"count must be between 1 and 10, got {count}")

    _check_kill_switch()
    if x is not None and y is not None:
        # Never clamp a click: hitting the screen edge instead of the target is worse than failing.
        width, height = _screen_size()
        if not (0 <= x < width and 0 <= y < height):
            raise ToolError(
                f"Click target ({x}, {y}) is off-screen; valid range is "
                f"0..{width - 1} x 0..{height - 1}"
            )
    if _detect_backend() == "x11":
        if x is not None and y is not None:
            _move_pointer_abs(x, y)
            if _CLICK_SETTLE_S > 0:
                time.sleep(_CLICK_SETTLE_S)
        # At most 10 clicks: kept as one command so double-click timing stays exact.
        _check_kill_switch()
        cmd = ["xdotool", "click"]
        if count > 1:
            cmd.extend(["--repeat", str(count), "--delay", "50"])
        cmd.append(_X11_BUTTONS[button])
        _run(cmd)
        return {"ok": True, "x": x, "y": y, "button": button, "count": count}

    _ensure_ydotool_ready()
    if x is not None and y is not None:
        _move_pointer_abs(x, y)
        if _CLICK_SETTLE_S > 0:
            time.sleep(_CLICK_SETTLE_S)

    cmd = ["ydotool", "click"]
    if count > 1:
        cmd.extend(["-r", str(count)])
    cmd.append(_BUTTON_CODES[button])
    _run(cmd)
    return {"ok": True, "x": x, "y": y, "button": button, "count": count}


@mcp.tool()
def scroll(dy: int, dx: int = 0) -> dict[str, Any]:
    """Scroll the mouse wheel relatively.

    Args:
        dy: Vertical scroll notches (positive = scroll up, negative = scroll down).
        dx: Optional horizontal scroll notches (positive = right, negative = left).
    """
    _check_kill_switch()
    if _detect_backend() == "x11":
        if dy != 0:
            btn = "4" if dy > 0 else "5"
            _x11_repeat_click(btn, abs(dy), 25)
        if dx != 0:
            btn = "7" if dx > 0 else "6"
            _x11_repeat_click(btn, abs(dx), 25)
        return {"ok": True, "dy": dy, "dx": dx}

    _ensure_ydotool_ready()
    _run(["ydotool", "mousemove", "-w", "-x", str(dx), "-y", str(dy)])
    return {"ok": True, "dy": dy, "dx": dx}


@mcp.tool()
def type_text(text: str, key_delay_ms: int = 80, key_hold_ms: int = 20) -> dict[str, Any]:
    """Type literal ASCII text (passed safely so shell/flag escaping is never an issue).

    Note: On Wayland, `ydotool type` emits US-QWERTY evdev scancodes (printable ASCII);
    non-ASCII Unicode characters may be skipped or mangled.

    Timing: apps can drop back-to-back presses of the same key when hold + delay
    is under ~100 ms (tested in KCalc: "1000000" typed as "100" at 12 ms delay /
    20 ms hold; all seven digits landed at 100 ms total). Defaults give ~100 ms
    per key (about 10 chars/sec).

    Args:
        text: The text string to type.
        key_delay_ms: Delay in milliseconds between keys (default 80).
        key_hold_ms: How long each key is held down in milliseconds (default 20).
    """
    if key_delay_ms < 0 or key_delay_ms > 500:
        raise ToolError(f"key_delay_ms must be between 0 and 500, got {key_delay_ms}")
    if key_hold_ms < 0 or key_hold_ms > 500:
        raise ToolError(f"key_hold_ms must be between 0 and 500, got {key_hold_ms}")
    _check_kill_switch()
    per_key = max(key_delay_ms + key_hold_ms, 1)
    timeout = max(15.0, (len(text) * per_key * 2 / 1000.0) + 10.0)
    if _detect_backend() == "x11":
        for piece in _x11_pieces(len(text), key_delay_ms):
            _check_kill_switch()
            _run(["xdotool", "type", "--clearmodifiers", "--delay", str(key_delay_ms), "--", text[piece]])
        return {"ok": True, "length": len(text)}

    _ensure_ydotool_ready()
    _run(
        [
            "ydotool", "type",
            "--key-delay", str(key_delay_ms),
            "--key-hold", str(key_hold_ms),
            "--file", "-",
        ],
        input_bytes=text.encode("utf-8"),
        timeout=timeout,
    )
    return {"ok": True, "length": len(text)}


@mcp.tool()
def key(keys: str, key_delay_ms: int = 35) -> dict[str, Any]:
    """Send key presses or chord combinations.

    Args:
        keys: Key name, chord, sequence, or raw ydotool keycode events.
            Examples: `"Return"`, `"Escape"`, `"Ctrl+c"`, `"Alt+Tab"`,
            `"Ctrl+Shift+t"`, `"Super+d"`, `"Up Down Return"`, or `"28:1 28:0"`.
        key_delay_ms: Delay in milliseconds between key events (default 35).
    """
    if key_delay_ms < 0 or key_delay_ms > 500:
        raise ToolError(f"key_delay_ms must be between 0 and 500, got {key_delay_ms}")
    _check_kill_switch()
    if _detect_backend() == "x11":
        x11_keys = _parse_x11_key_spec(keys)
        for piece in _x11_pieces(len(x11_keys), key_delay_ms):
            _check_kill_switch()
            _run(["xdotool", "key", "--clearmodifiers", "--delay", str(key_delay_ms), *x11_keys[piece]])
        return {"ok": True, "keys": keys, "events": x11_keys}

    _ensure_ydotool_ready()
    events = _parse_key_spec(keys)
    timeout = max(15.0, (len(events) * max(key_delay_ms, 1) / 1000.0) + 10.0)
    _run(["ydotool", "key", "-d", str(key_delay_ms), *events], timeout=timeout)
    return {"ok": True, "keys": keys, "events": events}


def main() -> None:
    _recover_session_env()
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
