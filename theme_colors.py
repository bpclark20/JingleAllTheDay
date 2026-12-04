"""Central color theme: window palette colors, button-state colors, Windows accent.

Colors resolve in this order:
  1. a user override saved from Appearance Options,
  2. the Windows accent color (``accent`` key only, Windows only, when enabled),
  3. the built-in default.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from typing import Any

from PyQt6.QtGui import QColor

MODE_LIGHT = "light"
MODE_DARK = "dark"

# (key, label) in display order.
WINDOW_COLOR_KEYS: tuple[tuple[str, str], ...] = (
    ("window", "Window background"),
    ("base", "Table / input background"),
    ("alternate_base", "Alternate table rows"),
    ("text", "Text"),
    ("button", "Button background"),
    ("button_text", "Button text"),
    ("accent", "Accent (selection, highlights)"),
    ("strip_bg", "Output strip background"),
    ("strip_border", "Output strip border"),
)

_DEFAULT_WINDOW_COLORS: dict[str, dict[str, str]] = {
    MODE_LIGHT: {
        "window": "#f6f6f6",
        "base": "#ffffff",
        "alternate_base": "#f0f0f0",
        "text": "#191919",
        "button": "#efefef",
        "button_text": "#1a1a1a",
        "accent": "#2b79df",
        "strip_bg": "#e8ebee",
        "strip_border": "#b9b9b9",
    },
    MODE_DARK: {
        "window": "#2b2b2b",
        "base": "#1d1d1d",
        "alternate_base": "#2f2f2f",
        "text": "#e8e8e8",
        "button": "#3a3a3a",
        "button_text": "#f2f2f2",
        "accent": "#4678dc",
        "strip_bg": "#161c21",
        "strip_border": "#3a464d",
    },
}

# (key, label, preview text) in display order. Empty default = native button style.
BUTTON_COLOR_KEYS: tuple[tuple[str, str, str], ...] = (
    ("play_stopped", "Play (stopped)", "Play Selected"),
    ("play_playing", "Play (playing)", "Pause"),
    ("play_paused", "Play (paused)", "Resume"),
    ("stop", "Stop", "Stop"),
    ("mute_off", "Mute (unmuted)", "Mute"),
    ("mute_on", "Mute (muted)", "Muted"),
    ("loop_off", "Loop (off)", "Loop Off"),
    ("loop_on", "Loop (on)", "Loop On"),
    ("loop_continuous", "Loop (continuous)", "Continuous"),
    ("mode_live", "Mode (Live)", "Live"),
    ("mode_preview", "Mode (Preview)", "Preview"),
)

DEFAULT_BUTTON_COLORS: dict[str, str] = {
    "play_stopped": "#2e7d32",
    "play_playing": "#f57c00",
    "play_paused": "#1565c0",
    "stop": "#c62828",
    "mute_off": "#455a64",
    "mute_on": "#546e7a",
    "loop_off": "",
    "loop_on": "#0d47a1",
    "loop_continuous": "#ef6c00",
    "mode_live": "#b71c1c",
    "mode_preview": "#1565c0",
}

_SETTINGS_PREFIX = "appearance"


def _valid_color(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    color = QColor(text)
    return color.name() if color.isValid() else ""


def luma(color: QColor) -> float:
    return 0.2126 * color.redF() + 0.7152 * color.greenF() + 0.0722 * color.blueF()


def contrast_text(color: QColor) -> QColor:
    return QColor("#111111") if luma(color) > 0.6 else QColor("#ffffff")


def mix(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, float(t)))
    return QColor(
        round(a.red() + (b.red() - a.red()) * t),
        round(a.green() + (b.green() - a.green()) * t),
        round(a.blue() + (b.blue() - a.blue()) * t),
    )


def button_stylesheet(color: str) -> str:
    """Stylesheet for a filled status button; empty color means native style."""
    color = _valid_color(color)
    if not color:
        return ""
    base = QColor(color)
    hover = base.lighter(112)
    text = contrast_text(base)
    return (
        f"QPushButton {{ background-color: {base.name()}; color: {text.name()}; font-weight: bold; }}"
        f"QPushButton:hover {{ background-color: {hover.name()}; }}"
        f"QPushButton:disabled {{ background-color: {mix(base, QColor('#808080'), 0.6).name()};"
        f" color: {mix(text, QColor('#808080'), 0.5).name()}; }}"
    )


def windows_accent_color(dark: bool) -> QColor | None:
    """The user's Windows accent color, shaded like Windows does, or None off Windows."""
    if sys.platform != "win32":
        return None
    try:
        import winreg  # Windows-only stdlib module.
    except Exception:
        return None

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Accent",
        ) as key:
            palette, _ = winreg.QueryValueEx(key, "AccentPalette")
        data = bytes(palette)
        if len(data) >= 32:
            # 8 RGBA entries, light -> dark; entry 3 is the base accent.
            index = 1 if dark else 4
            r, g, b = data[index * 4], data[index * 4 + 1], data[index * 4 + 2]
            return QColor(r, g, b)
    except Exception:
        pass

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM") as key:
            value, _ = winreg.QueryValueEx(key, "AccentColor")
        value = int(value) & 0xFFFFFFFF
        color = QColor(value & 0xFF, (value >> 8) & 0xFF, (value >> 16) & 0xFF)
        return color.lighter(135) if dark else color
    except Exception:
        return None


def windows_accent_supported() -> bool:
    return sys.platform == "win32"


@dataclass
class ThemeSettings:
    light: dict[str, str] = field(default_factory=dict)
    dark: dict[str, str] = field(default_factory=dict)
    buttons: dict[str, str] = field(default_factory=dict)
    follow_windows_accent: bool = True

    def copy(self) -> "ThemeSettings":
        return ThemeSettings(
            light=dict(self.light),
            dark=dict(self.dark),
            buttons=dict(self.buttons),
            follow_windows_accent=self.follow_windows_accent,
        )

    def overrides(self, mode: str) -> dict[str, str]:
        return self.dark if mode == MODE_DARK else self.light

    def window_colors(self, mode: str) -> dict[str, QColor]:
        mode = MODE_DARK if mode == MODE_DARK else MODE_LIGHT
        resolved: dict[str, QColor] = {}
        overrides = self.overrides(mode)
        for key, default in _DEFAULT_WINDOW_COLORS[mode].items():
            override = _valid_color(overrides.get(key, ""))
            if override:
                resolved[key] = QColor(override)
                continue
            if key == "accent" and self.follow_windows_accent:
                accent = windows_accent_color(mode == MODE_DARK)
                if accent is not None and accent.isValid():
                    resolved[key] = accent
                    continue
            resolved[key] = QColor(default)
        return resolved

    def button(self, key: str) -> str:
        override = _valid_color(self.buttons.get(key, ""))
        return override or DEFAULT_BUTTON_COLORS.get(key, "")

    def button_style(self, key: str) -> str:
        return button_stylesheet(self.button(key))


_ACTIVE_THEME = ThemeSettings()


def set_active_theme(theme: ThemeSettings) -> None:
    """Record the theme in use so secondary windows can style their buttons from it."""
    global _ACTIVE_THEME
    _ACTIVE_THEME = theme


def active_theme() -> ThemeSettings:
    return _ACTIVE_THEME


def themed_button_style(key: str) -> str:
    return _ACTIVE_THEME.button_style(key)


def default_window_color(mode: str, key: str) -> str:
    mode = MODE_DARK if mode == MODE_DARK else MODE_LIGHT
    return _DEFAULT_WINDOW_COLORS[mode].get(key, "")


def load_theme(settings: Any) -> ThemeSettings:
    theme = ThemeSettings()
    for mode, target in ((MODE_LIGHT, theme.light), (MODE_DARK, theme.dark)):
        for key, _label in WINDOW_COLOR_KEYS:
            value = _valid_color(settings.value(f"{_SETTINGS_PREFIX}/{mode}/{key}", ""))
            if value:
                target[key] = value
    for key, _label, _text in BUTTON_COLOR_KEYS:
        value = _valid_color(settings.value(f"{_SETTINGS_PREFIX}/buttons/{key}", ""))
        if value:
            theme.buttons[key] = value
    raw_follow = settings.value(f"{_SETTINGS_PREFIX}/followWindowsAccent", True)
    if isinstance(raw_follow, str):
        theme.follow_windows_accent = raw_follow.strip().lower() not in ("0", "false", "no", "off")
    else:
        theme.follow_windows_accent = bool(raw_follow)
    return theme


def save_theme(settings: Any, theme: ThemeSettings) -> None:
    for mode, source in ((MODE_LIGHT, theme.light), (MODE_DARK, theme.dark)):
        for key, _label in WINDOW_COLOR_KEYS:
            setting_key = f"{_SETTINGS_PREFIX}/{mode}/{key}"
            value = _valid_color(source.get(key, ""))
            if value:
                settings.setValue(setting_key, value)
            else:
                settings.remove(setting_key)
    for key, _label, _text in BUTTON_COLOR_KEYS:
        setting_key = f"{_SETTINGS_PREFIX}/buttons/{key}"
        value = _valid_color(theme.buttons.get(key, ""))
        if value:
            settings.setValue(setting_key, value)
        else:
            settings.remove(setting_key)
    settings.setValue(f"{_SETTINGS_PREFIX}/followWindowsAccent", bool(theme.follow_windows_accent))
    settings.sync()


if __name__ == "__main__":
    print("This module is a helper and is not meant to be run directly.")
    print("Launch app.py to start JingleAllTheDay.")
    raise SystemExit(1)
