"""Main-window Output channel strip: volume fader, stereo meter, Live/Preview and Mute."""

from __future__ import annotations

import math
from typing import Callable

from PyQt6 import QtCore, QtGui, QtWidgets

from mixer_widgets import DbScaleWidget, PeakMeterWidget, meter_color_for_level
from theme_colors import contrast_text, mix

_METER_W = 12
_SCALE_W = 28
_SLIDER_W = 24
_GAP = 4
_LANE_W = _METER_W * 2 + _SCALE_W + _SLIDER_W + _GAP * 3


def volume_percent_to_db_text(value: int) -> str:
    if value <= 0:
        return "-inf dB"
    db = 20.0 * math.log10(max(0.001, float(value) / 100.0))
    return f"{db:.1f} dB"


class _StripLane(QtWidgets.QWidget):
    """Meters, dB scale and fader, laid out by hand so the lane can shrink freely.

    Fixed-height children inside a layout would pin the lane's minimum height to its
    current height, so the strip could grow with the window but never shrink back.
    """

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedWidth(_LANE_W)
        self.setMinimumHeight(120)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Expanding)
        height = 220
        self.meter_left = PeakMeterWidget(height, "#42a5f5", self)
        self.meter_left.setToolTip("Output Left (click to reset peak hold)")
        self.meter_right = PeakMeterWidget(height, "#90caf9", self)
        self.meter_right.setToolTip("Output Right (click to reset peak hold)")
        self.db_scale = DbScaleWidget(height, self)
        self.slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Vertical, self)
        self.slider.setRange(0, 100)
        self.slider.setPageStep(5)
        self.slider.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)

    def sizeHint(self) -> QtCore.QSize:
        return QtCore.QSize(_LANE_W, 260)

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        height = max(80, self.height())
        x = 0
        for meter in (self.meter_left, self.meter_right):
            meter.set_strip_height(height)
            meter.setGeometry(x, 0, _METER_W, height)
            x += _METER_W + _GAP
        self.db_scale.set_strip_height(height)
        self.db_scale.setGeometry(x, 0, _SCALE_W, height)
        x += _SCALE_W + _GAP
        self.slider.setGeometry(x, 0, _SLIDER_W, height)


class MainOutputStrip(QtWidgets.QFrame):
    """Vertical Output channel strip shown beside the main jingle table."""

    def __init__(
        self,
        meter_source: Callable[[], tuple[float, float]],
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("mainOutputStrip")
        self.setFixedWidth(_LANE_W + 28)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Expanding)
        self._meter_source = meter_source
        self._meter_base_color = "#42a5f5"

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        self.title_label = QtWidgets.QLabel("Output")
        self.title_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        title_font = self.title_label.font()
        title_font.setBold(True)
        self.title_label.setFont(title_font)
        layout.addWidget(self.title_label)

        self.mode_label = QtWidgets.QLabel("Live Vol")
        self.mode_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.mode_label)

        self._lane = _StripLane()
        layout.addWidget(self._lane, 1, QtCore.Qt.AlignmentFlag.AlignHCenter)
        self.volume_slider = self._lane.slider
        self.meter_left = self._lane.meter_left
        self.meter_right = self._lane.meter_right
        self.db_scale = self._lane.db_scale
        self.volume_slider.sliderMoved.connect(self._show_drag_feedback)

        self.value_label = QtWidgets.QLabel("100%")
        self.value_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.value_label)

        self.mode_button = QtWidgets.QPushButton("Live")
        self.mode_button.setCheckable(True)
        self.mode_button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.mode_button.setMinimumHeight(28)
        layout.addWidget(self.mode_button)

        self.mute_button = QtWidgets.QPushButton("Mute")
        self.mute_button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.mute_button.setMinimumHeight(28)
        layout.addWidget(self.mute_button)

        self._meter_timer = QtCore.QTimer(self)
        self._meter_timer.setInterval(40)
        self._meter_timer.timeout.connect(self._refresh_meters)
        self._meter_timer.start()

    def apply_theme(self, colors: dict[str, QtGui.QColor]) -> None:
        background = colors["strip_bg"]
        border = colors["strip_border"]
        accent = colors["accent"]
        foreground = contrast_text(background)
        label = mix(foreground, background, 0.25)
        dim = mix(foreground, background, 0.5)
        self.setStyleSheet(
            "#mainOutputStrip {"
            f" border: 1px solid {border.name()}; border-radius: 4px; background: {background.name()};"
            "}"
        )
        self.title_label.setStyleSheet(f"color: {foreground.name()};")
        self.mode_label.setStyleSheet(f"color: {label.name()};")
        self.value_label.setStyleSheet(f"color: {label.name()};")
        self.db_scale.set_colors(label, dim, label)
        self._meter_base_color = accent.name()

    def _refresh_meters(self) -> None:
        window = self.window()
        if not self.isVisible() or (window is not None and window.isMinimized()):
            return
        try:
            left, right = self._meter_source()
        except Exception:
            left, right = 0.0, 0.0
        left = max(0.0, min(1.0, float(left)))
        right = max(0.0, min(1.0, float(right)))
        self.meter_left.set_level(left)
        self.meter_left.set_bar_color(meter_color_for_level(left, self._meter_base_color))
        self.meter_right.set_level(right)
        self.meter_right.set_bar_color(meter_color_for_level(right, self._meter_base_color))

    def _show_drag_feedback(self, value: int) -> None:
        slider = self.volume_slider
        point = slider.mapToGlobal(QtCore.QPoint(slider.width() + 8, max(8, slider.height() // 2)))
        QtWidgets.QToolTip.showText(point, f"{int(value)}%  ({volume_percent_to_db_text(int(value))})", slider)


if __name__ == "__main__":
    print("This module is a helper and is not meant to be run directly.")
    print("Launch app.py to start JingleAllTheDay.")
    raise SystemExit(1)
