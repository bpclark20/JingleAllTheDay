from __future__ import annotations

from PyQt6.QtGui import QAction, QActionGroup


class MainWindowMenuMixin:
    def _build_menu(self) -> None:
        menu_bar = self.menuBar()
        file_menu = menu_bar.addMenu("File")

        export_db_action = QAction("Export Tag Database...", self)
        export_db_action.triggered.connect(self._on_file_export_tag_database)
        file_menu.addAction(export_db_action)

        import_db_action = QAction("Import Tag Database...", self)
        import_db_action.triggered.connect(self._on_file_import_tag_database)
        file_menu.addAction(import_db_action)

        file_menu.addSeparator()

        export_bundle_action = QAction("Export Library Bundle (Jingles + Tags)...", self)
        export_bundle_action.setToolTip("Copy every jingle and the tag database into one .zip for another machine")
        export_bundle_action.triggered.connect(self._on_file_export_library_bundle)
        file_menu.addAction(export_bundle_action)

        import_bundle_action = QAction("Import Library Bundle...", self)
        import_bundle_action.triggered.connect(self._on_file_import_library_bundle)
        file_menu.addAction(import_bundle_action)

        file_menu.addSeparator()

        rescan_action = QAction("Rescan", self)
        rescan_action.triggered.connect(self._rescan_library)
        file_menu.addAction(rescan_action)

        browse_action = QAction("Choose Samples Folder...", self)
        browse_action.triggered.connect(self._on_browse_folder)
        file_menu.addAction(browse_action)

        file_menu.addSeparator()

        self._offline_cache_backup_action = QAction("Offline Cache Backup...", self)
        self._offline_cache_backup_action.triggered.connect(self._on_file_offline_cache_backup)
        file_menu.addAction(self._offline_cache_backup_action)
        file_menu.aboutToShow.connect(self._update_offline_cache_backup_action_enabled)

        file_menu.addSeparator()

        exit_action = QAction("Exit", self)
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)

        edit_menu = menu_bar.addMenu("Edit")

        edit_jingle_action = QAction("Edit Jingle", self)
        edit_jingle_action.triggered.connect(self._on_edit_jingle)
        edit_menu.addAction(edit_jingle_action)

        edit_menu.addSeparator()

        rename_action = QAction("Rename", self)
        rename_action.triggered.connect(self._on_edit_rename)
        edit_menu.addAction(rename_action)
        self._rename_action = rename_action

        delete_action = QAction("Delete", self)
        delete_action.triggered.connect(self._on_edit_delete)
        edit_menu.addAction(delete_action)
        self._delete_action = delete_action

        edit_menu.addSeparator()

        copy_to_action = QAction("Copy-To", self)
        copy_to_action.triggered.connect(self._on_edit_copy_to)
        edit_menu.addAction(copy_to_action)

        move_to_action = QAction("Move-To", self)
        move_to_action.triggered.connect(self._on_edit_move_to)
        edit_menu.addAction(move_to_action)

        tools_menu = menu_bar.addMenu("Tools")
        options_action = QAction("Options", self)
        options_action.triggered.connect(self._on_open_options)
        tools_menu.addAction(options_action)

        record_jingle_action = QAction("Record Jingle", self)
        record_jingle_action.triggered.connect(self._on_tools_record_jingle)
        tools_menu.addAction(record_jingle_action)

        appearance_menu = tools_menu.addMenu("Appearance")
        self._appearance_action_group = QActionGroup(self)
        self._appearance_action_group.setExclusive(True)

        self._appearance_action_system = QAction("Follow System", self)
        self._appearance_action_system.setCheckable(True)
        self._appearance_action_system.triggered.connect(self._on_appearance_follow_system_triggered)
        self._appearance_action_group.addAction(self._appearance_action_system)
        appearance_menu.addAction(self._appearance_action_system)

        self._appearance_action_light = QAction("Light", self)
        self._appearance_action_light.setCheckable(True)
        self._appearance_action_light.triggered.connect(self._on_appearance_light_triggered)
        self._appearance_action_group.addAction(self._appearance_action_light)
        appearance_menu.addAction(self._appearance_action_light)

        self._appearance_action_dark = QAction("Dark", self)
        self._appearance_action_dark.setCheckable(True)
        self._appearance_action_dark.triggered.connect(self._on_appearance_dark_triggered)
        self._appearance_action_group.addAction(self._appearance_action_dark)
        appearance_menu.addAction(self._appearance_action_dark)

        appearance_menu.addSeparator()
        appearance_options_action = QAction("Appearance Options...", self)
        appearance_options_action.setToolTip("Customize window and button colors")
        appearance_options_action.triggered.connect(self._on_open_appearance_options)
        appearance_menu.addAction(appearance_options_action)

        self._refresh_appearance_action_checks()

        edit_shortcuts_action = QAction("Edit Keyboard Shortcuts...", self)
        edit_shortcuts_action.triggered.connect(self._on_edit_keyboard_shortcuts)
        tools_menu.addAction(edit_shortcuts_action)
        playlists_action = QAction("Playlists", self)
        playlists_action.triggered.connect(self._on_tools_open_playlists)
        tools_menu.addAction(playlists_action)
        tools_menu.addSeparator()
        update_from_folders_action = QAction("Update Categories from Folder Titles", self)
        update_from_folders_action.triggered.connect(self._on_tools_update_categories_from_folders)
        tools_menu.addAction(update_from_folders_action)
        find_duplicates_action = QAction("Find Duplicates", self)
        find_duplicates_action.triggered.connect(self._on_tools_find_duplicates)
        tools_menu.addAction(find_duplicates_action)
        calc_waveforms_action = QAction("Calculate Waveform Previews", self)
        calc_waveforms_action.triggered.connect(self._on_tools_calculate_waveform_previews)
        tools_menu.addAction(calc_waveforms_action)
        clear_all_categories_action = QAction("Clear All Categories", self)
        clear_all_categories_action.triggered.connect(self._on_tools_clear_all_categories)
        tools_menu.addAction(clear_all_categories_action)
        tools_menu.addSeparator()
        self._auto_folder_tags_action = QAction("Auto-tag from Folders on Scan", self)
        self._auto_folder_tags_action.setCheckable(True)
        self._auto_folder_tags_action.setChecked(self._auto_folder_tags)
        self._auto_folder_tags_action.toggled.connect(self._on_auto_folder_tags_toggled)
        tools_menu.addAction(self._auto_folder_tags_action)

        self._auto_generate_waveforms_action = QAction("Auto Generate Waveforms for New Files", self)
        self._auto_generate_waveforms_action.setCheckable(True)
        self._auto_generate_waveforms_action.setChecked(self._auto_generate_waveforms)
        self._auto_generate_waveforms_action.toggled.connect(self._on_auto_generate_waveforms_toggled)
        tools_menu.addAction(self._auto_generate_waveforms_action)

        self._watch_library_changes_action = QAction("Auto-Refresh on Library Changes", self)
        self._watch_library_changes_action.setCheckable(True)
        self._watch_library_changes_action.setChecked(self._watch_library_changes)
        self._watch_library_changes_action.toggled.connect(self._on_watch_library_changes_toggled)
        tools_menu.addAction(self._watch_library_changes_action)

        self._build_server_menu()

        help_menu = menu_bar.addMenu("Help")
        audio_diagnostics_action = QAction("Audio Diagnostics", self)
        audio_diagnostics_action.triggered.connect(self._on_help_audio_diagnostics)
        help_menu.addAction(audio_diagnostics_action)

        about_action = QAction("About", self)
        about_action.triggered.connect(self._on_help_about)
        help_menu.addAction(about_action)

        self._apply_keyboard_shortcuts_to_actions()


if __name__ == "__main__":
    print("This module is a helper and is not meant to be run directly.")
    print("Launch app.py to start JingleAllTheDay.")
    raise SystemExit(1)
