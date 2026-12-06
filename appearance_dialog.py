"""Tools > Appearance > Appearance Options: window colors and button-state colors."""

from __future__ import annotations

from typing import Callable

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from theme_colors import (
    BUTTON_COLOR_KEYS,
    DEFAULT_BUTTON_COLORS,
    MODE_DARK,
    MODE_LIGHT,
    WINDOW_COLOR_KEYS,
    THEME_TEMPLATES,
    ThemeSettings,
    contrast_text,
    windows_accent_color,
    windows_accent_supported,
)


def _swatch_style(color: QColor | None) -> str:
    if color is None or not color.isValid():
        return ""
    return (
        f"QPushButton {{ background-color: {color.name()}; color: {contrast_text(color).name()};"
        " border: 1px solid #808080; font-family: monospace; }"
    )


class AppearanceOptionsDialog(QDialog):
    def __init__(
        self,
        theme: ThemeSettings,
        current_mode: str,
        on_apply: Callable[[ThemeSettings], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Appearance Options")
        self.setMinimumWidth(520)
        self._theme = theme.copy()
        self._on_apply = on_apply
        self._window_swatches: dict[str, QPushButton] = {}
        self._window_notes: dict[str, QLabel] = {}
        self._button_swatches: dict[str, QPushButton] = {}
        self._button_previews: dict[str, QPushButton] = {}

        root = QVBoxLayout(self)

        template_row = QHBoxLayout()
        template_row.addWidget(QLabel("Template:"))
        self._template_combo = QComboBox()
        for template in THEME_TEMPLATES:
            self._template_combo.addItem(template.name, template.name)
            self._template_combo.setItemData(
                self._template_combo.count() - 1, template.description, Qt.ItemDataRole.ToolTipRole
            )
        self._template_combo.currentIndexChanged.connect(self._on_template_selected)
        template_row.addWidget(self._template_combo, 1)
        load_template_btn = QPushButton("Load Template")
        load_template_btn.setToolTip(
            "Replace all window and button colors (Light and Dark) with the selected template"
        )
        load_template_btn.clicked.connect(self._on_load_template)
        template_row.addWidget(load_template_btn)
        root.addLayout(template_row)
        self._template_desc = QLabel()
        self._template_desc.setStyleSheet("color: gray;")
        self._template_desc.setWordWrap(True)
        root.addWidget(self._template_desc)
        self._on_template_selected()

        tabs = QTabWidget()
        tabs.addTab(self._build_window_tab(current_mode), "Window")
        tabs.addTab(self._build_buttons_tab(), "Buttons")
        root.addWidget(tabs)

        bottom = QHBoxLayout()
        reset_all_btn = QPushButton("Reset All to Defaults")
        reset_all_btn.setToolTip("Clear every custom color (Light, Dark and buttons)")
        reset_all_btn.clicked.connect(self._on_reset_all)
        bottom.addWidget(reset_all_btn)
        bottom.addStretch(1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Apply
        )
        buttons.accepted.connect(self._on_ok)
        buttons.rejected.connect(self.reject)
        apply_btn = buttons.button(QDialogButtonBox.StandardButton.Apply)
        if apply_btn is not None:
            apply_btn.clicked.connect(self._apply)
        bottom.addWidget(buttons)
        root.addLayout(bottom)

        self._refresh_all()

    # ------------------------------------------------------------------
    # Window tab
    # ------------------------------------------------------------------

    def _build_window_tab(self, current_mode: str) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Edit colors for:"))
        self._mode_combo = QComboBox()
        self._mode_combo.addItem("Light mode", MODE_LIGHT)
        self._mode_combo.addItem("Dark mode", MODE_DARK)
        self._mode_combo.setCurrentIndex(1 if current_mode == MODE_DARK else 0)
        self._mode_combo.currentIndexChanged.connect(self._refresh_window_rows)
        mode_row.addWidget(self._mode_combo)
        mode_row.addStretch(1)
        layout.addLayout(mode_row)

        grid = QGridLayout()
        grid.setColumnStretch(0, 1)
        for row, (key, label) in enumerate(WINDOW_COLOR_KEYS):
            grid.addWidget(QLabel(label), row, 0)
            swatch = QPushButton()
            swatch.setFixedWidth(96)
            swatch.setToolTip("Click to choose a color")
            swatch.clicked.connect(lambda _checked=False, k=key: self._on_pick_window_color(k))
            grid.addWidget(swatch, row, 1)
            reset_btn = QPushButton("Default")
            reset_btn.clicked.connect(lambda _checked=False, k=key: self._on_reset_window_color(k))
            grid.addWidget(reset_btn, row, 2)
            note = QLabel()
            note.setStyleSheet("color: gray;")
            grid.addWidget(note, row, 3)
            self._window_swatches[key] = swatch
            self._window_notes[key] = note
        layout.addLayout(grid)

        self._follow_accent_check = QCheckBox("Follow Windows accent color")
        self._follow_accent_check.setToolTip(
            "Use the accent color from Windows Settings > Personalization > Colors for "
            "selection and highlights, unless you set a custom Accent above."
        )
        self._follow_accent_check.setChecked(self._theme.follow_windows_accent)
        self._follow_accent_check.toggled.connect(self._on_follow_accent_toggled)
        self._follow_accent_check.setVisible(windows_accent_supported())
        layout.addWidget(self._follow_accent_check)

        hint = QLabel("Light and Dark mode keep separate color sets.")
        hint.setStyleSheet("color: gray;")
        layout.addWidget(hint)
        layout.addStretch(1)
        return page

    def _edit_mode(self) -> str:
        return str(self._mode_combo.currentData() or MODE_LIGHT)

    def _refresh_window_rows(self) -> None:
        mode = self._edit_mode()
        resolved = self._theme.window_colors(mode)
        overrides = self._theme.overrides(mode)
        accent_available = windows_accent_color(mode == MODE_DARK) is not None
        for key, swatch in self._window_swatches.items():
            color = resolved[key]
            swatch.setText(color.name())
            swatch.setStyleSheet(_swatch_style(color))
            note = self._window_notes[key]
            if overrides.get(key):
                note.setText("custom")
            elif key == "accent" and self._theme.follow_windows_accent and accent_available:
                note.setText("Windows accent")
            else:
                note.setText("")

    def _on_pick_window_color(self, key: str) -> None:
        mode = self._edit_mode()
        current = self._theme.window_colors(mode)[key]
        chosen = QColorDialog.getColor(current, self, f"Choose {dict(WINDOW_COLOR_KEYS)[key]}")
        if not chosen.isValid():
            return
        self._theme.overrides(mode)[key] = chosen.name()
        self._refresh_window_rows()

    def _on_reset_window_color(self, key: str) -> None:
        self._theme.overrides(self._edit_mode()).pop(key, None)
        self._refresh_window_rows()

    def _on_follow_accent_toggled(self, checked: bool) -> None:
        self._theme.follow_windows_accent = bool(checked)
        self._refresh_window_rows()

    # ------------------------------------------------------------------
    # Buttons tab
    # ------------------------------------------------------------------

    def _build_buttons_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        grid = QGridLayout()
        grid.setColumnStretch(0, 1)
        for row, (key, label, preview_text) in enumerate(BUTTON_COLOR_KEYS):
            grid.addWidget(QLabel(label), row, 0)
            preview = QPushButton(preview_text)
            preview.setFixedWidth(120)
            preview.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            preview.setToolTip("Preview")
            grid.addWidget(preview, row, 1)
            swatch = QPushButton()
            swatch.setFixedWidth(96)
            swatch.setToolTip("Click to choose a color")
            swatch.clicked.connect(lambda _checked=False, k=key: self._on_pick_button_color(k))
            grid.addWidget(swatch, row, 2)
            reset_btn = QPushButton("Default")
            reset_btn.clicked.connect(lambda _checked=False, k=key: self._on_reset_button_color(k))
            grid.addWidget(reset_btn, row, 3)
            self._button_previews[key] = preview
            self._button_swatches[key] = swatch
        layout.addLayout(grid)
        hint = QLabel("Text color and hover shade are picked automatically for readability.")
        hint.setStyleSheet("color: gray;")
        layout.addWidget(hint)
        layout.addStretch(1)
        return page

    def _refresh_button_rows(self) -> None:
        for key, swatch in self._button_swatches.items():
            color_text = self._theme.button(key)
            if color_text:
                color = QColor(color_text)
                swatch.setText(color.name())
                swatch.setStyleSheet(_swatch_style(color))
            else:
                swatch.setText("Native")
                swatch.setStyleSheet("")
            self._button_previews[key].setStyleSheet(self._theme.button_style(key))

    def _on_pick_button_color(self, key: str) -> None:
        initial = QColor(self._theme.button(key) or DEFAULT_BUTTON_COLORS.get(key) or "#808080")
        label = next((lbl for k, lbl, _t in BUTTON_COLOR_KEYS if k == key), key)
        chosen = QColorDialog.getColor(initial, self, f"Choose color: {label}")
        if not chosen.isValid():
            return
        self._theme.buttons[key] = chosen.name()
        self._refresh_button_rows()

    def _on_reset_button_color(self, key: str) -> None:
        self._theme.buttons.pop(key, None)
        self._refresh_button_rows()

    # ------------------------------------------------------------------

    def _refresh_all(self) -> None:
        self._refresh_window_rows()
        self._refresh_button_rows()

    def _on_template_selected(self) -> None:
        template = THEME_TEMPLATES[max(0, self._template_combo.currentIndex())]
        self._template_desc.setText(
            f"{template.description} Text colors are checked for readability automatically."
        )

    def _on_load_template(self) -> None:
        template = THEME_TEMPLATES[max(0, self._template_combo.currentIndex())]
        self._theme.apply_template(template)
        self._refresh_all()

    def _on_reset_all(self) -> None:
        follow = self._follow_accent_check.isChecked()
        self._theme = ThemeSettings(follow_windows_accent=follow)
        self._refresh_all()

    def _apply(self) -> None:
        self._on_apply(self._theme.copy())

    def _on_ok(self) -> None:
        self._apply()
        self.accept()


if __name__ == "__main__":
    print("This module is a helper and is not meant to be run directly.")
    print("Launch app.py to start JingleAllTheDay.")
    raise SystemExit(1)
