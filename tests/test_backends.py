#!/usr/bin/env python3
"""Unit tests for Waypoint's multi-compositor Wayland backends."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image as PILImage

REPO_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_DIR))

import server  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402


class TestBackendDetection(unittest.TestCase):
    def test_explicit_override(self) -> None:
        for backend in ("kde", "hyprland", "sway", "wlroots", "gnome", "x11"):
            self.assertEqual(server._detect_backend({"WAYPOINT_BACKEND": backend}), backend)

    def test_invalid_override_raises(self) -> None:
        with self.assertRaises(ToolError):
            server._detect_backend({"WAYPOINT_BACKEND": "bogus"})

    def test_x11_mx_linux_detection(self) -> None:
        self.assertEqual(server._detect_backend({"XDG_SESSION_TYPE": "x11"}), "x11")
        self.assertEqual(server._detect_backend({"DISPLAY": ":0"}), "x11")
        self.assertEqual(server._detect_backend({"XDG_CURRENT_DESKTOP": "XFCE"}), "x11")
        # Wayland display present with XWayland DISPLAY still prefers Wayland compositor
        self.assertEqual(
            server._detect_backend(
                {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "KDE"}
            ),
            "kde",
        )
        # XDG_SESSION_TYPE=wayland or compositor signature wins even if WAYLAND_DISPLAY is stripped
        self.assertEqual(
            server._detect_backend(
                {"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "KDE"}
            ),
            "kde",
        )
        self.assertEqual(
            server._detect_backend({"HYPRLAND_INSTANCE_SIGNATURE": "abc123", "DISPLAY": ":0"}),
            "hyprland",
        )

    def test_env_signatures(self) -> None:
        self.assertEqual(
            server._detect_backend({"HYPRLAND_INSTANCE_SIGNATURE": "abc123"}),
            "hyprland",
        )
        self.assertEqual(
            server._detect_backend({"SWAYSOCK": "/run/user/1000/sway-ipc.sock"}),
            "sway",
        )

    def test_xdg_current_desktop(self) -> None:
        self.assertEqual(server._detect_backend({"XDG_CURRENT_DESKTOP": "KDE"}), "kde")
        self.assertEqual(server._detect_backend({"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}), "gnome")
        self.assertEqual(server._detect_backend({"XDG_CURRENT_DESKTOP": "niri"}), "wlroots")
        self.assertEqual(server._detect_backend({"XDG_CURRENT_DESKTOP": "river"}), "wlroots")


class TestScreenInfoParsers(unittest.TestCase):
    def test_kde_parser(self) -> None:
        raw = {
            "screen": {"currentSize": {"width": 2560, "height": 1440}},
            "outputs": [
                {
                    "name": "DP-1",
                    "enabled": True,
                    "connected": True,
                    "priority": 1,
                    "pos": {"x": 0, "y": 0},
                    "scale": 1.5,
                    "size": {"width": 3840, "height": 2160},
                    "currentModeId": "1",
                    "modes": [{"id": "1", "refreshRate": 144.0}],
                    "rotation": 1,
                }
            ],
        }
        info = server._parse_screen_info_kde(raw)
        self.assertEqual(info["backend"], "kde")
        self.assertEqual(info["screen"], {"width": 2560, "height": 1440})
        self.assertEqual(info["outputs"][0]["logical_size"], {"width": 2560, "height": 1440})
        self.assertEqual(info["outputs"][0]["refresh_rate"], 144.0)

    def test_hyprland_parser_with_rotation_and_scale(self) -> None:
        raw = [
            {
                "name": "DP-1",
                "width": 3840,
                "height": 2160,
                "refreshRate": 120.0,
                "x": 0,
                "y": 0,
                "scale": 1.5,
                "transform": 0,
                "focused": True,
                "disabled": False,
            },
            {
                "name": "HDMI-A-1",
                "width": 1920,
                "height": 1080,
                "refreshRate": 60.0,
                "x": 2560,
                "y": 0,
                "scale": 1.0,
                "transform": 1,  # 90 deg portrait
                "focused": False,
                "disabled": False,
            },
        ]
        info = server._parse_screen_info_hyprland(raw)
        self.assertEqual(info["backend"], "hyprland")
        self.assertEqual(info["outputs"][0]["logical_size"], {"width": 2560, "height": 1440})
        self.assertEqual(info["outputs"][1]["logical_size"], {"width": 1080, "height": 1920})
        self.assertEqual(info["screen"], {"width": 3640, "height": 1920})

    def test_sway_parser(self) -> None:
        raw = [
            {
                "name": "DP-2",
                "active": True,
                "focused": True,
                "scale": 1.25,
                "transform": "normal",
                "rect": {"x": 0, "y": 0, "width": 2048, "height": 1152},
                "current_mode": {"width": 2560, "height": 1440, "refresh": 143998},
            }
        ]
        info = server._parse_screen_info_sway(raw)
        self.assertEqual(info["backend"], "sway")
        self.assertEqual(info["screen"], {"width": 2048, "height": 1152})
        self.assertEqual(info["outputs"][0]["refresh_rate"], 143.998)

    def test_wlroots_parser(self) -> None:
        raw = [
            {
                "name": "eDP-1",
                "enabled": True,
                "position": {"x": 0, "y": 0},
                "scale": 2.0,
                "transform": "normal",
                "modes": [
                    {"width": 2880, "height": 1800, "refresh": 60.0, "current": True},
                    {"width": 1920, "height": 1200, "refresh": 60.0, "current": False},
                ],
            }
        ]
        info = server._parse_screen_info_wlroots(raw)
        self.assertEqual(info["backend"], "wlroots")
        self.assertEqual(info["screen"], {"width": 1440, "height": 900})
        self.assertEqual(info["outputs"][0]["physical_size"], {"width": 2880, "height": 1800})

    def test_gnome_busctl_parser(self) -> None:
        raw = {
            "type": "ua((ssss)a(siiddada{sv})a{sv})a(iiduba(ssss)a{sv})a{sv}",
            "data": [
                1,
                [
                    [
                        ["DP-1", "DEL", "U2723QE", "12345"],
                        [
                            [
                                "3840x2160@60",
                                3840,
                                2160,
                                60.0,
                                2.0,
                                [1.0, 1.5, 2.0],
                                {"is-current": {"type": "b", "data": True}},
                            ]
                        ],
                        {},
                    ],
                    [
                        ["HDMI-1", "SAM", "OffMon", "999"],
                        [
                            [
                                "1920x1080@60",
                                1920,
                                1080,
                                60.0,
                                1.0,
                                [1.0],
                                {"is-current": {"type": "b", "data": True}},
                            ]
                        ],
                        {},
                    ],
                ],
                [
                    [0, 0, 1.5, 0, True, [["DP-1", "DEL", "U2723QE", "12345"]], {}],
                ],
                {},
            ],
        }
        info = server._parse_screen_info_gnome(raw)
        self.assertEqual(info["backend"], "gnome")
        self.assertEqual(info["screen"], {"width": 2560, "height": 1440})
        self.assertEqual(len(info["outputs"]), 2)
        self.assertTrue(info["outputs"][0]["enabled"])
        self.assertTrue(info["outputs"][0]["primary"])
        self.assertFalse(info["outputs"][1]["enabled"])

    def test_x11_xrandr_parser(self) -> None:
        raw = """Screen 0: minimum 320 x 200, current 1366 x 768, maximum 8192 x 8192
LVDS-1 connected primary 1366x768+0+0 (normal left inverted right x axis y axis) 309mm x 174mm
   1366x768      60.00*+
   1280x720      60.00
VGA-1 disconnected (normal left inverted right x axis y axis)
"""
        info = server._parse_screen_info_x11(raw)
        self.assertEqual(info["backend"], "x11")
        self.assertEqual(info["screen"], {"width": 1366, "height": 768})
        self.assertEqual(len(info["outputs"]), 1)
        self.assertTrue(info["outputs"][0]["primary"])
        self.assertEqual(info["outputs"][0]["refresh_rate"], 60.0)


class TestX11KeysAndKillSwitch(unittest.TestCase):
    def test_x11_key_mapping(self) -> None:
        self.assertEqual(server._parse_x11_key_spec("Return"), ["Return"])
        self.assertEqual(server._parse_x11_key_spec("Ctrl+c"), ["ctrl+c"])
        self.assertEqual(server._parse_x11_key_spec("Ctrl+Shift+t"), ["ctrl+shift+t"])
        self.assertEqual(server._parse_x11_key_spec("Super+d Escape"), ["super+d", "Escape"])
        self.assertEqual(server._parse_x11_key_spec("Ctrl+-"), ["ctrl+minus"])
        self.assertEqual(server._parse_x11_key_spec("Ctrl+/ Ctrl+. Menu PgDown"), ["ctrl+slash", "ctrl+period", "Menu", "Next"])

    @unittest.skipUnless(server._KEYCODES, "linux input-event-codes.h not available")
    def test_single_digit_is_digit_key_not_keycode(self) -> None:
        # Regression: "1" was sent as evdev keycode 1 (KEY_ESC).
        self.assertEqual(server._parse_key_spec("1"), ["2:1", "2:0"])  # KEY_1
        self.assertEqual(server._parse_key_spec("0"), ["11:1", "11:0"])  # KEY_0
        self.assertEqual(server._parse_key_spec("Ctrl+1"), ["29:1", "2:1", "2:0", "29:0"])

    def test_multi_digit_token_is_still_raw_keycode(self) -> None:
        self.assertEqual(server._parse_key_spec("28"), ["28:1", "28:0"])  # KEY_ENTER

    def test_kill_switch_lockfile_blocks_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            lock = Path(tmpdir) / "kill.lock"
            with mock.patch.object(server, "_kill_lock_path", return_value=lock):
                server._check_kill_switch()  # unlocked -> OK
                lock.touch()
                with self.assertRaises(ToolError):
                    server.mouse_move(10, 10)
                with self.assertRaises(ToolError):
                    server.click(10, 10)
                with self.assertRaises(ToolError):
                    server.scroll(1)
                with self.assertRaises(ToolError):
                    server.type_text("hi")
                with self.assertRaises(ToolError):
                    server.key("Return")
                lock.unlink()
                server._check_kill_switch()  # resumed -> OK


class TestPointerBounds(unittest.TestCase):
    FAKE_INFO = {"screen": {"width": 1920, "height": 1080}}

    def setUp(self) -> None:
        patches = [
            mock.patch.object(server, "_get_screen_info", return_value=self.FAKE_INFO),
            mock.patch.object(server, "_check_kill_switch"),
            mock.patch.object(server, "_detect_backend", return_value="kde"),
            mock.patch.object(server, "_ensure_ydotool_ready"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        move = mock.patch.object(server, "_move_pointer_abs")
        self.move = move.start()
        self.addCleanup(move.stop)

    def test_mouse_move_in_bounds_is_unchanged(self) -> None:
        result = server.mouse_move(100, 200)
        self.move.assert_called_once_with(100, 200)
        self.assertEqual((result["x"], result["y"], result["clamped"]), (100, 200, False))

    def test_mouse_move_clamps_and_reports_actual_position(self) -> None:
        result = server.mouse_move(5000, -20)
        self.move.assert_called_once_with(1919, 0)
        self.assertEqual((result["x"], result["y"]), (1919, 0))
        self.assertEqual(result["requested"], {"x": 5000, "y": -20})
        self.assertTrue(result["clamped"])

    def test_click_refuses_off_screen_target(self) -> None:
        with mock.patch.object(server, "_run") as run:
            with self.assertRaises(ToolError):
                server.click(1920, 10)
            self.move.assert_not_called()
            run.assert_not_called()


class TestX11KillSwitchMidAction(unittest.TestCase):
    def setUp(self) -> None:
        for p in (
            mock.patch.object(server, "_detect_backend", return_value="x11"),
            mock.patch.object(server, "_check_kill_switch"),
            mock.patch.object(server, "_run"),
        ):
            p.start()
            self.addCleanup(p.stop)

    def _sent(self) -> list[list[str]]:
        return [c.args[0] for c in server._run.call_args_list]

    def test_typing_sends_every_character_once_in_order(self) -> None:
        text = "-- Hello  world\n1000000 "
        server.type_text(text)
        self.assertEqual("".join(cmd[-1] for cmd in self._sent()), text)
        self.assertTrue(all(cmd[-2] == "--" for cmd in self._sent()))

    def test_typing_stops_when_kill_switch_trips(self) -> None:
        # One check on entry, then one per piece: the third piece is refused.
        server._check_kill_switch.side_effect = [None, None, None, ToolError("killed")]
        with self.assertRaises(ToolError):
            server.type_text("abcdefghijklmnop")
        self.assertEqual("".join(cmd[-1] for cmd in self._sent()), "abcdef")

    def test_long_scroll_and_key_sequences_are_complete(self) -> None:
        server.scroll(-25)
        self.assertEqual(sum(int(cmd[3]) for cmd in self._sent()), 25)
        self.assertGreater(len(self._sent()), 1)
        server._run.reset_mock()
        server.key(" ".join(["Down"] * 20 + ["Return"]))
        self.assertEqual([k for cmd in self._sent() for k in cmd[5:]], ["Down"] * 20 + ["Return"])

    def test_double_click_stays_one_command(self) -> None:
        server.click(count=2)
        self.assertEqual(self._sent(), [["xdotool", "click", "--repeat", "2", "--delay", "50", "1"]])


class TestSessionEnvRecovery(unittest.TestCase):
    PARENTS = {
        30: (b"HOME=/h\0PATH=/bin\0", 20),  # wrapper that was also stripped
        20: (b"DISPLAY=:0\0XAUTHORITY=/x\0PATH=/evil\0SECRET=s\0", 1),
    }

    def _recover(self, env: dict[str, str]) -> dict[str, str]:
        def read_bytes(path: Path) -> bytes:
            return self.PARENTS[int(path.parts[2])][0]

        with (
            mock.patch.dict(server.os.environ, env, clear=True),
            mock.patch.object(server.os, "getppid", return_value=30),
            mock.patch.object(server, "_parent_pid", side_effect=lambda pid: self.PARENTS[pid][1]),
            mock.patch.object(Path, "read_bytes", read_bytes),
        ):
            server._recover_session_env()
            return dict(server.os.environ)

    def test_copies_only_display_variables_from_nearest_ancestor_with_a_display(self) -> None:
        self.assertEqual(
            self._recover({"PATH": "/bin"}),
            {"PATH": "/bin", "DISPLAY": ":0", "XAUTHORITY": "/x"},
        )

    def test_existing_display_is_left_alone(self) -> None:
        self.assertEqual(self._recover({"WAYLAND_DISPLAY": "wayland-9"}), {"WAYLAND_DISPLAY": "wayland-9"})


class TestScreenshotScaling(unittest.TestCase):
    def test_grim_resized_to_logical_when_not_native(self) -> None:
        fake_info = {
            "backend": "hyprland",
            "coordinate_space": "logical",
            "screen": {"width": 1280, "height": 720},
            "outputs": [
                {
                    "name": "DP-1",
                    "enabled": True,
                    "scale": 2.0,
                    "physical_size": {"width": 2560, "height": 1440},
                    "logical_size": {"width": 1280, "height": 720},
                }
            ],
        }

        def fake_capture(backend: str, tmp_path: str, **kwargs: object) -> None:
            PILImage.new("RGB", (2560, 1440), color=(10, 20, 30)).save(tmp_path, format="PNG")

        with (
            mock.patch.object(server, "_get_screen_info", return_value=fake_info),
            mock.patch.object(server, "_capture_screenshot_file", side_effect=fake_capture),
        ):
            res_logical = server.screenshot(native_resolution=False)
            meta_logical = json.loads(res_logical[0].text)
            self.assertEqual(meta_logical["image_size"], {"width": 1280, "height": 720})
            self.assertEqual(meta_logical["backend"], "hyprland")

            res_native = server.screenshot(native_resolution=True)
            meta_native = json.loads(res_native[0].text)
            self.assertEqual(meta_native["image_size"], {"width": 2560, "height": 1440})


if __name__ == "__main__":
    unittest.main()
