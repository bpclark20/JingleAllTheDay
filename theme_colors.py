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
        "accent": "#2a70d0",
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
        "accent": "#4270d6",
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


MIN_TEXT_CONTRAST = 4.5  # WCAG AA for normal text.
_DARK_TEXT = "#111111"
_LIGHT_TEXT = "#ffffff"


def _channel_linear(value: float) -> float:
    return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4


def relative_luminance(color: QColor) -> float:
    return (
        0.2126 * _channel_linear(color.redF())
        + 0.7152 * _channel_linear(color.greenF())
        + 0.0722 * _channel_linear(color.blueF())
    )


def contrast_ratio(a: QColor, b: QColor) -> float:
    la, lb = relative_luminance(a), relative_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def contrast_text(color: QColor) -> QColor:
    """Near-black or white, whichever reads better on *color*."""
    dark, light = QColor(_DARK_TEXT), QColor(_LIGHT_TEXT)
    return dark if contrast_ratio(dark, color) >= contrast_ratio(light, color) else light


def ensure_readable(text: QColor, *backgrounds: QColor, minimum: float = MIN_TEXT_CONTRAST) -> QColor:
    """Keep *text* if it meets *minimum* contrast on every background, else pick black/white."""
    if not backgrounds:
        return text
    if min(contrast_ratio(text, bg) for bg in backgrounds) >= minimum:
        return text
    candidates = (QColor(_DARK_TEXT), QColor(_LIGHT_TEXT))
    return max(candidates, key=lambda c: min(contrast_ratio(c, bg) for bg in backgrounds))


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
        # Whatever the overrides or template, text must stay readable.
        resolved["text"] = ensure_readable(
            resolved["text"], resolved["window"], resolved["base"], resolved["alternate_base"]
        )
        resolved["button_text"] = ensure_readable(resolved["button_text"], resolved["button"])
        return resolved

    def apply_template(self, template: "ThemeTemplate") -> None:
        """Replace all custom colors with *template*'s (accent following is kept)."""
        self.light = dict(template.light)
        self.dark = dict(template.dark)
        self.buttons = dict(template.buttons)

    def button(self, key: str) -> str:
        override = _valid_color(self.buttons.get(key, ""))
        return override or DEFAULT_BUTTON_COLORS.get(key, "")

    def button_style(self, key: str) -> str:
        return button_stylesheet(self.button(key))


@dataclass(frozen=True)
class ThemeTemplate:
    name: str
    description: str
    light: dict[str, str] = field(default_factory=dict)
    dark: dict[str, str] = field(default_factory=dict)
    buttons: dict[str, str] = field(default_factory=dict)


# Every template sets full Light and Dark sets with AA-contrast text, and button
# colors dark/saturated enough for white (or black) labels. ensure_readable() is a
# second line of defence. Templates that leave "accent" out keep the Windows accent.
THEME_TEMPLATES: tuple[ThemeTemplate, ...] = (
    ThemeTemplate("Default", "Built-in colors; accent follows Windows when enabled."),
    ThemeTemplate(
        "High Contrast",
        "Maximum contrast: pure backgrounds, bold text and strong button colors.",
        light={
            "window": "#ffffff", "base": "#ffffff", "alternate_base": "#ececec",
            "text": "#000000", "button": "#e0e0e0", "button_text": "#000000",
            "accent": "#0040c0", "strip_bg": "#f2f2f2", "strip_border": "#000000",
        },
        dark={
            "window": "#000000", "base": "#000000", "alternate_base": "#1a1a1a",
            "text": "#ffffff", "button": "#262626", "button_text": "#ffffff",
            "accent": "#ffd400", "strip_bg": "#0a0a0a", "strip_border": "#ffffff",
        },
        buttons={
            "play_stopped": "#006b1f", "play_playing": "#b34700", "play_paused": "#0033a0",
            "stop": "#b00000", "mute_off": "#333333", "mute_on": "#000000",
            "loop_on": "#0033a0", "loop_continuous": "#b34700",
            "mode_live": "#b00000", "mode_preview": "#0033a0",
        },
    ),
    ThemeTemplate(
        "Ocean",
        "Cool blues and teals.",
        light={
            "window": "#eef4f8", "base": "#ffffff", "alternate_base": "#e3eef5",
            "text": "#102a3a", "button": "#dbe8f1", "button_text": "#102a3a",
            "accent": "#0b6fa4", "strip_bg": "#dde9f2", "strip_border": "#9bb7cb",
        },
        dark={
            "window": "#0f1c26", "base": "#0a141b", "alternate_base": "#13232f",
            "text": "#dcecf5", "button": "#1b3242", "button_text": "#e6f2f9",
            "accent": "#3fa9d8", "strip_bg": "#0b1820", "strip_border": "#2a4a60",
        },
        buttons={
            "play_stopped": "#00796b", "play_playing": "#e65100", "play_paused": "#01579b",
            "stop": "#c62828", "mute_off": "#37596e", "mute_on": "#50728a",
            "loop_on": "#01579b", "loop_continuous": "#ef6c00",
            "mode_live": "#b71c1c", "mode_preview": "#0277bd",
        },
    ),
    ThemeTemplate(
        "Forest",
        "Muted greens and earth tones.",
        light={
            "window": "#f1f4ee", "base": "#ffffff", "alternate_base": "#e8eee3",
            "text": "#1d2a1a", "button": "#e0e8da", "button_text": "#1d2a1a",
            "accent": "#3f7d3a", "strip_bg": "#e2e9dc", "strip_border": "#a3b59a",
        },
        dark={
            "window": "#172015", "base": "#10170f", "alternate_base": "#1c271a",
            "text": "#e2ebdc", "button": "#26351f", "button_text": "#e8f0e2",
            "accent": "#7cbf6b", "strip_bg": "#121a10", "strip_border": "#3a5232",
        },
        buttons={
            "play_stopped": "#2e7d32", "play_playing": "#a15c00", "play_paused": "#33691e",
            "stop": "#a52a2a", "mute_off": "#4e5d44", "mute_on": "#637459",
            "loop_on": "#33691e", "loop_continuous": "#a15c00",
            "mode_live": "#a52a2a", "mode_preview": "#2f6b5e",
        },
    ),
    ThemeTemplate(
        "Sunset",
        "Warm oranges, plums and sand.",
        light={
            "window": "#fbf3ec", "base": "#ffffff", "alternate_base": "#f7e9dc",
            "text": "#2e1a12", "button": "#f2e1d2", "button_text": "#2e1a12",
            "accent": "#c4501e", "strip_bg": "#f3e4d6", "strip_border": "#cfa98c",
        },
        dark={
            "window": "#221713", "base": "#1a110e", "alternate_base": "#2a1c17",
            "text": "#f4e4d8", "button": "#3a2620", "button_text": "#f8eae0",
            "accent": "#f08a4b", "strip_bg": "#1c120f", "strip_border": "#5a3a2c",
        },
        buttons={
            "play_stopped": "#2e7d32", "play_playing": "#c63d12", "play_paused": "#6a1b9a",
            "stop": "#b71c1c", "mute_off": "#5d4037", "mute_on": "#795548",
            "loop_on": "#6a1b9a", "loop_continuous": "#c63d12",
            "mode_live": "#b71c1c", "mode_preview": "#6a1b9a",
        },
    ),
    ThemeTemplate(
        "Slate",
        "Neutral grey-blue, low saturation, easy on the eyes.",
        light={
            "window": "#eceff4", "base": "#ffffff", "alternate_base": "#e5e9f0",
            "text": "#242933", "button": "#dde2ea", "button_text": "#242933",
            "accent": "#5e81ac", "strip_bg": "#e1e6ee", "strip_border": "#a8b2c2",
        },
        dark={
            "window": "#2e3440", "base": "#242933", "alternate_base": "#333a47",
            "text": "#eceff4", "button": "#3b4252", "button_text": "#eceff4",
            "accent": "#88c0d0", "strip_bg": "#242933", "strip_border": "#4c566a",
        },
        buttons={
            "play_stopped": "#4f7a3a", "play_playing": "#a65c1a", "play_paused": "#4c6a92",
            "stop": "#a5393f", "mute_off": "#4c566a", "mute_on": "#616e88",
            "loop_on": "#4c6a92", "loop_continuous": "#a65c1a",
            "mode_live": "#a5393f", "mode_preview": "#4c6a92",
        },
    ),
)


def template_by_name(name: str) -> ThemeTemplate | None:
    return next((t for t in THEME_TEMPLATES if t.name == name), None)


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
