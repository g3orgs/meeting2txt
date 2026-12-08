"""Resizable recording overview with independent result status and live percentages."""
import math

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QStyle,
    QTableWidget, QTableWidgetItem, QWidget,
)

from i18n import format_number, tr
from processing_plan import MODES, plan_label

MODE, PROGRESS, DATE, DURATION, SIZE, NAME = range(6)


def duration_label(seconds):
    if seconds is None or not math.isfinite(seconds) or seconds < 0:
        return "—"
    seconds = round(seconds)
    return f"{seconds // 60:02}:{seconds % 60:02}"


def size_label(size):
    if 0 < size < 10_000:
        return "< " + format_number(.01, 2) + " MB"
    return format_number(size / 1_000_000, 2) + " MB"


def date_label(source):
    day = source.folder.parent.name if source.folder.name == source.stem else source.folder.name
    year, month, date = day.split("-")
    return tr("{day}.{month}.{year} {time}", day=date, month=month, year=year,
              time=source.stamp[:5].replace("-", ":"))


class StatusDot(QWidget):
    clicked = Signal()

    def __init__(self, kind, parent=None):
        super().__init__(parent)
        self.kind, self.ready, self.native = kind, None, False
        self.setFixedSize(16, 24)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.set_status(None)

    def set_status(self, ready, native=True, *, verified=True):
        self.ready, self.native, self.verified = ready, native, verified
        if self.kind == "transcript":
            message = (tr("Transkript: wird geprüft …") if ready is None else
                       tr("Transkript: vorhanden (SRT; Audiozuordnung nicht bestätigt)") if ready and not verified else
                       tr("Transkript: vorhanden") if ready and native else
                       tr("Transkript: vorhanden (SRT)") if ready else tr("Transkript: fehlt"))
        else:
            message = (tr("Sprechererkennung: wird geprüft …") if ready is None else
                       tr("Sprechererkennung: vorhanden (SRT; Audiozuordnung nicht bestätigt)") if ready and not verified else
                       tr("Sprechererkennung: vorhanden") if ready and native else
                       tr("Sprechererkennung: vorhanden (SRT)") if ready else tr("Sprechererkennung: fehlt"))
        self.setToolTip(message)
        self.setAccessibleName(message)
        self.update()

    def mousePressEvent(self, event):
        self.clicked.emit()
        event.ignore()

    def paintEvent(self, event):
        color = ("#8a949e" if self.ready is None else "#ef4444" if not self.ready else
                 "#2ea65a" if self.verified else "#d49b35")
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(QRectF((self.width() - 6) / 2, (self.height() - 6) / 2, 6, 6))
        finally:
            painter.end()


class ProcessingStatus(QWidget):
    """Two small, individually explained dots, replaced by a percentage while running."""
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.value = None
        self.phase = ""
        self.setMinimumSize(56, 24)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName(tr("Verarbeitungsfortschritt"))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 0, 2, 0)
        layout.setSpacing(2)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.transcript = StatusDot("transcript", self)
        self.speakers = StatusDot("speakers", self)
        self.percent = QLabel()
        self.percent.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.percent.hide()
        for dot in (self.transcript, self.speakers):
            layout.addWidget(dot)
            dot.clicked.connect(self.clicked)
        layout.addWidget(self.percent)

    def sizeHint(self):
        return QSize(72, 30)

    def set_results(self, status):
        for dot, kind, native, fallback in (
                (self.transcript, "transcript", "base_native", "legacy_base"),
                (self.speakers, "speakers", "speaker_native", "legacy_speakers")):
            ready = status.get(kind)
            preview = ready is False and bool(status.get(fallback))
            dot.set_status(True if preview else ready, status.get(native, True), verified=not preview)

    def set_progress(self, value=None, phase=""):
        value = None if value is None else max(0, min(100, int(value)))
        if (value, phase) == (self.value, self.phase):
            return
        self.value, self.phase = value, phase
        self.transcript.setVisible(value is None)
        self.speakers.setVisible(value is None)
        self.percent.setVisible(value is not None)
        self.percent.setText(f"{value} %" if value is not None else "")
        description = tr("{phase} · {value} %", phase=phase, value=value) if value is not None else ""
        self.percent.setToolTip(description)
        self.setAccessibleDescription(description)


class RecordingTable(QTableWidget):
    mode_changed = Signal(object, str)

    def __init__(self, parent=None, *, settings=None):
        super().__init__(0, 6, parent)
        self.settings = settings
        self.restoring_columns = True
        self.setObjectName("recordingHistory")
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.setMinimumHeight(110)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(38)
        self.horizontalHeader().setMinimumSectionSize(50)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.horizontalHeader().setStretchLastSection(False)
        for column, width in ((MODE, 124), (PROGRESS, 80), (DATE, 142), (DURATION, 64), (SIZE, 88), (NAME, 300)):
            self.setColumnWidth(column, width)
        if settings is not None:
            stored = settings.value("history/column_widths", [], type=list)
            try:
                widths = [int(value) for value in stored]
                if len(widths) == 6 and all(50 <= width <= 10000 for width in widths):
                    for column, width in enumerate(widths):
                        self.setColumnWidth(column, width)
            except (TypeError, ValueError):
                pass
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.horizontalHeader().sectionResized.connect(self.column_resized)
        self.restoring_columns = False
        self.update_minimum_width()
        self.setStyleSheet("""
            QTableWidget#recordingHistory { padding: 0px; font-size: 13px; }
            QTableWidget#recordingHistory::item { padding: 4px; }
            QTableWidget#recordingHistory QHeaderView::section { padding: 5px 4px; font-size: 12px; }
            QTableWidget#recordingHistory QComboBox { padding: 2px 6px; font-size: 12px; }
        """)
        self.rows = {}
        self.active_source = None
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setHorizontalHeaderLabels([tr("Transcodieren"), tr("Fortschritt"), tr("Datum"),
                                        tr("Länge"), tr("Größe"), tr("Name")])
        self.setAccessibleName(tr("Aufnahmen im Projekt"))
        self.horizontalHeaderItem(DURATION).setToolTip(tr("Länge in Minuten:Sekunden"))

    def update_minimum_width(self):
        scrollbar = self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
        self.setMinimumWidth(sum(self.columnWidth(column) for column in range(6)) + 2 * self.frameWidth() + scrollbar)

    def column_resized(self, *_):
        self.update_minimum_width()
        if self.settings is not None and not self.restoring_columns:
            self.settings.setValue("history/column_widths", [self.columnWidth(column) for column in range(6)])

    def clear_recordings(self):
        self.rows.clear()
        self.active_source = None
        self.setRowCount(0)

    def add_recording(self, source, state):
        row = self.rowCount()
        self.insertRow(row)
        for column in range(6):
            item = QTableWidgetItem("")
            if column in (DURATION, SIZE):
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.setItem(row, column, item)
        self.item(row, NAME).setData(Qt.ItemDataRole.UserRole, source)
        self.item(row, NAME).setText(source.title or tr("Ohne Titel"))
        self.item(row, DATE).setText(date_label(source))
        mode = QComboBox()
        mode.setAccessibleName(tr("Verarbeitung der ausgewählten Aufnahme"))
        mode.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        for key, title in MODES.items():
            mode.addItem(tr(title), key)
        mode.setCurrentIndex(mode.findData(state["mode"]))
        self.setCellWidget(row, MODE, mode)
        indicator = ProcessingStatus(self)
        indicator.clicked.connect(lambda: self.select_recording(source))
        self.setCellWidget(row, PROGRESS, indicator)
        self.rows[source] = row
        mode.currentIndexChanged.connect(lambda: self.choose_mode(source))
        self.update_plan(source, state)
        return row

    def recording_at(self, row):
        item = self.item(row, NAME)
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def selected_recording(self):
        return self.recording_at(self.currentRow())

    def select_recording(self, source):
        if source in self.rows:
            self.selectRow(self.rows[source])

    def mode_for(self, source):
        return self.cellWidget(self.rows[source], MODE)

    def progress_for(self, source):
        return self.cellWidget(self.rows[source], PROGRESS)

    def choose_mode(self, source):
        self.select_recording(source)
        self.mode_changed.emit(source, self.mode_for(source).currentData())

    def update_plan(self, source, state):
        if source not in self.rows:
            return
        row = self.rows[source]
        mode = self.mode_for(source)
        mode.blockSignals(True)
        mode.setCurrentIndex(mode.findData(state["mode"]))
        mode.blockSignals(False)
        status = plan_label(state)
        mode.setToolTip(status)
        self.item(row, NAME).setToolTip(f"{source.title or source.stamp}\n{status}\n{source.folder}")
        self.item(row, PROGRESS).setToolTip(status)
        if source != self.active_source:
            self.progress_for(source).set_progress()

    def update_details(self, source, details):
        if source not in self.rows:
            return
        row = self.rows[source]
        duration, size = details["seconds"], details["bytes"]
        self.item(row, DURATION).setText(duration_label(duration))
        self.item(row, DURATION).setData(Qt.ItemDataRole.UserRole, duration)
        self.item(row, DURATION).setToolTip(tr("Länge in Minuten:Sekunden") if duration is not None
                                           else tr("Dauer unbekannt"))
        self.item(row, SIZE).setText(size_label(size))
        self.item(row, SIZE).setData(Qt.ItemDataRole.UserRole, size)
        if "results" in details:
            self.update_results(source, details["results"])

    def update_results(self, source, status):
        if source in self.rows:
            self.progress_for(source).set_results(status)

    def update_progress(self, source=None, value=None, phase=""):
        if self.active_source in self.rows and self.active_source != source:
            self.progress_for(self.active_source).set_progress()
        self.active_source = source
        if source in self.rows:
            self.progress_for(source).set_progress(value, phase)
