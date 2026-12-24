#!/usr/bin/env bash
# Waypoint guided installer — works via `curl -fsSL ... | bash` or a local clone.
# Supports pure Wayland (KDE, Hyprland, Sway, wlroots, GNOME) and X11 / MX Linux (SysVinit).
set -euo pipefail

REPO_URL="${WAYPOINT_REPO_URL:-https://github.com/dv8tion2u/waypoint.git}"
DEFAULT_INSTALL_DIR="${WAYPOINT_INSTALL_DIR:-$HOME/.local/share/waypoint}"

SCRIPT_PATH="${BASH_SOURCE[0]:-}"
if [[ -n "$SCRIPT_PATH" && -f "$SCRIPT_PATH" ]]; then
  CANDIDATE_DIR="$(cd "$(dirname "$SCRIPT_PATH")/.." && pwd)"
else
  CANDIDATE_DIR=""
fi

if [[ -n "$CANDIDATE_DIR" && -f "$CANDIDATE_DIR/server.py" && -f "$CANDIDATE_DIR/pyproject.toml" ]]; then
  REPO_DIR="$CANDIDATE_DIR"
else
  REPO_DIR="$DEFAULT_INSTALL_DIR"
  echo "==> Installing Waypoint into $REPO_DIR"
  if ! command -v git >/dev/null 2>&1; then
    echo "ERROR: git is required for the one-line installer. Install git and re-run."
    exit 1
  fi
  if [[ -d "$REPO_DIR/.git" ]]; then
    echo "==> Updating existing Waypoint checkout"
    git -C "$REPO_DIR" pull --ff-only
  else
    mkdir -p "$(dirname "$REPO_DIR")"
    git clone "$REPO_URL" "$REPO_DIR"
  fi
fi

UID_NUM="$(id -u)"
SOCK_PATH="${XDG_RUNTIME_DIR:-/run/user/$UID_NUM}/.ydotool_socket"

detect_distro_family() {
  if [[ -r /etc/os-release ]]; then
    # shellcheck disable=SC1091
    source /etc/os-release
    local ids="${ID:-} ${ID_LIKE:-}"
    case "${ids,,}" in
      *arch*|*cachyos*|*endeavouros*|*manjaro*) echo "arch" ;;
      *fedora*|*rhel*|*centos*|*nobara*|*bazzite*) echo "fedora" ;;
      *debian*|*ubuntu*|*pop*|*mint*|*mx*) echo "debian" ;;
      *opensuse*|*suse*) echo "suse" ;;
      *) echo "linux" ;;
    esac
  else
    echo "linux"
  fi
}

detect_distro_name() {
  if [[ -r /etc/os-release ]]; then
    # shellcheck disable=SC1091
    source /etc/os-release
    echo "${PRETTY_NAME:-${NAME:-Linux}}"
  else
    echo "Linux"
  fi
}

detect_backend() {
  if [[ -n "${WAYPOINT_BACKEND:-}" ]]; then
    echo "${WAYPOINT_BACKEND,,}"
    return
  fi
  if [[ "${XDG_SESSION_TYPE:-}" == "x11" ]]; then
    echo "x11"
    return
  fi
  if [[ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]]; then
    echo "hyprland"
    return
  fi
  if [[ -n "${SWAYSOCK:-}" ]]; then
    echo "sway"
    return
  fi
  if [[ "${XDG_SESSION_TYPE:-}" != "wayland" ]] && [[ -n "${DISPLAY:-}" ]] && [[ -z "${WAYLAND_DISPLAY:-}" ]]; then
    echo "x11"
    return
  fi
  local desktop="${XDG_CURRENT_DESKTOP:-}:${XDG_SESSION_DESKTOP:-}"
  desktop="${desktop,,}"
  case "$desktop" in
    *kde*|*plasma*) echo "kde" ;;
    *hyprland*) echo "hyprland" ;;
    *sway*) echo "sway" ;;
    *gnome*|*ubuntu*|*pop*) echo "gnome" ;;
    *river*|*wayfire*|*labwc*|*niri*|*wlroots*|*cosmic*) echo "wlroots" ;;
    *xfce*|*fluxbox*|*mate*|*cinnamon*|*lxqt*|*lxde*|*i3*|*openbox*) echo "x11" ;;
    *)
      if command -v kscreen-doctor >/dev/null 2>&1 && command -v spectacle >/dev/null 2>&1; then
        echo "kde"
      elif command -v hyprctl >/dev/null 2>&1 && command -v grim >/dev/null 2>&1; then
        echo "hyprland"
      elif command -v swaymsg >/dev/null 2>&1 && command -v grim >/dev/null 2>&1; then
        echo "sway"
      elif command -v wlr-randr >/dev/null 2>&1 && command -v grim >/dev/null 2>&1; then
        echo "wlroots"
      elif command -v busctl >/dev/null 2>&1 && command -v gnome-screenshot >/dev/null 2>&1; then
        echo "gnome"
      elif command -v xrandr >/dev/null 2>&1 && command -v xdotool >/dev/null 2>&1; then
        echo "x11"
      else
        echo "unknown"
      fi
      ;;
  esac
}

backend_label() {
  case "$1" in
    kde)      echo "KDE Plasma (Wayland / KWin)" ;;
    hyprland) echo "Hyprland (Wayland)" ;;
    sway)     echo "Sway (Wayland)" ;;
    wlroots)  echo "wlroots (River / Niri / Wayfire / LabWC)" ;;
    gnome)    echo "GNOME (Wayland / Mutter)" ;;
    x11)      echo "X11 Desktop (MX Linux / Xfce / Mint / Fluxbox)" ;;
    *)        echo "Unknown Linux desktop" ;;
  esac
}

# ydotool 0.1.x has a different command line and no --socket-path option.
# Reads the binary rather than running it, because old versions start on any argument.
ydotoold_is_current() {
  local bin
  bin="$(command -v ydotoold)" || return 1
  # Some distros wrap the binary in a script, which says nothing about the version.
  [[ "$(head -c 2 "$bin")" == "#!" ]] || grep -aq -- 'socket-path' "$bin"
}

# Debian 12/13, Ubuntu up to 25.10 and Mint do not carry ydotool 1.0.4+ in their
# standard repositories, so a plain `apt install ydotool` cannot satisfy Wayland.
print_debian_ydotool_hint() {
  local codename candidate
  # shellcheck disable=SC1091
  codename="$(source /etc/os-release && echo "${VERSION_CODENAME:-}")"
  candidate="$(LC_ALL=C apt-cache policy ydotool 2>/dev/null | awk '/Candidate:/ {print $2}' || true)"
  if [[ -n "$candidate" && "$candidate" != "(none)" ]] && dpkg --compare-versions "$candidate" ge 1.0.4; then
    return
  fi
  echo ""
  echo "IMPORTANT: That command is not enough on this release. Wayland needs ydotool 1.0.4+,"
  echo "but your package sources offer: ${candidate:-none}"
  if [[ "$codename" == "trixie" ]]; then
    echo "  Debian 13 has it in backports. Enable backports (https://backports.debian.org/Instructions/), then:"
    echo "    sudo apt install -t trixie-backports ydotool"
    echo "  Or use X11 instead:"
  else
    echo "  The easiest fix is to use X11, which does not need ydotool:"
  fi
  echo "    Log out, pick an 'Xorg' or 'X11' session on the login screen if yours offers one, and re-run this script."
  echo "  You can also build ydotool 1.0.4 from source: https://github.com/ReimuNotMoe/ydotool"
}

print_install_hint() {
  local distro="$1"
  local backend="$2"
  echo ""
  echo "Install the missing packages for your system, then re-run this script:"
  case "$distro:$backend" in
    arch:kde)        echo "  sudo pacman -S ydotool spectacle libkscreen linux-api-headers" ;;
    arch:hyprland)   echo "  sudo pacman -S ydotool grim linux-api-headers" ;;
    arch:sway)       echo "  sudo pacman -S ydotool grim linux-api-headers" ;;
    arch:wlroots)    echo "  sudo pacman -S ydotool grim wlr-randr linux-api-headers" ;;
    arch:gnome)      echo "  sudo pacman -S ydotool gnome-screenshot linux-api-headers" ;;
    arch:x11)        echo "  sudo pacman -S xdotool xorg-xrandr scrot" ;;
    fedora:kde)      echo "  sudo dnf install ydotool spectacle kscreen kernel-headers" ;;
    fedora:hyprland) echo "  sudo dnf install ydotool grim kernel-headers" ;;
    fedora:sway)     echo "  sudo dnf install ydotool grim kernel-headers" ;;
    fedora:wlroots)  echo "  sudo dnf install ydotool grim wlr-randr kernel-headers" ;;
    fedora:gnome)    echo "  sudo dnf install ydotool gnome-screenshot kernel-headers" ;;
    fedora:x11)      echo "  sudo dnf install xdotool xrandr scrot" ;;
    debian:kde)      echo "  sudo apt install ydotool spectacle kscreen linux-libc-dev python3-venv" ;;
    debian:hyprland) echo "  sudo apt install ydotool grim linux-libc-dev python3-venv" ;;
    debian:sway)     echo "  sudo apt install ydotool grim linux-libc-dev python3-venv" ;;
    debian:wlroots)  echo "  sudo apt install ydotool grim wlr-randr linux-libc-dev python3-venv" ;;
    debian:gnome)    echo "  sudo apt install ydotool gnome-screenshot linux-libc-dev python3-venv" ;;
    debian:x11)      echo "  sudo apt install xdotool x11-xserver-utils xfce4-screenshooter python3-venv" ;;
    suse:kde)        echo "  sudo zypper install ydotool spectacle kscreen6 linux-glibc-devel" ;;
    suse:hyprland)   echo "  sudo zypper install ydotool grim linux-glibc-devel" ;;
    suse:sway)       echo "  sudo zypper install ydotool grim linux-glibc-devel" ;;
    suse:wlroots)    echo "  sudo zypper install ydotool grim wlr-randr linux-glibc-devel" ;;
    suse:gnome)      echo "  sudo zypper install ydotool gnome-screenshot linux-glibc-devel" ;;
    suse:x11)        echo "  sudo zypper install xdotool xrandr scrot" ;;
    *)
      echo "  KDE Plasma: ydotool (1.0.4+), spectacle, kscreen/libkscreen"
      echo "  Hyprland:   ydotool (1.0.4+), hyprctl, grim"
      echo "  Sway:       ydotool (1.0.4+), swaymsg, grim"
      echo "  wlroots:    ydotool (1.0.4+), wlr-randr, grim"
      echo "  GNOME:      ydotool (1.0.4+), gnome-screenshot (or gdbus)"
      echo "  MX/X11:     xdotool, xrandr, xfce4-screenshooter (or scrot)"
      ;;
  esac
  if [[ "$distro" == "debian" && "$backend" != "x11" ]] && ! ydotoold_is_current; then
    print_debian_ydotool_hint
  fi
}

DISTRO="$(detect_distro_family)"
DISTRO_NAME="$(detect_distro_name)"
BACKEND="$(detect_backend)"

echo ""
echo "============================================================"
echo "  Waypoint — Native Linux Desktop Control Installer"
echo "============================================================"
echo "  Distro detected:  $DISTRO_NAME [$DISTRO]"
echo "  Desktop detected: $(backend_label "$BACKEND") [$BACKEND]"
echo "  Install folder:   $REPO_DIR"
echo "============================================================"
echo ""

# Checks Python rather than `uname -m`, because a 64-bit kernel can run a 32-bit system.
if [[ -z "${WAYPOINT_ALLOW_32BIT:-}" ]] && command -v python3 >/dev/null 2>&1 &&
  ! python3 -c "import sys; sys.exit(0 if sys.maxsize > 2**32 else 1)"; then
  echo "ERROR: Waypoint currently needs a 64-bit Linux install, and this one is 32-bit."
  echo "Some Python packages it depends on (Pillow, cryptography) no longer ship 32-bit builds."
  echo "Many older PCs do have a 64-bit processor. To check yours, run: lscpu | grep 'op-mode'"
  echo "If it lists 64-bit, installing the 64-bit edition of your distro will work."
  echo "To try anyway, compiling those packages yourself, re-run with WAYPOINT_ALLOW_32BIT=1."
  exit 1
fi

REQUIRED_BINS=(python3)
case "$BACKEND" in
  kde)      REQUIRED_BINS+=(ydotool ydotoold spectacle kscreen-doctor busctl) ;;
  hyprland) REQUIRED_BINS+=(ydotool ydotoold hyprctl grim) ;;
  sway)     REQUIRED_BINS+=(ydotool ydotoold swaymsg grim) ;;
  wlroots)  REQUIRED_BINS+=(ydotool ydotoold wlr-randr grim) ;;
  gnome)    REQUIRED_BINS+=(ydotool ydotoold busctl) ;;
  x11)      REQUIRED_BINS+=(xdotool xrandr) ;;
  *)
    REQUIRED_BINS+=(ydotool ydotoold)
    echo "WARNING: Could not auto-detect your desktop."
    echo "Set WAYPOINT_BACKEND=kde|hyprland|sway|wlroots|gnome|x11 to override."
    ;;
esac

echo "==> [1/4] Checking required system tools"
MISSING=()
for bin in "${REQUIRED_BINS[@]}"; do
  if ! command -v "$bin" >/dev/null 2>&1; then
    MISSING+=("$bin")
  fi
done
if [[ "$BACKEND" == "gnome" ]] && ! command -v gnome-screenshot >/dev/null 2>&1 && ! command -v gdbus >/dev/null 2>&1; then
  MISSING+=("gnome-screenshot")
fi
if [[ "$BACKEND" == "x11" ]] && ! command -v xfce4-screenshooter >/dev/null 2>&1 && ! command -v gnome-screenshot >/dev/null 2>&1 && ! command -v scrot >/dev/null 2>&1 && ! command -v import >/dev/null 2>&1; then
  MISSING+=("xfce4-screenshooter (or gnome-screenshot / scrot)")
fi

if (( ${#MISSING[@]} > 0 )); then
  echo "ERROR: Missing required system command(s): ${MISSING[*]}"
  for bin in "${MISSING[@]}"; do
    if [[ "$bin" == "ydotoold" ]]; then
      echo "NOTE: Wayland backends require ydotool 1.0.4+ (older 0.1.x packages do not include ydotoold)."
    fi
  done
  print_install_hint "$DISTRO" "$BACKEND"
  exit 1
fi
if [[ "$BACKEND" != "x11" ]] && ! ydotoold_is_current; then
  echo "ERROR: Your ydotool is too old for Waypoint. Wayland backends require 1.0.4+."
  print_install_hint "$DISTRO" "$BACKEND"
  exit 1
fi
echo "    OK: ${REQUIRED_BINS[*]}"

if ! python3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >/dev/null 2>&1; then
  echo "ERROR: Waypoint requires Python 3.10+ (found $(python3 --version 2>&1))."
  exit 1
fi

if ! python3 -c "import venv, ensurepip" >/dev/null 2>&1; then
  echo "ERROR: Python's venv/ensurepip module is missing."
  print_install_hint "$DISTRO" "$BACKEND"
  exit 1
fi

if [[ "$BACKEND" != "x11" ]]; then
  if [[ ! -f /usr/include/linux/input-event-codes.h ]]; then
    echo "WARNING: /usr/include/linux/input-event-codes.h not found (needed for named keys like 'Return' or 'Ctrl+c')."
    print_install_hint "$DISTRO" "$BACKEND"
  fi
  if [[ ! -w /dev/uinput ]]; then
    echo ""
    echo "WARNING: Your user account cannot write to /dev/uinput yet."
    echo "Run this once to grant seat-scoped access (no 'input' group needed):"
    echo "  echo 'KERNEL==\"uinput\", SUBSYSTEM==\"misc\", TAG+=\"uaccess\", OPTIONS+=\"static_node=uinput\"' | sudo tee /etc/udev/rules.d/80-uinput.rules"
    echo "  sudo udevadm control --reload-rules && sudo udevadm trigger /dev/uinput"
    echo ""
  fi
fi

echo "==> [2/4] Creating Python virtual environment and installing Waypoint"
python3 -m venv "$REPO_DIR/.venv"
"$REPO_DIR/.venv/bin/pip" install --quiet --upgrade -e "$REPO_DIR"

echo "==> [3/4] Installing no-terminal Kill Switch & Resume desktop launchers"
mkdir -p "$HOME/.local/share/applications"
chmod +x "$REPO_DIR/scripts/kill.sh" "$REPO_DIR/scripts/resume.sh"
sed "s|/path/to/waypoint|$REPO_DIR|g" "$REPO_DIR/config/waypoint-kill.desktop" \
  > "$HOME/.local/share/applications/waypoint-kill.desktop"
sed "s|/path/to/waypoint|$REPO_DIR|g" "$REPO_DIR/config/waypoint-resume.desktop" \
  > "$HOME/.local/share/applications/waypoint-resume.desktop"
echo "    Installed: Waypoint Kill Switch & Waypoint Resume in your app menu."

if [[ "$BACKEND" != "x11" ]]; then
  echo "==> [4/4] Configuring systemd user service for ydotoold (0600 user socket)"
  YDOTOOL_BIN="$(command -v ydotoold)"
  if [[ -f /usr/lib/systemd/user/ydotool.service || -f /etc/systemd/user/ydotool.service ]]; then
    mkdir -p "$HOME/.config/systemd/user/ydotool.service.d"
    sed "s|/usr/bin/ydotoold|$YDOTOOL_BIN|g" "$REPO_DIR/config/ydotool-override.conf" \
      > "$HOME/.config/systemd/user/ydotool.service.d/override.conf"
    systemctl --user daemon-reload
    systemctl --user reenable ydotool.service
  else
    mkdir -p "$HOME/.config/systemd/user"
    rm -rf "$HOME/.config/systemd/user/ydotool.service.d"
    cat > "$HOME/.config/systemd/user/ydotool.service" <<UNIT
[Unit]
Description=ydotool daemon (Waypoint 0600 user socket)
After=graphical-session.target
PartOf=graphical-session.target
StartLimitIntervalSec=60
StartLimitBurst=15

[Service]
ExecStart=$YDOTOOL_BIN --socket-path=%t/.ydotool_socket --socket-perm=0600
Restart=on-failure
RestartSec=2

[Install]
WantedBy=graphical-session.target
UNIT
    systemctl --user daemon-reload
    systemctl --user enable ydotool.service
  fi
  systemctl --user reset-failed ydotool.service 2>/dev/null || true
  systemctl --user restart ydotool.service

  for _ in $(seq 1 30); do
    [[ -S "$SOCK_PATH" ]] && break
    sleep 0.1
  done
  if [[ ! -S "$SOCK_PATH" ]]; then
    echo "ERROR: ydotoold socket did not appear at $SOCK_PATH"
    echo "Check service logs with: journalctl --user -u ydotool.service -n 20 --no-pager"
    exit 1
  fi
  ls -la "$SOCK_PATH"
else
  echo "==> [4/4] X11 / SysVinit mode: no systemd daemon needed — ready to go!"
fi

echo ""
echo "============================================================"
echo "  Waypoint is installed and ready!"
echo "============================================================"
echo ""
echo "1. Instant Kill Switch & Resume (no terminal needed):"
echo "   Open your app menu and search 'Waypoint Kill Switch' or 'Waypoint Resume'."
echo "   Pin the Kill Switch to your taskbar/dock or bind it to Super+Escape."
echo ""
echo "2. Run the non-destructive self-test:"
echo "   $REPO_DIR/.venv/bin/python $REPO_DIR/scripts/verify.py"
echo ""
echo "3. Add this block to your AI client's MCP config"
echo "   (Claude Code, Cursor, Codex, Antigravity, etc.):"
echo ""
if [[ "$BACKEND" != "x11" ]]; then
cat <<EOF
{
  "mcpServers": {
    "waypoint": {
      "command": "$REPO_DIR/.venv/bin/python",
      "args": ["$REPO_DIR/server.py"],
      "env": {
        "YDOTOOL_SOCKET": "$SOCK_PATH"
      }
    }
  }
}
EOF
else
cat <<EOF
{
  "mcpServers": {
    "waypoint": {
      "command": "$REPO_DIR/.venv/bin/python",
      "args": ["$REPO_DIR/server.py"]
    }
  }
}
EOF
fi
echo ""
