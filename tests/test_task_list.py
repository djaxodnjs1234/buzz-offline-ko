import os
import sys
import unittest
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "buzz_finder"))
try:
    import task_list
    from PyQt6.QtCore import Qt
    from PyQt6.QtSql import QSqlDatabase, QSqlQuery
    from PyQt6.QtWidgets import QApplication, QTableView
except ImportError:
    task_list = None


@unittest.skipIf(task_list is None, "PyQt6 is not installed")
class TaskListTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.db = QSqlDatabase.addDatabase("QSQLITE")
        cls.db.setDatabaseName(":memory:")
        cls.db.open()

    def setUp(self):
        self.execute("DROP TABLE IF EXISTS transcription")
        self.execute("""CREATE TABLE transcription (id TEXT PRIMARY KEY, status TEXT, progress REAL,
            time_queued TEXT, time_started TEXT, time_ended TEXT, model_type TEXT,
            whisper_model_size TEXT, task TEXT)""")
        rows = [("old", "completed", 1), ("run", "in_progress", 0.25), ("q1", "queued", 0),
                ("q2", "queued", 0), ("new", "completed", 1)]
        for number, (name, status, progress) in enumerate(rows, 1):
            self.execute(f"""INSERT INTO transcription VALUES ('{name}', '{status}', {progress},
                '2026-01-0{number}T00:00:00', NULL, NULL, 'Whisper.cpp', 'large-v3-turbo', 'transcribe')""")
        self.table = QTableView()
        self.model = task_list.ActiveFirstModel()
        self.model.setTable("transcription")
        self.model.setEditStrategy(self.model.EditStrategy.OnManualSubmit)
        self.model.setSort(3, Qt.SortOrder.DescendingOrder)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.refresh_all = self.model.select
        self.model.select()
        task_list.customize(self.table, 1)

    def execute(self, statement):
        query = QSqlQuery()
        self.assertTrue(query.exec(statement), query.lastError().text())

    def ids(self):
        return [self.model.value(row, "id") for row in range(self.model.rowCount())]

    def test_active_jobs_first_in_processing_order(self):
        self.assertEqual(self.ids(), ["run", "q1", "q2", "new", "old"])
        self.assertEqual([self.model.active_text(row) for row in range(4)],
                         ["전사 중 25%", "대기 1번째", "대기 2번째", None])
        self.model.sort(3, Qt.SortOrder.AscendingOrder)
        self.assertEqual(self.ids(), ["run", "q1", "q2", "old", "new"])

    def test_status_change_moves_row_and_keeps_selection(self):
        self.table.selectRow(2)
        self.execute("UPDATE transcription SET status = 'completed' WHERE id = 'run'")
        self.table.refresh_row("run")
        self.execute("UPDATE transcription SET status = 'in_progress' WHERE id = 'q1'")
        self.table.refresh_row("q1")
        self.assertEqual(self.ids(), ["q1", "q2", "new", "run", "old"])
        selected = [self.model.value(index.row(), "id") for index in self.table.selectionModel().selectedRows()]
        self.assertEqual(selected, ["q2"])

    def test_remaining_time(self):
        now = datetime(2026, 1, 1, 0, 10)
        self.assertEqual(task_list.remaining_time("2026-01-01T00:00:00", 0.1, now), "약 1시간 30분 남음")
        self.assertEqual(task_list.remaining_time("2026-01-01T00:00:00", 0.99, now), "1분 안에 완료")
        self.assertEqual(task_list.remaining_time("", 0.5, now), "")


if __name__ == "__main__":
    unittest.main()
