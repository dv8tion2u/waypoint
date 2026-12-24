<div align="center">

# Waypoint

**Offline Linux desktop control for any AI agent — the local, open-source Skydive alternative in a single ~47 KB Python file.**

Zero accounts · Zero logins · Zero cloud · Zero open network ports · 100% local & auditable

[![Pure Wayland](https://img.shields.io/badge/Wayland-Pure%20Native-38bdf8?style=flat-square)](https://dv8tion2u.github.io/waypoint/)
[![Compositors](https://img.shields.io/badge/Desktops-KDE%20%7C%20Hyprland%20%7C%20Sway%20%7C%20wlroots%20%7C%20GNOME-34d399?style=flat-square)](#supported-wayland-compositors)
[![Python](https://img.shields.io/badge/Python-3.10%2B-fbbf24?style=flat-square)](#requirements)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue?style=flat-square)](LICENSE)
[![M8ven Score](https://m8ven.ai/badge/mcp/dv8tion2u-antigravitymcp-paw4wa?v=4f675eff9f6ef379a6fc4680a21424d6)](https://m8ven.ai/mcp/dv8tion2u-antigravitymcp-paw4wa?s=readme)

**[Project Site & Audio Deep-Dive →](https://dv8tion2u.github.io/waypoint/)**

![Waypoint Architecture Overview](docs/assets/waypoint-architecture.jpg)

</div>

---

> **No accounts, no logins, no remote server.** "MCP server" just means a single ~47 KB Python file sitting in your home folder (or `/usr/bin`) that talks to your AI client over plain `stdin`/`stdout` pipes—zero network ports, zero cloud, works 100% offline.

**Waypoint** is **100% software-agnostic**: it runs whatever software you already have on your Linux desktop—browsers, LibreOffice, FreeCAD, Blender, Krita, terminals, proprietary Qt/GTK apps, or legacy web portals—with **zero connectors, zero app plugins, zero browser extensions, and zero OAuth tokens**. If a human can see it and click it on screen, Waypoint can drive it using only the native Wayland, X11, and kernel primitives Linux already ships.

It speaks the standard **Model Context Protocol (MCP)** over stdio, so it plugs straight into **Claude Code, Cursor, Codex, Antigravity, or local models** with zero vendor lock-in.

## One-Line Guided Setup

Not sure which Wayland compositor you're running? No problem. The guided installer auto-detects your desktop and distro, checks for any missing system tools (printing the exact install command for your distro if needed), configures a locked-down `0600` `ydotoold` user service, and prints your ready-to-paste AI client config with your real paths already filled in:

```bash
curl -fsSL https://raw.githubusercontent.com/dv8tion2u/waypoint/main/scripts/install.sh | bash
```

Prefer to inspect before running? Clone and run locally:

```bash
git clone https://github.com/dv8tion2u/waypoint.git
cd waypoint
./scripts/install.sh
```

## Supported Wayland Compositors

All pointer and keyboard input runs straight through `/dev/uinput` via `ydotoold` (100% compositor-agnostic). Waypoint auto-detects your active compositor for screen geometry, silent screenshots, fractional-scaling parity, and flat virtual-pointer acceleration:

| Desktop / Compositor | Screen Geometry | Screenshot | 1:1 Flat Virtual Accel | Status |
| :--- | :--- | :--- | :--- | :--- |
| **KDE Plasma (KWin)** | `kscreen-doctor -j` | `spectacle --scaled` | Scoped via KWin D-Bus (`ydotoold virtual device` only) | **Daily-Driven & Verified** |
| **Hyprland** | `hyprctl monitors -j` | `grim` (+ Pillow logical scale) | Scoped via `hyprctl keyword device[...]:accel_profile flat` | Native Backend |
| **Sway** | `swaymsg -t get_outputs` | `grim` (+ Pillow logical scale) | Scoped via `swaymsg input ... accel_profile flat` | Native Backend |
| **wlroots** *(River, Niri, Wayfire, LabWC)* | `wlr-randr --json` | `grim` (+ Pillow logical scale) | Compositor config | Native Backend |
| **GNOME (Mutter)** | `busctl` `Mutter.DisplayConfig` | `gnome-screenshot` / Shell D-Bus | System mouse profile | Native Backend |
| **Linux Mint / MX Linux (X11)** *(Cinnamon, Xfce, Fluxbox, MATE, SysVinit)* | `xrandr --query` | `xfce4-screenshooter` / `scrot` / `import` | Direct `xdotool` (no `systemd` needed) | Lightweight X11 Fallback |

## How Waypoint Compares

| Feature | **Waypoint** | OpenAI Skydive | Freefall | Legacy X11 (`xdotool`) |
| :--- | :--- | :--- | :--- | :--- |
| **Linux Wayland Native** | **Yes** (5 compositors, zero X11) | No (macOS only) | Early preview (macOS first) | Breaks on Wayland & fractional scaling |
| **AI Model Lock-In** | **None** (any MCP client / local LLM) | OpenAI ChatGPT Pro only | BYOK / MCP | N/A |
| **Cost** | **$0** (AGPL-3.0 open source) | $100–$500/mo | $0 (MIT) | $0 |
| **Footprint** | **~47 KB single Python file** | Closed desktop app | Swift app + Python stack | X11 dependency chain |
| **Privacy** | **100% local**, zero network listeners | Cloud video stream | Local/API | Local |

## Why This Exists

Most Linux desktop-automation tools rely on X11 (`xdotool`), break under fractional scaling, or drag in massive dependency trees. Waypoint works straight at the compositor and kernel input layers:

- **Bare-Metal Input:** Injects mouse and keyboard events directly through `/dev/uinput` via `ydotoold`, locked down to `0600` on your user runtime socket (`$XDG_RUNTIME_DIR/.ydotool_socket`) with zero `sudo` at runtime.
- **1:1 Pointer Accuracy:** Pins flat pointer acceleration specifically on `ydotoold virtual device` (KWin D-Bus, `hyprctl`, `swaymsg`), leaving your physical mouse acceleration untouched.
- **Fractional-Scaling Parity:** Pairs compositor logical geometry with scaled screenshots so screenshot pixels match logical pointer coordinates 1:1.
- **App-Agnostic:** Drives native Qt/GTK apps, browsers, terminals, and proprietary GUIs identically without fragile accessibility trees.
- **Hands-Free & Accessible:** Pair Waypoint with any voice interface to turn even an older 64-bit MX Linux laptop into a $0/month hands-free computer for users with arthritis, limb differences, or mobility needs.
- **User-Controlled Permissions:** `server.py` stays a thin, auditable bridge while your MCP host prompts you per tool on first run (e.g., auto-approving read-only screenshots while gating clicks and keystrokes).

### Key Wayland Fixes Built In

1. **Flat acceleration scoped to the virtual pointer:** Wayland compositors default virtual pointers to Adaptive acceleration (~2× overshoot). Waypoint enforces flat acceleration on `ydotoold virtual device` via KWin D-Bus / `hyprctl` / `swaymsg` and tracks the socket inode/mtime so it self-heals across daemon restarts.
2. **Reliable absolute positioning on `ydotool 1.0.4`:** Single-shot `ydotool mousemove -a -x X -y Y` emits `(-2147483648, -2147483648)` and `(+X, +Y)` with 0 ms delay, which compositors frequently coalesce back to `(0, 0)`. Waypoint splits the reset (`mousemove -a -x 0 -y 0`), a tuned 15 ms settle window, and the relative offset (`mousemove -x X -y Y`) for exact logical positioning without triggering top-left hot corners.
3. **Cold-boot `uaccess` race protection:** `config/ydotool-override.conf` binds `ydotool.service` to `graphical-session.target` with `RestartSec=2` so `ydotoold` waits for `systemd-logind` to apply the active seat's `/dev/uinput` ACL instead of burning through restarts at login.
4. **Repeat-key pacing:** Tuned default `type_text` (`80 ms` delay / `20 ms` hold) and `key` (`35 ms` delay) timings prevent Qt/GTK/Electron apps from dropping rapid back-to-back presses of identical keys.

## What's Inside (~100 KB of Code)

Yes, you really did clone the whole project—no missing binaries or hidden submodules:

```text
server.py                      # ~47 KB — entire multi-compositor Wayland MCP server (7 tools)
config/ydotool-override.conf   # 0600 user socket + graphical-session.target systemd drop-in
config/waypoint-kill.desktop   # No-terminal Kill Switch app launcher (pinnable to taskbar/dock)
config/waypoint-resume.desktop # No-terminal Resume app launcher
config/mcp_config.snippet.json # Ready-to-merge MCP client config snippet
scripts/install.sh             # One-line guided installer (Wayland + MX Linux / X11 / SysVinit)
scripts/kill.sh                # Instant OS-level Kill Switch (+ lockfile & desktop notification)
scripts/resume.sh              # One-click Resume (+ clears lockfile & restarts ydotoold)
scripts/verify.py              # Tier 0 non-destructive smoke & MCP stdio handshake test
scripts/test_target.html       # Self-contained 13-point live visual verification arena (+ docs/TESTING.md)
tests/test_backends.py         # Unit tests covering all 5 compositor backends & logical scaling
docs/                          # Static GitHub Pages landing site
```

## MCP Tools

| Tool | Description |
| :--- | :--- |
| `screen_info()` | Active backend, logical/physical monitor resolution, positions, refresh rate, and scaling. |
| `screenshot(include_pointer=False, native_resolution=False)` | Silent PNG capture + JSON resolution metadata (logical 1:1 coordinates by default). |
| `mouse_move(x, y)` | Move pointer to exact logical `(x, y)` coordinates. |
| `click(x=None, y=None, button="left", count=1)` | Click at `(x, y)` or current pointer (`left`, `right`, `middle`; `count=2` for double-click). |
| `scroll(dy, dx=0)` | Relative mouse wheel scroll (`dy > 0` up, `dy < 0` down). |
| `type_text(text, key_delay_ms=80, key_hold_ms=20)` | Type literal printable ASCII text safely via `ydotool type --file -` (dynamic timeout scaling). |
| `key(keys, key_delay_ms=35)` | Key names (`Return`, `Escape`, `F5`), chords (`Ctrl+c`, `Alt+Tab`, `Super+d`), or raw `keycode:1 keycode:0` sequences. |

### Optional Environment Tuning

- `WAYPOINT_BACKEND` — Force a specific backend (`kde`, `hyprland`, `sway`, `wlroots`, `gnome`, `x11`) instead of auto-detecting.
- `YDOTOOL_SOCKET` — Override socket path (defaults to `$XDG_RUNTIME_DIR/.ydotool_socket`).
- `WAYPOINT_MOVE_SETTLE_MS` *(or `KDE_MCP_MOVE_SETTLE_MS`)* — Settle delay in ms between absolute reset and relative offset (default: `15`).
- `WAYPOINT_CLICK_SETTLE_MS` *(or `KDE_MCP_CLICK_SETTLE_MS`)* — Settle delay in ms between move and click (default: `20`).

## Requirements

- **Desktop:** Linux on Wayland (KDE Plasma, Hyprland, Sway, wlroots, or GNOME), or X11 fallback (MX Linux, Linux Mint, Xfce, Cinnamon, Fluxbox, MATE).
- **64-bit system:** 32-bit installs are not supported yet, because Pillow and `cryptography` (needed by `mcp`) no longer ship 32-bit builds. Many older PCs have a 64-bit processor and can run a 64-bit distro.
- **Python:** `3.10+` (`mcp>=2.0.0`, `pillow>=11.0.0`) — works out of the box on MX Linux 23 (Debian 12 / Python 3.11) and Linux Mint 21/22.
- **System tools:** On Wayland, `ydotool` (`1.0.4+` with `ydotoold`) plus your compositor's native tools; on X11, `xdotool`, `xrandr`, and `xfce4-screenshooter` / `gnome-screenshot` / `scrot` (auto-detected and checked by `scripts/install.sh` with exact distro install commands).
- **Wayland on Debian, Ubuntu, and Mint:** Debian 12 and Ubuntu 25.10 or earlier only package `ydotool` 0.1.8, which is too old. Debian 13 has 1.0.4 in `trixie-backports`, and Ubuntu 26.04 includes it. Otherwise use an X11 session, which does not need `ydotool`.
- **Kernel headers:** `/usr/include/linux/input-event-codes.h` for named key resolution (`linux-api-headers` on Arch/CachyOS, `kernel-headers` on Fedora, `linux-libc-dev` on Debian/Ubuntu).
- **`/dev/uinput` write access:** On distros where your user cannot already write to `/dev/uinput`, add a seat-scoped `uaccess` rule (no `input` group required):
  ```bash
  echo 'KERNEL=="uinput", SUBSYSTEM=="misc", TAG+="uaccess", OPTIONS+="static_node=uinput"' | sudo tee /etc/udev/rules.d/80-uinput.rules
  sudo udevadm control --reload-rules && sudo udevadm trigger /dev/uinput
  ```

## Verification & Testing

1. **Unit tests (all 5 compositor backends, zero desktop side-effects):**
   ```bash
   .venv/bin/python -m unittest discover -s tests -v
   ```
2. **Live non-destructive desktop + MCP stdio verification:**
   ```bash
   .venv/bin/python scripts/verify.py
   ```
3. **Full visual end-to-end proof:** Open `scripts/test_target.html` in a browser and follow the 4-tier protocol in [docs/TESTING.md](docs/TESTING.md).

## Security, Trust Model & No-Terminal Kill Switch

> **Heads-up:** Giving an AI agent `/dev/uinput` access means any action it is allowed to execute can type into an open terminal or click arbitrary desktop UI—including if steered by prompt injection in an untrusted browser tab or document.

### How the Instant Kill Switch Works (Zero Console Needed)

On Wayland, every mouse move, click, and keystroke flows through a single user-space virtual input daemon (`ydotoold`), so stopping it **physically unplugs the AI's virtual mouse and keyboard at the OS level**—even mid-action. On X11 there is no daemon to stop, so Waypoint sends long actions in short pieces and checks the kill switch before each one, stopping within about half a second. Either way, the AI doesn't get a vote, and cannot send another event until *you* turn it back on.

You don't need to open a terminal to stop *or* resume it:
- **One-click Stop & Resume buttons:** `scripts/install.sh` automatically installs **Waypoint Kill Switch** and **Waypoint Resume** into your app menu (`~/.local/share/applications/`). Pin the Kill Switch to your taskbar/dock for an always-visible stop button—it immediately writes the lockfile (`~/.cache/waypoint/kill.lock`), stops `ydotool.service` (on systemd), and pops up a desktop notification confirming input is cut off. Works identically on SysVinit (MX Linux) and systemd.
- **One-press global hotkey:** Bind **Waypoint Kill Switch** (or `scripts/kill.sh`) to any keyboard shortcut in your desktop settings (e.g., `Super+Escape`).
- **Terminal fallback (optional):** `./scripts/kill.sh` / `./scripts/resume.sh` (or `systemctl --user stop ydotool.service`).

### Additional Built-In Safeguards
- **Owner-only socket (`0600`)** inside `$XDG_RUNTIME_DIR` + seat-scoped `uaccess` (no `sudo` at runtime, no global `/dev/input/event*` read access). This keeps *other users* on the machine away from your input; it does not limit the agent, which runs as you. What the agent may do is decided by your MCP host's per-tool approvals and the kill switch.
- **Zero connectors or API tokens:** No browser extensions, no SaaS OAuth permissions, and no app plugins to maintain or audit.
- **MCP host per-tool gating** so you control which tools are auto-approved versus human-confirmed.
- **Full 5-minute auditability:** the entire server is one ~47 KB Python file with zero hidden daemons or network listeners.

## Why `/dev/uinput` Instead of `xdg-desktop-portal` / `libei`?

Portals and `libei` are designed for interactive remote-desktop sessions, bringing heavy session-negotiation plumbing that fights a stateless, stdio-driven MCP bridge. Pairing a `0600` user-space `ydotoold` socket with MCP-host per-tool approval keeps the attack surface transparent, the codebase ~47 KB, and input latency near-zero across every app on screen.

## Known Scope & Limitations

- **Single-monitor daily-driven:** Multi-monitor layouts with mixed fractional scaling or secondary displays at negative coordinates are parsed by the geometry layer, but KDE single-monitor is the primary daily-driven path so far—community reports on multi-monitor / Hyprland / Sway / GNOME are very welcome.
- **ASCII / US-QWERTY typing:** `ydotool type` injects raw US-QWERTY evdev scancodes; non-ASCII Unicode characters may be dropped or mangled.

## License

Licensed under the [GNU Affero General Public License v3.0 or later (AGPL-3.0-or-later)](LICENSE).

<sub>Originally shipped publicly on Nov 23, 2026 (formerly `AntiGravityMCP` / `kde-wayland-mcp`); expanded into Waypoint for all major Linux Wayland desktops.</sub>
