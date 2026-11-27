"""Broadcast Mix window: balance the microphone against jingles in the feed
sent to the Broadcast Device (e.g. VB-CABLE on Windows, a null sink on Linux).

The window owns no audio state. It reads a snapshot from the main window
(``broadcast_mix_state()``) and calls its ``set_broadcast_*`` methods, which
apply the change to the broadcast engine immediately and persist it.
"""

from __future__ import annotations

import math
from typing import Any, Protocol

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from app_helpers import QMediaDevices, _has_qt_multimedia
from broadcast_routing import find_windows_virtual_cable, is_virtual_audio_device_name

_METER_FLOOR_DB = -60.0
_METER_STEPS = 1000


class BroadcastMixController(Protocol):
    def broadcast_mix_state(self) -> dict[str, Any]: ...
    def set_broadcast_mic_gain_percent(self, value: int) -> None: ...
    def set_broadcast_jingle_percent(self, value: int) -> None: ...
    def set_broadcast_mic_muted(self, muted: bool) -> None: ...
    def set_broadcast_mixer_enabled(self, enabled: bool) -> None: ...
    def set_broadcast_output_device(self, device_name: str) -> None: ...
    def _on_open_options(self) -> None: ...
    def _on_help_audio_diagnostics(self) -> None: ...


def _meter_value(level: float) -> int:
    """Map a linear peak (0..1) to meter steps on a -60..0 dBFS scale."""
    if level <= 0.0:
        return 0
    db = 20.0 * math.log10(max(1e-6, min(1.0, level)))
    ratio = (db - _METER_FLOOR_DB) / (0.0 - _METER_FLOOR_DB)
    return int(round(max(0.0, min(1.0, ratio)) * _METER_STEPS))


def _make_meter(tooltip: str) -> QProgressBar:
    meter = QProgressBar()
    meter.setRange(0, _METER_STEPS)
    meter.setTextVisible(False)
    meter.setFixedHeight(12)
    meter.setToolTip(tooltip)
    _set_meter_hot(meter, False)
    return meter


# Above about -3 dBFS the mix is close to clipping (the engine then limits it).
_METER_HOT_VALUE = int(round((1.0 - 3.0 / -_METER_FLOOR_DB) * _METER_STEPS))


def _set_meter_hot(meter: QProgressBar, hot: bool) -> None:
    if meter.property("hot") == hot:
        return
    meter.setProperty("hot", hot)
    color = "#e53935" if hot else "#66bb6a"
    meter.setStyleSheet(
        "QProgressBar { border: 1px solid #455a64; border-radius: 3px; background: #263238; }"
        f"QProgressBar::chunk {{ background-color: {color}; }}"
    )


def _show_level(meter: QProgressBar, level: float) -> None:
    value = _meter_value(level)
    meter.setValue(value)
    _set_meter_hot(meter, value >= _METER_HOT_VALUE)


class BroadcastMixWindow(QDialog):
    def __init__(self, controller: BroadcastMixController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller = controller
        self.setWindowTitle("Broadcast Mix")
        self.setModal(False)
        self.setMinimumWidth(460)

        root = QVBoxLayout(self)

        self._route_label = QLabel()
        self._route_label.setWordWrap(True)
        self._route_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(self._route_label)

        self._mixer_checkbox = QCheckBox("Mix microphone into the Broadcast Device")
        self._mixer_checkbox.setToolTip("Same as Options > Mixer Mode.")
        self._mixer_checkbox.toggled.connect(self._on_mixer_toggled)
        root.addWidget(self._mixer_checkbox)

        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        root.addLayout(grid)

        # Microphone row
        grid.addWidget(QLabel("Microphone"), 0, 0)
        self._mic_slider = QSlider(Qt.Orientation.Horizontal)
        self._mic_slider.setRange(0, 200)
        self._mic_slider.setPageStep(5)
        self._mic_slider.setToolTip("Microphone level in the broadcast mix. 100% is unity gain.")
        self._mic_slider.valueChanged.connect(self._on_mic_changed)
        grid.addWidget(self._mic_slider, 0, 1)
        self._mic_value = QLabel()
        self._mic_value.setFixedWidth(44)
        grid.addWidget(self._mic_value, 0, 2)
        self._mic_mute_btn = QPushButton("Mute Mic")
        self._mic_mute_btn.setCheckable(True)
        self._mic_mute_btn.setToolTip(
            "Silence your microphone in the broadcast mix without changing its level (this session only)."
        )
        self._mic_mute_btn.toggled.connect(self._on_mic_mute_toggled)
        grid.addWidget(self._mic_mute_btn, 0, 3)
        self._mic_meter = _make_meter("Microphone level after gain (-60 to 0 dBFS)")
        grid.addWidget(self._mic_meter, 1, 1, 1, 3)

        # Jingles row
        grid.addWidget(QLabel("Jingles"), 2, 0)
        self._jingle_slider = QSlider(Qt.Orientation.Horizontal)
        self._jingle_slider.setRange(0, 100)
        self._jingle_slider.setPageStep(5)
        self._jingle_slider.setToolTip(
            "Jingle level in the broadcast mix (main list and live-mode sample pads). "
            "Independent of Live Vol, which only changes what you hear locally."
        )
        self._jingle_slider.valueChanged.connect(self._on_jingle_changed)
        grid.addWidget(self._jingle_slider, 2, 1)
        self._jingle_value = QLabel()
        self._jingle_value.setFixedWidth(44)
        grid.addWidget(self._jingle_value, 2, 2)

        # Combined output meter
        grid.addWidget(QLabel("Broadcast out"), 3, 0)
        self._output_meter = _make_meter(
            "Level of the full mix sent to the Broadcast Device (-60 to 0 dBFS). "
            "If it sits in the red, lower the microphone or jingles."
        )
        grid.addWidget(self._output_meter, 3, 1, 1, 3)

        self._hint_label = QLabel()
        self._hint_label.setWordWrap(True)
        self._hint_label.setStyleSheet("color: #ffb74d;")
        root.addWidget(self._hint_label)

        button_row = QHBoxLayout()
        self._use_cable_btn = QPushButton()
        self._use_cable_btn.clicked.connect(self._on_use_cable_clicked)
        button_row.addWidget(self._use_cable_btn)
        self._detected_cable = ""
        button_row.addStretch()
        options_btn = QPushButton("Options…")
        options_btn.clicked.connect(self._on_options_clicked)
        button_row.addWidget(options_btn)
        diagnostics_btn = QPushButton("Setup Help")
        diagnostics_btn.setToolTip("Open Audio Diagnostics with setup steps for this platform.")
        diagnostics_btn.clicked.connect(self._controller._on_help_audio_diagnostics)
        button_row.addWidget(diagnostics_btn)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.close)
        button_row.addWidget(close_btn)
        root.addLayout(button_row)

        self._meter_timer = QTimer(self)
        self._meter_timer.setInterval(50)
        self._meter_timer.timeout.connect(self._update_meters)

    # ------------------------------------------------------------------

    def showEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        self._meter_timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt override
        self._meter_timer.stop()
        super().hideEvent(event)

    def refresh_from_controller(self) -> None:
        state = self._controller.broadcast_mix_state()
        for widget, value in (
            (self._mixer_checkbox, bool(state.get("mixer_enabled"))),
            (self._mic_mute_btn, bool(state.get("mic_muted"))),
        ):
            widget.blockSignals(True)
            widget.setChecked(value)
            widget.blockSignals(False)
        for slider, value in (
            (self._mic_slider, int(state.get("mic_gain_percent", 100))),
            (self._jingle_slider, int(state.get("jingle_percent", 100))),
        ):
            slider.blockSignals(True)
            slider.setValue(value)
            slider.blockSignals(False)
        self._mic_value.setText(f"{self._mic_slider.value()}%")
        self._jingle_value.setText(f"{self._jingle_slider.value()}%")
        self._mic_mute_btn.setText("Mic Muted" if self._mic_mute_btn.isChecked() else "Mute Mic")
        self._mic_mute_btn.setStyleSheet(
            "QPushButton { background-color: #b71c1c; color: white; font-weight: bold; }"
            if self._mic_mute_btn.isChecked()
            else ""
        )
        self._refresh_route_text(state)
        self._update_meters()

    # ------------------------------------------------------------------

    def _refresh_route_text(self, state: dict[str, Any]) -> None:
        mic = str(state.get("microphone_device") or "").strip() or "System default"
        broadcast = str(state.get("broadcast_device") or "").strip()
        live = str(state.get("live_device") or "").strip() or "System default"
        self._route_label.setText(
            f"<b>Microphone:</b> {mic}<br>"
            f"<b>Broadcast Device:</b> {broadcast or '(not set — mix follows Live Device)'}<br>"
            f"<b>Local monitor (Live):</b> {live}"
        )

        hints: list[str] = []
        if not state.get("backend_available"):
            hints.append("The PortAudio backend (sounddevice) is unavailable, so mixing can't run.")
        if not state.get("mixer_enabled"):
            hints.append("Microphone mixing is off; only jingles reach the Broadcast Device.")
        elif not str(state.get("engine_input_device") or "").strip():
            hints.append("The microphone isn't capturing yet. Check Options > Microphone.")
        if not state.get("separate_broadcast_route"):
            hints.append(
                "No separate Broadcast Device is set, so main-list jingles follow Live Vol instead of the Jingles slider."
            )
        elif broadcast and not is_virtual_audio_device_name(broadcast):
            hints.append("The Broadcast Device doesn't look like a virtual cable/sink.")
        if state.get("preview_mode"):
            hints.append("Preview mode is on: main-list jingles are not sent to the Broadcast Device.")
        self._hint_label.setText("\n".join(hints))
        self._hint_label.setVisible(bool(hints))

        self._detected_cable = self._find_cable_output()
        show_cable = bool(self._detected_cable) and (
            broadcast.casefold() != self._detected_cable.casefold()
        )
        self._use_cable_btn.setText(f"Use {self._detected_cable} as Broadcast Device")
        self._use_cable_btn.setVisible(show_cable)

    @staticmethod
    def _find_cable_output() -> str:
        if not _has_qt_multimedia:
            return ""
        try:
            names = [device.description().strip() for device in QMediaDevices.audioOutputs()]
        except Exception:
            return ""
        return find_windows_virtual_cable(names)

    def _update_meters(self) -> None:
        state = self._controller.broadcast_mix_state()
        _show_level(self._mic_meter, float(state.get("mic_level", 0.0)))
        _show_level(self._output_meter, float(state.get("output_level", 0.0)))

    # ------------------------------------------------------------------

    def _on_mixer_toggled(self, checked: bool) -> None:
        self._controller.set_broadcast_mixer_enabled(checked)
        self.refresh_from_controller()

    def _on_mic_changed(self, value: int) -> None:
        self._controller.set_broadcast_mic_gain_percent(value)
        self._mic_value.setText(f"{value}%")

    def _on_jingle_changed(self, value: int) -> None:
        self._controller.set_broadcast_jingle_percent(value)
        self._jingle_value.setText(f"{value}%")

    def _on_mic_mute_toggled(self, checked: bool) -> None:
        self._controller.set_broadcast_mic_muted(checked)
        self.refresh_from_controller()

    def _on_use_cable_clicked(self) -> None:
        if self._detected_cable:
            self._controller.set_broadcast_output_device(self._detected_cable)
            self.refresh_from_controller()

    def _on_options_clicked(self) -> None:
        self._controller._on_open_options()
        self.refresh_from_controller()


if __name__ == "__main__":
    print("This module is a helper and is not meant to be run directly.")
    print("Launch app.py to start JingleAllTheDay.")
    raise SystemExit(1)
