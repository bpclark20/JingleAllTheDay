from __future__ import annotations

import ctypes
import hashlib
import os
import sys
import time
import wave
from pathlib import Path
from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication

from media_tools import probe_duration_seconds as _ffprobe_duration_seconds

_has_qt_multimedia = False
QAudioOutput: Any = None
QMediaDevices: Any = None
QMediaPlayer: Any = None
try:
    from PyQt6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer

    _has_qt_multimedia = True
except ModuleNotFoundError:
    pass

_has_pynput = False
_pynput_keyboard: Any | None = None
try:
    from pynput import keyboard as _pynput_keyboard  # type: ignore[import-not-found]

    _has_pynput = True
except Exception:
    _pynput_keyboard = None

_has_windows_native_hotkeys = sys.platform == "win32"
_WM_HOTKEY = 0x0312
_MOD_NOREPEAT = 0x4000
_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004

_HERE = Path(sys._MEIPASS) if hasattr(sys, "_MEIPASS") else Path(__file__).resolve().parent  # type: ignore[attr-defined]
SAMPLE_PAD_BLOCKSIZE_OPTIONS = (1024, 512, 384, 256, 224, 192, 128, 64)
RESERVED_INTERNAL_TAG_RECENT = "Recent"
RESERVED_INTERNAL_TAG_RECORDING = "JADR"
_RESERVED_INTERNAL_TAGS = {
    RESERVED_INTERNAL_TAG_RECENT.casefold(),
    RESERVED_INTERNAL_TAG_RECORDING.casefold(),
}
APPEARANCE_MODE_SYSTEM = "system"
APPEARANCE_MODE_LIGHT = "light"
APPEARANCE_MODE_DARK = "dark"
APPEARANCE_MODES = (
    APPEARANCE_MODE_SYSTEM,
    APPEARANCE_MODE_LIGHT,
    APPEARANCE_MODE_DARK,
)


def coerce_appearance_mode(value: Any) -> str:
    text = str(value).strip().lower()
    if text in APPEARANCE_MODES:
        return text
    return APPEARANCE_MODE_SYSTEM


def _palette_luma(color: QColor) -> float:
    red = color.redF()
    green = color.greenF()
    blue = color.blueF()
    return (0.2126 * red) + (0.7152 * green) + (0.0722 * blue)


def is_system_dark_mode(app: QApplication) -> bool:
    style_hints = app.styleHints()
    color_scheme_attr = getattr(style_hints, "colorScheme", None)
    if callable(color_scheme_attr):
        try:
            color_scheme = color_scheme_attr()
            dark_member = getattr(Qt.ColorScheme, "Dark", None)
            light_member = getattr(Qt.ColorScheme, "Light", None)
            if dark_member is not None and color_scheme == dark_member:
                return True
            if light_member is not None and color_scheme == light_member:
                return False
        except Exception:
            pass

    # Fallback for environments where style hints are unavailable or ambiguous.
    window_color = app.palette().color(QPalette.ColorRole.Window)
    return _palette_luma(window_color) < 0.5


def resolved_appearance_mode(app: QApplication, configured_mode: str) -> str:
    mode = coerce_appearance_mode(configured_mode)
    if mode != APPEARANCE_MODE_SYSTEM:
        return mode
    return APPEARANCE_MODE_DARK if is_system_dark_mode(app) else APPEARANCE_MODE_LIGHT


def _build_palette(colors: dict[str, QColor]) -> QPalette:
    """Build an application palette from resolved theme colors."""
    from theme_colors import contrast_text, mix

    window = colors["window"]
    text = colors["text"]
    base = colors["base"]
    is_dark = _palette_luma(window) < 0.5
    disabled_text = mix(text, window, 0.45)
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, window)
    palette.setColor(QPalette.ColorRole.WindowText, text)
    palette.setColor(QPalette.ColorRole.Base, base)
    palette.setColor(QPalette.ColorRole.AlternateBase, colors["alternate_base"])
    palette.setColor(
        QPalette.ColorRole.ToolTipBase,
        QColor(60, 60, 60) if is_dark else QColor(255, 255, 220),
    )
    palette.setColor(
        QPalette.ColorRole.ToolTipText,
        QColor(232, 232, 232) if is_dark else QColor(25, 25, 25),
    )
    palette.setColor(QPalette.ColorRole.Text, text)
    palette.setColor(QPalette.ColorRole.Button, colors["button"])
    palette.setColor(QPalette.ColorRole.ButtonText, colors["button_text"])
    palette.setColor(QPalette.ColorRole.PlaceholderText, mix(text, base, 0.4))
    palette.setColor(
        QPalette.ColorRole.BrightText,
        QColor(255, 86, 86) if is_dark else QColor(180, 0, 0),
    )
    accent = colors["accent"]
    palette.setColor(QPalette.ColorRole.Link, accent.lighter(130) if is_dark else accent)
    palette.setColor(QPalette.ColorRole.Highlight, accent)
    palette.setColor(QPalette.ColorRole.HighlightedText, contrast_text(accent))
    accent_role = getattr(QPalette.ColorRole, "Accent", None)
    if accent_role is not None:
        palette.setColor(accent_role, accent)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, disabled_text)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, disabled_text)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, disabled_text)
    return palette


def _app_stylesheet(colors: dict[str, QColor]) -> str:
    """App-wide stylesheet (menus, buttons, inputs, sliders) from resolved theme colors."""
    from theme_colors import contrast_text, mix

    window = colors["window"]
    text = colors["text"]
    base = colors["base"]
    button = colors["button"]
    button_text = colors["button_text"]
    accent = colors["accent"]
    accent_text = contrast_text(accent)
    is_dark = _palette_luma(window) < 0.5

    def shift(color: QColor, amount: int) -> str:
        return (color.lighter(100 + amount) if is_dark else color.darker(100 + amount)).name()

    border = mix(button, text, 0.28).name()
    disabled_bg = mix(button, window, 0.5).name()
    disabled_fg = mix(button_text, window, 0.5).name()
    disabled_border = mix(button, text, 0.14).name()
    menubar_bg = window.name() if is_dark else window.darker(103).name()
    menu_bg = shift(window, 4) if is_dark else base.name()
    return (
        f"QMenuBar {{ background-color: {menubar_bg}; color: {text.name()}; }}"
        f"QMenuBar::item {{ background: transparent; color: {text.name()}; }}"
        f"QMenuBar::item:selected {{ background-color: {shift(window, 12)}; }}"
        f"QMenu {{ background-color: {menu_bg}; color: {text.name()}; border: 1px solid {border}; }}"
        f"QMenu::item:selected {{ background-color: {accent.name()}; color: {accent_text.name()}; }}"
        "QPushButton, QToolButton {"
        f" background-color: {button.name()}; color: {button_text.name()}; border: 1px solid {border};"
        "}"
        f"QPushButton:hover, QToolButton:hover {{ background-color: {shift(button, 18 if is_dark else 5)}; }}"
        f"QPushButton:pressed, QToolButton:pressed {{ background-color: {shift(button, 37 if is_dark else 10)}; }}"
        f"QPushButton:focus, QToolButton:focus {{ border: 1px solid {accent.name()}; }}"
        "QPushButton:disabled, QToolButton:disabled {"
        f" background-color: {disabled_bg}; color: {disabled_fg}; border: 1px solid {disabled_border};"
        "}"
        "QLineEdit, QComboBox, QAbstractSpinBox {"
        f" background-color: {base.name()}; color: {text.name()}; border: 1px solid {border};"
        f" selection-background-color: {accent.name()}; selection-color: {accent_text.name()};"
        "}"
        "QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus {"
        f" border: 1px solid {accent.name()};"
        "}"
        "QLineEdit:disabled, QComboBox:disabled, QAbstractSpinBox:disabled {"
        f" background-color: {disabled_bg}; color: {disabled_fg}; border: 1px solid {disabled_border};"
        "}"
        f"QLineEdit[placeholderText]:not(:focus) {{ color: {mix(text, base, 0.4).name()}; }}"
        "QToolTip {"
        + (
            " background-color: #2f2f2f; color: #f2f2f2; border: 1px solid #555;"
            if is_dark
            else " background-color: #ffffdd; color: #1a1a1a; border: 1px solid #b9b9b9;"
        )
        + "}"
    )


def apply_windows_titlebar_theme(window: Any, use_dark_titlebar: bool) -> None:
    if sys.platform != "win32":
        return
    try:
        hwnd = int(window.winId())
    except Exception:
        return

    try:
        dwmapi = ctypes.windll.dwmapi
    except Exception:
        return

    # Windows 10/11: 20 is current immersive dark mode attribute, 19 is legacy fallback.
    attrs = (20, 19)
    value = ctypes.c_int(1 if use_dark_titlebar else 0)
    size = ctypes.sizeof(value)
    applied = False
    for attr in attrs:
        try:
            result = int(dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), size))
        except Exception:
            continue
        if result == 0:
            applied = True
            break

    if not applied:
        return

    # Force non-client redraw so title bar updates immediately.
    try:
        user32 = ctypes.windll.user32
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_NOZORDER = 0x0004
        SWP_NOACTIVATE = 0x0010
        SWP_FRAMECHANGED = 0x0020
        user32.SetWindowPos(
            hwnd,
            0,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )
    except Exception:
        pass


def apply_app_appearance_mode(app: QApplication, configured_mode: str, theme: Any = None) -> str:
    """Apply palette + stylesheet for the resolved mode; *theme* is a ThemeSettings."""
    from theme_colors import ThemeSettings

    effective_mode = resolved_appearance_mode(app, configured_mode)
    if effective_mode != APPEARANCE_MODE_DARK:
        effective_mode = APPEARANCE_MODE_LIGHT
    if not isinstance(theme, ThemeSettings):
        theme = ThemeSettings()
    colors = theme.window_colors(effective_mode)
    app.setPalette(_build_palette(colors))
    app.setStyleSheet(_app_stylesheet(colors))
    return effective_mode


def ensure_qt_logging_rules() -> None:
    """Suppress noisy Qt internal warnings from multimedia backend teardown."""
    suppress_rules = [
        "qt.core.qobject.connect.warning=false",
        "qt.multimedia.ffmpeg.warning=false",
    ]
    current = os.environ.get("QT_LOGGING_RULES", "").strip()
    existing = [part.strip() for part in current.split(";") if part.strip()]
    merged = list(existing)
    for rule in suppress_rules:
        if rule not in merged:
            merged.append(rule)
    os.environ["QT_LOGGING_RULES"] = ";".join(merged)


def apply_windows_taskbar_icon(window: Any) -> None:
    if sys.platform != "win32":
        return
    try:
        icon_source = Path(sys.executable) if getattr(sys, "frozen", False) else (_HERE / "icon.ico")
        if not icon_source.exists():
            return
        hwnd = int(window.winId())
        shell32 = ctypes.windll.shell32
        user32 = ctypes.windll.user32
        large = ctypes.c_void_p()
        small = ctypes.c_void_p()
        extracted = shell32.ExtractIconExW(str(icon_source), 0, ctypes.byref(large), ctypes.byref(small), 1)
        if extracted <= 0:
            return
        WM_SETICON = 0x0080
        ICON_SMALL = 0
        ICON_BIG = 1
        GCLP_HICON = -14
        GCLP_HICONSM = -34
        if small.value:
            user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, small.value)
            user32.SetClassLongPtrW(hwnd, GCLP_HICONSM, small.value)
        if large.value:
            user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, large.value)
            user32.SetClassLongPtrW(hwnd, GCLP_HICON, large.value)
    except Exception:
        # Taskbar icon integration is optional; never block app startup on it.
        return


def runtime_app_dir() -> Path:
    """Return the folder where the running app is located."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def normalize_tags(raw: str | list[str] | tuple[str, ...] | None) -> list[str]:
    if raw is None:
        return []

    if isinstance(raw, str):
        pieces = raw.replace(";", ",").split(",")
    else:
        pieces = [str(item) for item in raw]

    out: list[str] = []
    seen: set[str] = set()
    for piece in pieces:
        tag = piece.strip()
        if not tag:
            continue
        key = tag.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(tag)
    return out


def tags_to_text(tags: list[str]) -> str:
    return ", ".join(tags)


def normalize_search_text(text: str) -> str:
    """Casefold and keep only letters/digits, so "Can't" and "cant" compare equal."""
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def search_matches(query: str, fields: list[str]) -> bool:
    """True if the query matches any field, ignoring case and punctuation/spacing."""
    normalized_query = normalize_search_text(query)
    if not normalized_query:
        # Query was only punctuation/whitespace: fall back to a plain case-insensitive match.
        plain_query = query.strip().casefold()
        return any(plain_query in field.casefold() for field in fields)
    return any(normalized_query in normalize_search_text(field) for field in fields)


def merge_tags(existing: list[str], incoming: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for tag in [*existing, *incoming]:
        clean = tag.strip()
        if not clean:
            continue
        key = clean.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(clean)
    return out


def remove_tags(existing: list[str], incoming: list[str]) -> list[str]:
    remove_keys = {tag.casefold() for tag in incoming}
    if not remove_keys:
        return list(existing)
    return [tag for tag in existing if tag.casefold() not in remove_keys]


def is_reserved_internal_tag(tag: str) -> bool:
    return tag.strip().casefold() in _RESERVED_INTERNAL_TAGS


def sanitize_user_tags(tags: list[str]) -> tuple[list[str], list[str]]:
    clean: list[str] = []
    rejected: list[str] = []
    for tag in normalize_tags(tags):
        if is_reserved_internal_tag(tag):
            rejected.append(tag)
            continue
        clean.append(tag)
    return clean, rejected


def coerce_recent_window_days(value: Any, default: int = 14) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = int(default)
    return max(1, min(3650, parsed))


def now_epoch_seconds() -> int:
    return max(0, int(time.time()))


def coerce_volume_percent(value: Any, default: int = 100) -> int:
    try:
        percent = int(round(float(value)))
    except (TypeError, ValueError):
        percent = default
    return max(0, min(100, percent))


def chip_palette_for_tag_seed(tag_seed: str) -> tuple[str, str, str]:
    palettes = [
        ("#3b2f6b", "#5a4a96", "#4a3a82"),
        ("#204d4f", "#2f7073", "#296063"),
        ("#5a3e2b", "#7f5a3d", "#6d4f36"),
        ("#2f4f2f", "#4c7a4c", "#3f683f"),
        ("#5c2f4f", "#844571", "#6f3d60"),
        ("#2f3f6a", "#455d99", "#3a5185"),
        ("#4f4a2a", "#7a7340", "#686234"),
        ("#4a2f2f", "#734646", "#613b3b"),
    ]
    digest = hashlib.sha1(tag_seed.casefold().encode("utf-8")).digest()
    idx = digest[0] % len(palettes)
    return palettes[idx]


def format_size_label(total_bytes: int) -> str:
    size = float(max(0, total_bytes))
    units = ["B", "KB", "MB", "GB", "TB"]
    unit_idx = 0
    while size >= 1000.0 and unit_idx < len(units) - 1:
        size /= 1000.0
        unit_idx += 1

    if unit_idx == 0:
        return f"{int(size)}{units[unit_idx]}"
    return f"{size:.2f}{units[unit_idx]}"


def format_duration_hms(total_seconds: float) -> str:
    sec = max(0, int(round(total_seconds)))
    hours, rem = divmod(sec, 3600)
    minutes, seconds = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def probe_duration_seconds(path: Path) -> float:
    suffix = path.suffix.lower()
    if suffix in {".wav", ".wave"}:
        try:
            with wave.open(str(path), "rb") as w:
                frames = w.getnframes()
                rate = w.getframerate()
                if rate > 0:
                    return float(frames) / float(rate)
        except (wave.Error, OSError):
            pass
    return _ffprobe_duration_seconds(path) or 0.0


def _coerce_sample_pad_blocksize(value: Any) -> int:
    try:
        parsed = int(value) if value is not None else 128
    except (TypeError, ValueError):
        parsed = 128
    if parsed in SAMPLE_PAD_BLOCKSIZE_OPTIONS:
        return parsed
    return 128


def _coerce_sample_pad_streaming_min_seconds(value: Any) -> int:
    try:
        parsed = int(value) if value is not None else 120
    except (TypeError, ValueError):
        parsed = 120
    return max(0, min(3600, parsed))


def _normalize_recording_wav_subtype(value: Any) -> str:
    candidate = str(value or "").strip().upper().replace("-", "_")
    if candidate == "PCM24":
        candidate = "PCM_24"
    elif candidate == "PCM16":
        candidate = "PCM_16"
    elif candidate in {"FLOAT32", "PCM_FLOAT"}:
        candidate = "FLOAT"
    if candidate not in {"PCM_16", "PCM_24", "FLOAT"}:
        return "PCM_16"
    return candidate


if __name__ == "__main__":
    print("This module is a helper and is not meant to be run directly.")
    print("Launch app.py to start JingleAllTheDay.")
    raise SystemExit(1)
