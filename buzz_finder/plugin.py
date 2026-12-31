"""Customize the Buzz 1.4.5 transcript viewer for the lecture workflow."""

import importlib.util
import logging
from bisect import bisect_right
from dataclasses import replace
from functools import wraps
from html import escape
from pathlib import Path

from PyQt6.QtCore import QProcess, Qt, QUrl
from PyQt6.QtGui import QDesktopServices, QPalette, QTextCursor, QTextFormat
from PyQt6.QtMultimedia import QMediaPlayer
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QMenu,
    QMessageBox, QStackedWidget, QStyle, QTextBrowser, QTextEdit, QToolButton, QToolTip,
)

from buzz.model_loader import ModelType, TranscriptionModel, WhisperModelSize
from buzz.plugins.base import BuzzPlugin, PluginMetadata
from buzz.settings.settings import Settings
from buzz.transcriber.transcriber import OutputFormat, Task
from buzz.widgets.audio_player import AudioPlayer
from buzz.widgets.main_window import MainWindow
from buzz.widgets import transcription_tasks_table_widget as tasks_table
from buzz.widgets.transcription_viewer import transcription_viewer_widget
from buzz.widgets.transcription_viewer.export_transcription_menu import ExportTranscriptionMenu
from buzz.widgets.transcription_viewer.transcription_view_mode_tool_button import ViewMode
from buzz.widgets.transcription_viewer.transcription_segments_editor_widget import (
    Column,
    TimeStampEditorDelegate,
)

LOGGER = logging.getLogger(__name__)
PLUGIN_ID = "buzz_finder"


def load_sibling(name):
    spec = importlib.util.spec_from_file_location(
        f"buzz_local_{name}", Path(__file__).with_name(f"{name}.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


reading = load_sibling("transcript_layout")
task_list = load_sibling("task_list")


class CompactTimestampDelegate(TimeStampEditorDelegate):
    def displayText(self, value, locale):
        if value is None:
            return ""
        return super().displayText(value, locale).split(".", 1)[0]


class StreamingAudioPlayer(AudioPlayer):
    def __init__(self, file_path):
        self._pending_seek = None
        super().__init__(file_path)
        self.media_player.seekableChanged.connect(self._play_pending_seek)

    def _init_sounddevice(self, file_path):
        # Use Buzz's streaming Qt backend instead of decoding the whole file to RAM.
        self._sd_player = None
        self._use_sd = False

    def play_from(self, position):
        if self.invalid_media:
            return
        if not self.media_player.isSeekable():
            self._pending_seek = position
            return
        self._pending_seek = None
        self.clear_range()
        self.set_position(position)
        self.media_player.play()
        LOGGER.info("Started streaming playback from paragraph at %d ms", position)

    def _play_pending_seek(self, seekable):
        if seekable and self._pending_seek is not None:
            self.play_from(self._pending_seek)

    def stop(self):
        self._pending_seek = None
        super().stop()


def compact_viewer(viewer, toolbar):
    table = viewer.table_widget
    delegate = CompactTimestampDelegate(table)
    delegate.timestamp_editing.connect(table.timestamp_being_edited.emit)
    metrics = table.fontMetrics()
    width = metrics.horizontalAdvance("00:00:00") + 16
    table.setItemDelegateForColumn(Column.START.value, delegate)
    table.setColumnWidth(Column.START.value, width)
    table.hideColumn(Column.END.value)
    table.resizeEvent(None)

    for action in toolbar.actions():
        widget = toolbar.widgetForAction(action)
        if widget is not None and widget.objectName() == "speaker_identification_button":
            action.setVisible(False)
            break
    table.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
    viewer.view_mode_tool_button.speakers_action.setVisible(False)


def reading_segments(viewer):
    return [
        (segment.start_time, segment.end_time, segment.text)
        for segment in viewer.transcription_service.get_transcription_segments(
            transcription_id=viewer.transcription.id_as_uuid
        )
    ]


def edit_role_names(viewer, roles):
    dialog = QDialog(viewer)
    dialog.setWindowTitle("발화자 역할 지정")
    form = QFormLayout(dialog)
    editors = {}
    for number in sorted({number for _, number in roles["anchors"] if number != "0"}, key=int):
        field = QComboBox(dialog)
        field.setEditable(True)
        default = f"발화자 {number}"
        field.addItems([default, "강사", "진행", "조교", "학생", "영상·예문"])
        field.setCurrentText(roles["names"].get(number, default))
        form.addRow(default, field)
        editors[number] = field
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return {
        number: text for number, field in editors.items()
        if (text := field.currentText().strip()) and text != f"발화자 {number}"
    }


def play_from_paragraph(viewer, link):
    value = link.path()
    if link.scheme() != "buzz-start" or not value.isdecimal():
        return
    player = viewer.current_media_player
    if player is None or getattr(player, "invalid_media", False):
        return
    position = int(value)
    if isinstance(player, StreamingAudioPlayer):
        player.play_from(position)
        return

    player.clear_range()
    player.set_position(position)
    if player.media_player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
        player.toggle_playback()
    LOGGER.info("Started playback from paragraph at %d ms", position)


class ParagraphBrowser(QTextBrowser):
    def __init__(self, viewer):
        super().__init__(viewer)
        self.setObjectName("linked_transcript_paragraphs")
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.anchorClicked.connect(lambda url: play_from_paragraph(viewer, url))
        self.paragraph_starts = []
        self.active_paragraph = -1

    def set_paragraphs(self, paragraphs):
        self.paragraph_starts = [start for start, _, _ in paragraphs]
        self.active_paragraph = -1
        self.setExtraSelections([])
        self.setHtml("\n".join(
            f'<p><a href="buzz-start:{start}">[{reading.clock(start)}]</a> {escape(label)}'
            f'<br>{escape(text)}</p>'
            for start, label, text in paragraphs
        ))

    def highlight_playback(self, position):
        index = bisect_right(self.paragraph_starts, position) - 1
        if self.active_paragraph == index:
            return
        self.active_paragraph = index
        if index < 0:
            self.setExtraSelections([])
            return

        selection = QTextEdit.ExtraSelection()
        selection.cursor = QTextCursor(self.document().findBlockByNumber(index))
        selection.cursor.movePosition(
            QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor
        )
        background = self.palette().color(QPalette.ColorRole.Highlight)
        background.setAlpha(46)
        selection.format.setBackground(background)
        selection.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
        self.setExtraSelections([selection])


def add_txt_delivery(viewer, toolbar, txt_path, save_txt, text_for_view):
    button = QToolButton(toolbar)
    button.setObjectName("transcript_txt_delivery")
    button.setText("TXT 전달")
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
    button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
    button.setToolTip("첨부할 TXT 파일을 Finder에서 선택합니다")

    def reveal_txt():
        path = txt_path if txt_path is not None and txt_path.is_file() else save_txt()
        if path is None:
            return
        started, _ = QProcess.startDetached("/usr/bin/open", ["-R", str(path.absolute())])
        if not started:
            QMessageBox.warning(viewer, "TXT 전달", "Finder에서 TXT 파일을 선택할 수 없습니다.")

    def copy_text():
        QApplication.clipboard().setText(text_for_view())
        QToolTip.showText(button.mapToGlobal(button.rect().bottomLeft()), "전사 텍스트를 복사했습니다", button)

    menu = QMenu(button)
    menu.addAction("Finder에서 TXT 선택", reveal_txt)
    menu.addAction("전사 텍스트 복사", copy_text)
    button.setMenu(menu)
    button.clicked.connect(reveal_txt)
    toolbar.addWidget(button)


def add_reading_view(viewer, toolbar, media, folder):
    roles = reading.read_roles(media)
    plain_text = viewer.text_display_box
    browser = ParagraphBrowser(viewer)
    table = viewer.table_widget
    # Keep a single player below both the paragraph browser and the editor table.
    transcript_panel = QStackedWidget()
    viewer.media_splitter.replaceWidget(0, transcript_panel)
    transcript_panel.addWidget(table)
    transcript_panel.addWidget(browser)
    viewer.media_splitter.setStretchFactor(0, 1)

    player = viewer.current_media_player
    if player is not None:
        update_editor = viewer.on_audio_player_position_ms_changed
        player.position_ms_changed.disconnect(update_editor)

        def update_playback_position(position):
            if viewer.view_mode == ViewMode.TEXT:
                browser.highlight_playback(position)
            else:
                update_editor(position)

        player.position_ms_changed.connect(update_playback_position)

    original_reset = viewer.reset_view

    def text_for_view():
        return reading.render(reading_segments(viewer), reading.read_roles(media))

    txt_path = media.with_suffix(".txt") if media is not None else None
    if folder is not None and txt_path is not None:
        txt_path = folder / txt_path.name

    def save_txt():
        default = txt_path if txt_path is not None else Path("transcript.txt")
        path, _ = QFileDialog.getSaveFileName(viewer, "문단 TXT 저장", str(default), "텍스트 파일 (*.txt)")
        if not path:
            return None
        destination = Path(path)
        try:
            reading.replace_text(destination, text_for_view())
        except OSError as error:
            QMessageBox.warning(viewer, "문단 TXT 저장", str(error))
            return None
        return destination

    def grouped_reset():
        if viewer.view_mode != ViewMode.TEXT:
            transcript_panel.setCurrentWidget(table)
            viewer.text_display_box = plain_text
            original_reset()
            return

        viewer.text_display_box = browser
        plain_text.hide()
        viewer.speaker_filter_frame.hide()
        viewer.loop_controls_frame.hide()
        viewer.current_segment_frame.hide()
        transcript_panel.setCurrentWidget(browser)
        viewer.media_splitter.show()
        if player is not None:
            player.show()
        roles.update(reading.read_roles(media))
        browser.set_paragraphs(list(reading.paragraphs(reading_segments(viewer), roles)))
        if player is not None and player.position_ms > 0:
            browser.highlight_playback(player.position_ms)
        if viewer.search_text:
            viewer.perform_search()

    viewer.reset_view = grouped_reset
    viewer.view_mode_tool_button.menu().actions()[0].setText("문단 보기")
    viewer.view_mode_tool_button.menu().actions()[2].setText("자막 편집·재생")

    export_menu = viewer.findChild(ExportTranscriptionMenu)
    if export_menu:
        text_action = next(action for action in export_menu.text_actions if action.text().startswith("TXT "))
        text_action.setText("TXT - 시작시간·문단")
        export_menu.speaker_docx_action.setVisible(False)
        export_menu.triggered.disconnect(export_menu.on_menu_triggered)

        def export_action(action):
            if action == text_action:
                save_txt()
            else:
                export_menu.on_menu_triggered(action)

        export_menu.triggered.connect(export_action)

    add_txt_delivery(viewer, toolbar, txt_path, save_txt, text_for_view)

    if media is not None and media.is_file():
        button = QToolButton(toolbar)
        button.setObjectName("transcript_speaker_roles")
        button.setText("발화자 역할")
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        menu = QMenu(button)
        button.setMenu(menu)
        button.clicked.connect(button.showMenu)

        def save_roles():
            reading.write_roles(media, roles)
            reading.replace_text(media.with_suffix(".txt"), text_for_view())
            viewer.on_view_mode_changed(ViewMode.TEXT)

        def rename_roles():
            roles.update(reading.read_roles(media))
            names = edit_role_names(viewer, roles)
            if names is not None:
                roles["names"] = ({"0": "참여자"} if roles.get("source") == "local_audio" else {}) | names
                save_roles()

        def attach_reference():
            path, _ = QFileDialog.getOpenFileName(viewer, "같은 녹음의 삼성 전사본 연결", "", "텍스트 파일 (*.txt)")
            if path:
                segments = reading_segments(viewer)
                try:
                    reference = reading.parse_samsung(Path(path), max(end for _, end, _ in segments))
                    names = edit_role_names(viewer, reference)
                    if names is not None:
                        reference["names"] = names
                        roles.update(reference)
                        save_roles()
                except (OSError, ValueError) as error:
                    QMessageBox.warning(viewer, "삼성 전사본 연결", str(error))

        menu.addAction("같은 녹음의 삼성 TXT 연결…", attach_reference)
        change_action = menu.addAction("역할 이름 지정…", rename_roles)
        menu.aboutToShow.connect(
            lambda: change_action.setEnabled(any(number != "0" for _, number in reading.read_roles(media)["anchors"]))
        )
        toolbar.addWidget(button)
    viewer.on_view_mode_changed(ViewMode.TEXT)


def show_in_finder(viewer, folder):
    if folder.is_dir() and QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
        LOGGER.info("Opened transcription folder in Finder: %s", folder)
    else:
        QMessageBox.warning(viewer, "Finder에서 열기", "이 전사의 폴더를 열 수 없습니다.")


def project_watch_preferences(preferences, project):
    options = replace(
        preferences.file_transcription_options,
        model=TranscriptionModel(ModelType.WHISPER_CPP, WhisperModelSize.LARGEV3TURBO),
        task=Task.TRANSCRIBE,
        word_level_timings=False,
        extract_speech=False,
        enable_llm_translation=False,
        output_formats={OutputFormat.TXT, OutputFormat.SRT},
    )
    return replace(
        preferences,
        enabled=True,
        input_directory=str(project / ".runtime/queue"),
        output_directory=str(project / "transcripts"),
        file_transcription_options=options,
        delete_processed_files=False,
    )


def install_file_import(project):
    load_preferences = MainWindow.load_preferences
    open_file_transcriber = MainWindow.open_file_transcriber_widget

    @wraps(load_preferences)
    def load(window, settings):
        preferences = load_preferences(window, settings)
        if window.plugin_manager.enabled.get(PLUGIN_ID, False):
            preferences.folder_watch = project_watch_preferences(preferences.folder_watch, project)
        return preferences

    @wraps(open_file_transcriber)
    def import_files(window, file_paths=None, url=None):
        if not file_paths or url or not window.plugin_manager.enabled.get(PLUGIN_ID, False):
            return open_file_transcriber(window, file_paths, url)

        preferences = project_watch_preferences(window.folder_watcher.preferences, project)
        if not preferences.file_transcription_options.model.get_local_model_path():
            QMessageBox.warning(window, "자동 전사", "설치된 Large-V3-Turbo 모델을 찾을 수 없습니다.")
            return
        window.folder_watcher.set_preferences(preferences)
        process = QProcess(window)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)

        def finished(code, status):
            output = bytes(process.readAllStandardOutput()).decode("utf-8", errors="replace").strip()
            process.deleteLater()
            if code == 0 and status == QProcess.ExitStatus.NormalExit:
                window.statusBar().showMessage("녹음을 자동 전사 대기열에 추가했습니다", 4000)
            else:
                window.statusBar().clearMessage()
                QMessageBox.warning(window, "자동 전사", output or "녹음을 대기열에 추가할 수 없습니다.")

        def start_failed(error):
            if error == QProcess.ProcessError.FailedToStart:
                window.statusBar().clearMessage()
                QMessageBox.warning(window, "자동 전사", process.errorString())
                process.deleteLater()

        process.finished.connect(finished)
        process.errorOccurred.connect(start_failed)
        window.statusBar().showMessage("녹음을 준비하는 중입니다")
        process.start("/usr/bin/python3", [str(project / "watch.py"), "submit", "--", *file_paths])

    MainWindow.load_preferences = load
    MainWindow.open_file_transcriber_widget = import_files


def simplify_columns():
    """Hide the constant columns once. The header menu can bring them back."""
    settings = Settings()
    marker = "buzz_finder/simplified-columns"
    if settings.settings.value(marker) is not None:
        return
    settings.begin_group(Settings.Key.TRANSCRIPTION_TASKS_TABLE_COLUMN_VISIBILITY)
    for column in ("model", "task", "date_completed"):
        settings.settings.setValue(column, False)
    settings.end_group()
    settings.begin_group(Settings.Key.TRANSCRIPTION_TASKS_TABLE_COLUMN_WIDTHS)
    settings.settings.setValue("status", 240)
    settings.end_group()
    settings.settings.setValue(marker, True)


def install_task_list():
    table_class = tasks_table.TranscriptionTasksTableWidget
    original = table_class.__init__

    @wraps(original)
    def create(table, parent=None):
        manager = getattr(parent, "plugin_manager", None)
        if manager is None or not manager.enabled.get(PLUGIN_ID, False):
            original(table, parent)
            return
        simplify_columns()
        # The table creates its own model, so substitute the class only while it does.
        original_model = tasks_table.QSqlTableModel
        tasks_table.QSqlTableModel = task_list.ActiveFirstModel
        try:
            original(table, parent)
        finally:
            tasks_table.QSqlTableModel = original_model
        task_list.customize(table, tasks_table.Column.STATUS.value)

    table_class.__init__ = create


class FinderPlugin(BuzzPlugin):
    metadata = PluginMetadata(
        id=PLUGIN_ID,
        name="Finder에서 열기",
        description="전사 화면에서 녹음과 자막이 들어 있는 폴더를 엽니다.",
    )

    def __init__(self):
        original = MainWindow.open_transcription_viewer
        if getattr(original, "_buzz_finder", False):
            return

        install_task_list()
        location = Path(__file__).with_name("project-path")
        if location.is_file():
            project = Path(location.read_text(encoding="utf-8"))
            if (project / "watch.py").is_file():
                install_file_import(project)

        @wraps(original)
        def open_viewer(window, transcription):
            if not window.plugin_manager.enabled.get(PLUGIN_ID, False):
                return original(window, transcription)

            media = Path(transcription.file) if transcription.file else None
            folder = Path(transcription.output_folder) if transcription.output_folder else None
            if folder and media and not media.is_file():
                archived = folder / media.name
                if archived.is_file():
                    transcription.file = str(archived)
                    media = archived

            # Limit the player substitution to the viewer opened by this plugin.
            original_player = transcription_viewer_widget.AudioPlayer
            transcription_viewer_widget.AudioPlayer = StreamingAudioPlayer
            try:
                original(window, transcription)
            finally:
                transcription_viewer_widget.AudioPlayer = original_player

            viewer = window.transcription_viewer_widget
            toolbar = viewer.layout().menuBar()
            compact_viewer(viewer, toolbar)
            if not folder or not folder.is_dir():
                folder = media.parent if media and media.is_absolute() else None
            add_reading_view(viewer, toolbar, media, folder)

            if not folder or not folder.is_dir():
                return
            button = QToolButton(toolbar)
            button.setObjectName("open_transcription_folder_in_finder")
            button.setText("Finder에서 열기")
            button.setAccessibleName("Finder에서 열기")
            button.setToolTip(str(folder))
            button.setIcon(toolbar.style().standardIcon(QStyle.StandardPixmap.SP_DirOpenIcon))
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.clicked.connect(lambda: show_in_finder(viewer, folder))
            toolbar.addWidget(button)

        open_viewer._buzz_finder = True
        MainWindow.open_transcription_viewer = open_viewer
