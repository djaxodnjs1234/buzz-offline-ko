"""Keep active jobs on top of Buzz's task list and show their progress."""

from datetime import datetime

from PyQt6.QtCore import QItemSelectionModel, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QPainter
from PyQt6.QtSql import QSqlTableModel
from PyQt6.QtWidgets import QStyle, QStyledItemDelegate

# Active jobs come first in processing order. The chosen sort applies to the rest.
ACTIVE_FIRST = (
    "ORDER BY CASE status WHEN 'in_progress' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END, "
    "CASE WHEN status IN ('in_progress', 'queued') THEN time_queued END, "
)
COLORS = {"in_progress": QColor(37, 99, 235), "queued": QColor(245, 158, 11)}


def remaining_time(started, progress, now=None):
    if not started or not 0 < progress < 1:
        return ""
    elapsed = ((now or datetime.now()) - datetime.fromisoformat(started)).total_seconds()
    if elapsed <= 2:
        return ""
    seconds = (1 - progress) * elapsed / progress
    if seconds < 60:
        return "1분 안에 완료"
    minutes = round(seconds / 60)
    hours, minutes = divmod(minutes, 60)
    return f"약 {f'{hours}시간 ' if hours else ''}{minutes}분 남음"


class ActiveFirstModel(QSqlTableModel):
    def orderByClause(self):
        clause = super().orderByClause()
        prefix = "ORDER BY "
        return ACTIVE_FIRST + clause[len(prefix):] if clause.startswith(prefix) else clause

    def value(self, row, field):
        return super().data(self.index(row, self.fieldIndex(field)))

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid():
            if role == Qt.ItemDataRole.BackgroundRole:
                color = COLORS.get(self.value(index.row(), "status"))
                if color:
                    tint = QColor(color)
                    tint.setAlpha(46)
                    return QBrush(tint)
            elif role == Qt.ItemDataRole.ToolTipRole:
                return self.details(index.row())
        return super().data(index, role)

    def details(self, row):
        model = " ".join(filter(None, (self.value(row, "model_type"), self.value(row, "whisper_model_size"))))
        lines = [f"모델: {model}"]
        if self.value(row, "task") == "translate":
            lines.append("작업: 영어로 번역")
        else:
            lines.append("작업: 전사")
        ended = self.value(row, "time_ended")
        if ended:
            lines.append(f"완료: {datetime.fromisoformat(ended):%Y-%m-%d %H:%M}")
        return "\n".join(lines)

    def active_text(self, row):
        status = self.value(row, "status")
        if status == "in_progress":
            progress = self.value(row, "progress") or 0
            eta = remaining_time(self.value(row, "time_started"), progress)
            return f"전사 중 {progress:.0%}" + (f" · {eta}" if eta else "")
        if status == "queued":
            position = sum(self.value(above, "status") == "queued" for above in range(row + 1))
            return f"대기 {position}번째"
        return None


class StatusDelegate(QStyledItemDelegate):
    def __init__(self, original, parent):
        super().__init__(parent)
        self.original = original

    def initStyleOption(self, option, index):
        text = index.model().active_text(index.row())
        if text is None:
            self.original.initStyleOption(option, index)
            return
        super().initStyleOption(option, index)
        option.text = text
        option.font.setBold(True)

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        model = index.model()
        if model.value(index.row(), "status") != "in_progress":
            return
        progress = min(1, max(0, model.value(index.row(), "progress") or 0))
        area = QRectF(option.rect).adjusted(4, option.rect.height() - 5, -4, -1)
        color = QColor("white") if option.state & QStyle.StateFlag.State_Selected else COLORS["in_progress"]
        track = QColor(color)
        track.setAlpha(70)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track)
        painter.drawRoundedRect(area, 2, 2)
        area.setWidth(area.width() * progress)
        painter.setBrush(color)
        painter.drawRoundedRect(area, 2, 2)
        painter.restore()


def customize(table, status_column):
    """Attach progress painting and re-sort the list whenever a job changes state."""
    model = table.model()
    table.setItemDelegateForColumn(
        status_column, StatusDelegate(table.itemDelegateForColumn(status_column), table)
    )
    original_refresh = table.refresh_all

    def refresh_all():
        selected = {model.value(index.row(), "id") for index in table.selectionModel().selectedRows()}
        scroll = table.verticalScrollBar().value()
        original_refresh()
        for row in range(model.rowCount()):
            if model.value(row, "id") in selected:
                table.selectionModel().select(
                    model.index(row, 0),
                    QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
                )
        table.verticalScrollBar().setValue(scroll)

    def refresh_row(job_id):
        for row in range(model.rowCount()):
            if model.value(row, "id") == str(job_id):
                before = model.value(row, "status")
                model.selectRow(row)
                if model.value(row, "status") != before:
                    refresh_all()
                return

    table.refresh_all = refresh_all
    table.refresh_row = refresh_row
