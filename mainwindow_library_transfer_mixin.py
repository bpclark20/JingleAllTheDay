"""File > Export/Import Library Bundle: move jingles + tags to another machine.

The file work lives in library_bundle.py; this mixin handles prompts,
progress and swapping the running app over to the imported library.
"""

from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox, QProgressDialog

import library_bundle as _bundle


def _format_bytes(value: int) -> str:
    size = float(max(0, value))
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024.0 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "bytes" else f"{size:.2f} {unit}"
        size /= 1024.0
    return f"{size:.2f} GB"


class MainWindowLibraryTransferMixin:
    def _run_with_progress(
        self,
        title: str,
        work: Callable[[_bundle.ProgressFn, threading.Event], Any],
        *,
        cancellable: bool = True,
    ) -> Any:
        """Run *work* on a worker thread behind a modal progress dialog.

        Returns its result, or re-raises its exception (BundleCancelled when
        the user pressed Cancel).
        """
        cancel = threading.Event()
        lock = threading.Lock()
        state: dict[str, Any] = {"done": 0, "total": 0, "label": "Starting…"}
        outcome: dict[str, Any] = {}

        def progress(done: int, total: int, label: str) -> None:
            with lock:
                state["done"], state["total"], state["label"] = done, total, label

        def runner() -> None:
            try:
                outcome["result"] = work(progress, cancel)
            except BaseException as exc:  # noqa: BLE001 - re-raised on the UI thread
                outcome["error"] = exc

        dialog = QProgressDialog(state["label"], "Cancel" if cancellable else "", 0, 1000, self)
        dialog.setWindowTitle(title)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setMinimumDuration(0)
        dialog.setMinimumWidth(520)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        if not cancellable:
            dialog.setCancelButton(None)
        dialog.canceled.connect(cancel.set)
        dialog.show()

        thread = threading.Thread(target=runner, name=f"jatd-{title}", daemon=True)
        thread.start()
        while thread.is_alive():
            with lock:
                done, total, label = state["done"], state["total"], state["label"]
            dialog.setValue(int(done * 1000 / total) if total > 0 else 0)
            if cancel.is_set():
                label = "Cancelling…"
            elif total > 10_000:  # byte counts (not file counts): show sizes
                label = f"{label}\n{_format_bytes(done)} of {_format_bytes(total)}"
            dialog.setLabelText(label)
            QApplication.processEvents()
            time.sleep(0.03)
        dialog.close()
        dialog.deleteLater()

        if "error" in outcome:
            raise outcome["error"]
        return outcome.get("result")

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------

    def _on_file_export_library_bundle(self) -> None:
        if self._samples_dir is None:
            QMessageBox.information(self, "Export Library", "Choose a samples folder first.")
            return
        root = self._samples_dir
        files = self._scan_audio_files(root)
        if not files:
            QMessageBox.information(self, "Export Library", "There are no jingles in the current library.")
            return
        total = sum(path.stat().st_size for path in files if path.exists())

        default_name = f"JingleAllTheDay-Library-{time.strftime('%Y-%m-%d')}.zip"
        target_str, _ = QFileDialog.getSaveFileName(
            self,
            "Export Library Bundle",
            str(Path.home() / default_name),
            "Library Bundle (*.zip)",
        )
        if not target_str:
            return
        target = Path(target_str)
        if target.suffix.lower() != ".zip":
            target = target.with_suffix(".zip")

        try:
            free = shutil.disk_usage(target.parent).free
        except OSError:
            free = -1
        if 0 <= free < total + 50 * 1024 * 1024:
            QMessageBox.warning(
                self,
                "Not Enough Space",
                f"The bundle needs about {_format_bytes(total)}, but only {_format_bytes(free)} is free there.",
            )
            return

        self._store.save()
        store_entries = list(self._store.iter_entries())
        store_meta = self._store.meta_snapshot()
        try:
            summary: _bundle.BundleSummary = self._run_with_progress(
                "Export Library",
                lambda progress, cancel: _bundle.export_library_bundle(
                    root, files, store_entries, store_meta, target, self._app_version, progress, cancel
                ),
            )
        except _bundle.BundleCancelled:
            self._status.showMessage("Library export cancelled.")
            return
        except (_bundle.BundleError, OSError) as exc:
            QMessageBox.critical(self, "Export Failed", f"Could not export the library.\n\n{exc}")
            self._status.showMessage("Library export failed.")
            return

        QMessageBox.information(
            self,
            "Export Complete",
            f"Exported {summary.file_count} jingles ({_format_bytes(summary.total_bytes)}) "
            f"and tags for {summary.tagged_count} of them to:\n\n{target}\n\n"
            "On the other machine, use File > Import Library Bundle.",
        )
        self._status.showMessage(f"Exported library bundle: {target.name}")

    # ------------------------------------------------------------------
    # Import
    # ------------------------------------------------------------------

    def _on_file_import_library_bundle(self) -> None:
        source_str, _ = QFileDialog.getOpenFileName(
            self,
            "Import Library Bundle",
            str(Path.home()),
            "Library Bundle (*.zip);;All Files (*)",
        )
        if not source_str:
            return
        bundle_path = Path(source_str)

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            manifest = _bundle.read_bundle_manifest(bundle_path)
        except _bundle.BundleError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Import Failed", str(exc))
            return
        QApplication.restoreOverrideCursor()
        bundle_files = len(manifest["files"])
        bundle_bytes = _bundle.bundle_total_bytes(manifest)
        bundle_tagged = len(manifest["tag_database"].get("items", {}))

        # An existing library (files and/or tags) is only ever replaced on request.
        old_root = self._samples_dir
        old_files = self._scan_audio_files(old_root) if old_root is not None else []
        replacing = bool(old_files) or self._store.entry_count() > 0
        if replacing:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("Replace Current Library?")
            location = f" in:\n{old_root}" if old_root is not None else "."
            box.setText(
                "This machine already has a jingle library.\n\n"
                f"Importing will permanently DELETE the current {len(old_files)} jingle file(s){location}\n\n"
                f"and replace the current tag database ({self._store.entry_count()} entries) with the bundle's "
                f"{bundle_files} jingles ({_format_bytes(bundle_bytes)})."
            )
            box.setInformativeText(
                "Only audio files in the library are deleted; other files there are left alone. "
                "The old files are removed only after the import has finished successfully."
            )
            replace_btn = box.addButton("Delete and Replace", QMessageBox.ButtonRole.DestructiveRole)
            cancel_btn = box.addButton("Cancel Import", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(cancel_btn)
            box.exec()
            if box.clickedButton() is not replace_btn:
                self._status.showMessage("Library import cancelled.")
                return

        destination = self._ask_import_destination(old_root if replacing else None, bundle_bytes)
        if destination is None:
            self._status.showMessage("Library import cancelled.")
            return

        # Release anything holding the old files open, and stop watching them.
        self._on_stop_clicked()
        self.stop_all_sample_pad_playback()
        if self._player is not None:
            self._player.setSource(QUrl())
        if self._broadcast_player is not None:
            self._broadcast_player.setSource(QUrl())
        self._refresh_library_watcher_paths([])

        try:
            payload = self._run_with_progress(
                "Import Library",
                lambda progress, cancel: _bundle.extract_library_bundle(
                    bundle_path, manifest, destination, progress, cancel
                ),
            )
        except _bundle.BundleCancelled:
            self._refresh_library_watcher_paths([record.path for record in self._records])
            QMessageBox.information(
                self, "Import Cancelled", "Import cancelled. Your current library was not changed."
            )
            return
        except (_bundle.BundleError, OSError) as exc:
            self._refresh_library_watcher_paths([record.path for record in self._records])
            QMessageBox.critical(
                self,
                "Import Failed",
                f"Could not import the library. Your current library was not changed.\n\n{exc}",
            )
            return

        # Files are in place: switch the tag database and library folder over.
        self._store.replace_with_payload(payload)
        self._store.save()
        self._samples_dir = destination
        self._save_samples_dir()

        failures: list[str] = []
        if replacing and old_root is not None and old_files:
            failures = self._run_with_progress(
                "Removing Previous Library",
                lambda progress, cancel: _bundle.delete_library_files(old_root, old_files, progress, cancel),
                cancellable=False,
            )

        self._records = []
        self._rescan_library()

        message = (
            f"Imported {bundle_files} jingles ({_format_bytes(bundle_bytes)}) with tags for "
            f"{bundle_tagged} of them into:\n\n{destination}"
        )
        if replacing:
            message += f"\n\nRemoved {len(old_files) - len(failures)} previous jingle file(s)."
        if failures:
            shown = "\n".join(failures[:10])
            more = f"\n…and {len(failures) - 10} more." if len(failures) > 10 else ""
            QMessageBox.warning(
                self,
                "Import Complete (with warnings)",
                f"{message}\n\nSome previous files could not be removed:\n{shown}{more}",
            )
        else:
            QMessageBox.information(self, "Import Complete", message)
        self._status.showMessage(f"Imported library bundle: {bundle_path.name}")

    def _ask_import_destination(self, old_root: Path | None, needed_bytes: int) -> Path | None:
        start = str(Path.home())
        while True:
            selected = QFileDialog.getExistingDirectory(
                self,
                "Choose an EMPTY Folder for the Imported Jingles",
                start,
            )
            if not selected:
                return None
            folder = Path(selected)
            start = str(folder)
            problem = ""
            if not folder.is_dir():
                problem = "Please choose an existing folder."
            elif not _bundle.is_folder_empty(folder):
                problem = (
                    "That folder isn't empty. Choose (or create) an empty folder; the jingles are "
                    "copied into it with their original subfolders."
                )
            elif old_root is not None and (folder == old_root or old_root in folder.parents):
                problem = (
                    "That folder is inside the library being replaced. Choose a folder outside:\n"
                    f"{old_root}"
                )
            else:
                try:
                    free = shutil.disk_usage(folder).free
                except OSError:
                    free = -1
                if 0 <= free < needed_bytes + 50 * 1024 * 1024:
                    problem = (
                        f"Not enough free space there: the jingles need {_format_bytes(needed_bytes)}, "
                        f"but only {_format_bytes(free)} is free."
                    )
            if not problem:
                return folder
            QMessageBox.warning(self, "Choose Another Folder", problem)


if __name__ == "__main__":
    print("This module is a helper and is not meant to be run directly.")
    print("Launch app.py to start JingleAllTheDay.")
    raise SystemExit(1)
