"""Text-prompt change detection: what changed between dates, for any concept SAM 3 can segment.

Python port of the Qt TextPromptChangeDetection example. Each date of the Almere /
Oosterwold series is segmented once with the SAM 3 text package and the objects are
tracked from date to date (geokernel.change, C ABI GeoKernelChange_*). The timeline
shows the objects present on each date, the new ones and the ones gone since the
previous date; the changes of each interval go through a QA review queue and the
accepted ones can be saved. Needs a geokernel package with the change task API (newer
than 1.5.40).

    python text_prompt_change_detection.py [--smoke]
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QProgressBar, QPushButton, QSlider,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from common import application_icon
from geoai_support import Cancelled, prepare_asset
from geokernel import Viewer, ViewerTool

try:
    from geokernel.change import ChangeTasks, present_on
except ImportError:  # geokernel 1.5.40 and earlier
    ChangeTasks = None

TITLE = "Text-prompt change detection"
SERIES_URL = "https://github.com/geokernel-io/GeoKernel.SampleData/releases/download/v1/almere_oosterwold_series_2016_2025_v1.zip"
SERIES_SHA = "080742d758d9c471ee23cebd379821f61c2e5b28a28947f20ac6e20f5cc44f4d"
SAM3_URL = "https://pub-00d214f25f754884b22349c19ac37bbf.r2.dev/geokernel-models/meta-sam3-text-fp32-geokernel-onnx-v1.zip"
SAM3_SHA = "95d9bc3ebdec6a6147a9bfa97325712bfbb77fccbd6bb3f20be453c381820931"
# Beeldmateriaal Nederland / PDOK annual orthophotos, 0.5 m, EPSG:25831; no 2021 layer.
YEARS = [2016, 2017, 2018, 2019, 2020, 2022, 2023, 2024, 2025]
DEMO_AREA = [657885, 5800734, 658205, 5801054]                       # EPSG:25831, 320 m
DEMO_VIEW = (5.317289, 52.334073, 5.322132, 52.337039)               # the same in WGS84
STYLES = {
    "Present": {"fillColor": "#FFD000", "fillOpacity": 40, "lineColor": "#D4A000", "lineWidth": 1.6},
    "New on this date": {"fillColor": "#FF2020", "fillOpacity": 120, "lineColor": "#FF6060", "lineWidth": 1.6},
    "Gone since the previous date": {"fillColor": "#2070FF", "fillOpacity": 0, "lineColor": "#2070FF", "lineWidth": 1.6},
}


def raster_name(year: int) -> str:
    return f"oosterwold_{year}-epsg25831-50cm.tif"


class Window(QMainWindow):
    def __init__(self, smoke: bool = False) -> None:
        super().__init__()
        self.smoke = smoke  # --smoke: run the demo area, print the result, quit
        self.tasks = ChangeTasks()
        self.viewer = Viewer()
        self.viewer.set_tool(ViewerTool.PAN)
        self.viewer.set_coordinate_system_preset("wgs84")
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="change-prepare")
        self.future: Future | None = None
        self.cancel_event = threading.Event()
        self.workspace = tempfile.TemporaryDirectory(prefix="geokernel-change-")
        self.series_dir: Path | None = None
        self.task = None
        self.result = None
        self.dates: list[str] = []
        self.shown = -1
        self.revision = 0
        self.setWindowTitle(TITLE + " — Python")
        self.setWindowIcon(application_icon())
        self.resize(1400, 960)

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        panel = QWidget()
        panel.setFixedWidth(440)
        controls = QVBoxLayout(panel)
        form = QFormLayout()
        self.prompt = QLineEdit("building")
        form.addRow("What to look for", self.prompt)
        self.score = QDoubleSpinBox()
        self.score.setRange(0.05, 0.95)
        self.score.setSingleStep(0.05)
        self.score.setValue(0.5)
        self.score.setToolTip("SAM 3 score threshold. Small objects (e.g. solar panels in 0.5 m imagery) need ~0.2.")
        form.addRow("Score threshold", self.score)
        self.date_mode = QComboBox()
        self.date_mode.addItems(["Two dates: 2016 → 2025", "Series: 9 dates 2016 – 2025"])
        self.date_mode.setCurrentIndex(1)
        form.addRow("Dates", self.date_mode)
        self.area = QComboBox()
        self.area.addItems(["Demo area (320 m)", "Full dataset (1 km)"])
        form.addRow("Area", self.area)
        self.provider = QComboBox()
        self.provider.addItems(["CPU", "CUDA", "Auto"])
        form.addRow("Provider", self.provider)
        controls.addLayout(form)
        row = QHBoxLayout()
        self.run_button = QPushButton("Find changes")
        self.cancel_button = QPushButton("Cancel")
        row.addWidget(self.run_button)
        row.addWidget(self.cancel_button)
        controls.addLayout(row)
        self.progress = QProgressBar()
        controls.addWidget(self.progress)
        self.status = QLabel()
        self.status.setWordWrap(True)
        controls.addWidget(self.status)

        time_box = QGroupBox("Timeline")
        time_layout = QVBoxLayout(time_box)
        self.timeline = QSlider(Qt.Orientation.Horizontal)
        self.timeline.setPageStep(1)
        time_layout.addWidget(self.timeline)
        row = QHBoxLayout()
        self.play_button = QPushButton("▶ Play")
        self.date_label = QLabel("—")
        self.date_label.setWordWrap(True)
        row.addWidget(self.play_button)
        row.addWidget(self.date_label, 1)
        time_layout.addLayout(row)
        time_layout.addWidget(QLabel("<span style='color:#d4a000'>■</span> present &nbsp; <span style='color:#e02020'>■</span> new on this date"
                                     " &nbsp; <span style='color:#2070ff'>□</span> gone since the previous date"))
        controls.addWidget(time_box)

        review_box = QGroupBox("Review the changes of this interval")
        review_layout = QVBoxLayout(review_box)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Change", "Score", "Area m²", "QA state"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setMinimumHeight(190)
        review_layout.addWidget(self.table)
        who = QFormLayout()
        self.reviewer = QLineEdit()
        self.reviewer.setPlaceholderText("Your name (recorded in the audit trail)")
        who.addRow("Reviewer", self.reviewer)
        review_layout.addLayout(who)
        row = QHBoxLayout()
        self.approve_button = QPushButton("Approve")
        self.reject_button = QPushButton("Reject")
        self.pending_button = QPushButton("Approve all pending")
        for button in (self.approve_button, self.reject_button, self.pending_button):
            row.addWidget(button)
        review_layout.addLayout(row)
        self.save_accepted_button = QPushButton("Save accepted changes…")
        self.save_series_button = QPushButton("Save series GeoPackage…")
        review_layout.addWidget(self.save_accepted_button)
        review_layout.addWidget(self.save_series_button)
        controls.addWidget(review_box)
        help_text = QLabel(
            "Each date is segmented once with SAM 3 and objects are tracked from date to date; an object missed on "
            "one date keeps its identity. Changes scoring 0.75 or more are accepted automatically, 0.5–0.75 wait for "
            "review.<br><br>The SAM 3 text package (3.1 GB) is downloaded and SHA-256 checked on the first run, the "
            "9-date series (56 MB) at startup. Set GEOKERNEL_SAM3_TEXT_PACKAGE to use an installed package.<br><br>"
            "Imagery: Beeldmateriaal Nederland / PDOK, CC BY 4.0. Model: Meta SAM 3 (SAM License).")
        help_text.setWordWrap(True)
        controls.addWidget(help_text)
        controls.addStretch(1)
        layout.addWidget(panel)
        layout.addWidget(self.viewer.qt_widget(auto_close=False), 1)
        self.setCentralWidget(central)

        self.run_button.clicked.connect(self.find_changes)
        self.cancel_button.clicked.connect(self.cancel)
        self.timeline.valueChanged.connect(self.show_date)
        self.play_button.clicked.connect(self.toggle_play)
        self.table.itemSelectionChanged.connect(self.locate_selected)
        self.approve_button.clicked.connect(lambda: self.decide("approve"))
        self.reject_button.clicked.connect(lambda: self.decide("reject"))
        self.pending_button.clicked.connect(lambda: self.decide("approvePending"))
        self.save_accepted_button.clicked.connect(self.save_accepted)
        self.save_series_button.clicked.connect(self.save_series)
        self.reviewer.textChanged.connect(self._controls)
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._poll)
        self.poll_timer.start(100)
        self.play_timer = QTimer(self)
        self.play_timer.timeout.connect(self._play_frame)
        self._submit(self._prepare_series, self._series_ready, "Preparing the 9-date Oosterwold series…")

    # ------------------------------------------------------------- background work

    def _submit(self, work, finish, message: str) -> None:
        self.cancel_event.clear()
        self.status.setText(message)
        self.future, self.finish = self.pool.submit(work), finish
        self._controls()

    def _report(self, percent: int, message: str) -> None:
        self.progress_message = (percent, message)

    def _prepare_series(self) -> Path:
        first = prepare_asset(SERIES_URL, SERIES_SHA, raster_name(YEARS[0]), self.cancel_event, self._report)
        return first.parent

    def _series_ready(self, directory: Path) -> None:
        self.series_dir = directory
        self._show_raster(YEARS[0])
        self.viewer.set_view_extent(DEMO_VIEW)
        self.progress.setValue(100)
        self.status.setText("Series ready (2016 shown). Enter what to look for and click Find changes.")
        if self.smoke:
            QTimer.singleShot(0, self.find_changes)

    def find_changes(self) -> None:
        if self.series_dir is None or self.busy() or not self.prompt.text().strip():
            return
        self.stop_play()
        years = YEARS if self.date_mode.currentIndex() == 1 else [YEARS[0], YEARS[-1]]
        request = {
            "prompt": self.prompt.text().strip(),
            "scoreThreshold": self.score.value(),
            "minimumArea": 20,
            "maximumGap": 1,
            "provider": self.provider.currentText().lower(),
            "intraOpThreads": max(2, (os.cpu_count() or 4) // 2),
            "dates": [{"date": f"{year}-07-01", "rasterPath": str(self.series_dir / raster_name(year))} for year in years],
        }
        if self.area.currentIndex() == 0:
            request["extent"] = DEMO_AREA

        def start():
            package = os.environ.get("GEOKERNEL_SAM3_TEXT_PACKAGE")
            if not package:
                package = str(prepare_asset(SAM3_URL, SAM3_SHA, "sam3-package.json", self.cancel_event, self._report).parent)
            request["modelPackagePath"] = package
            return self.tasks.start(request)

        self._submit(start, self._started, "Preparing the SAM 3 text package…")

    def _started(self, task) -> None:
        if self.task is not None:
            self.task.close()
        self.task = task

    def cancel(self) -> None:
        self.cancel_event.set()
        if self.task is not None and self.task.status()["state"] in ("queued", "running"):
            self.task.cancel()

    def busy(self) -> bool:
        running = self.task is not None and self.result is None and self.task.status()["state"] in ("queued", "running", "cancelling")
        return self.future is not None or running

    def _poll(self) -> None:
        self.viewer.process_events()
        if hasattr(self, "progress_message"):
            percent, message = self.progress_message
            del self.progress_message
            self.progress.setValue(max(0, min(100, percent)))
            self.status.setText(message)
        if self.future is not None and self.future.done():
            future, self.future = self.future, None
            try:
                self.finish(future.result())
            except Cancelled:
                self.status.setText("Cancelled.")
            except Exception as error:  # noqa: BLE001 - shown to the user
                self.status.setText(str(error))
            self._controls()
        if self.task is not None and self.result is None:
            status = self.task.status()
            self.progress.setValue(status["percent"])
            # SAM 3 needs seconds per tile on CPU: the elapsed time shows that work goes on.
            self.status.setText(f"{status['message']} ({status.get('elapsedSeconds', 0)} s)")
            if status["state"] == "completed":
                self._apply(self.task.result())
            elif status["state"] in ("failed", "cancelled"):
                self.status.setText(status["error"] or "Cancelled. The previous result is kept.")
                self.task.close()
                self.task = None
            self._controls()

    def _apply(self, result) -> None:
        self.result = result
        self.dates = result["dates"]
        self.timeline.blockSignals(True)
        self.timeline.setRange(0, len(self.dates) - 1)
        self.timeline.setValue(len(self.dates) - 1)
        self.timeline.blockSignals(False)
        self.shown = -1
        self.show_date(len(self.dates) - 1)
        appeared = sum(step["appeared"] for step in result["steps"])
        self.progress.setValue(100)
        self.status.setText(f"{len(result['objects']['features'])} objects tracked over {len(self.dates)} dates in "
                            f"{result['seconds']:.0f} s; {appeared} appeared after {self.dates[0][:4]}. Move the timeline or play it.")
        if self.smoke:
            self.timeline.setValue(min(3, self.timeline.maximum()))
            print("smoke |", self.status.text(), "|", self.date_label.text())
            QTimer.singleShot(1000, QApplication.quit)

    # ------------------------------------------------------------- map

    def _write(self, name: str, features: list) -> Path:
        self.revision += 1
        path = Path(self.workspace.name) / f"{name.split()[0].lower()}-{self.revision}.geojson"
        path.write_text(json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf8")
        return path

    def _show_raster(self, year: int) -> None:
        self.viewer.clear_layers()
        self.viewer.add_layer(self.series_dir / raster_name(year))
        self.viewer.set_layer_name(0, f"Orthophoto {year}")

    def show_date(self, index: int) -> None:
        if self.result is None or not 0 <= index < len(self.dates) or index == self.shown:
            return
        self.shown = index
        date = self.dates[index][:10]
        self._show_raster(int(date[:4]))
        present = present_on(self.result, date)
        new = [f for f in present if index > 0 and (f["properties"]["appeared"] or "")[:10] == date]
        new_ids = {f["properties"]["object_id"] for f in new}
        step = self.result["steps"][index - 1] if index > 0 else None
        gone = [f for f in step["features"]["features"] if f["properties"]["change"] == "disappeared"] if step else []
        layers = (("Present", [f for f in present if f["properties"]["object_id"] not in new_ids]),
                  ("New on this date", new), ("Gone since the previous date", gone))
        for name, features in layers:
            if features:
                self.viewer.add_layer(self._write(name, features))
                self.viewer.set_layer_name(0, name)
                self.viewer.set_layer_style(0, STYLES[name])
        self.viewer.refresh_layers()
        if step:
            self.date_label.setText(f"<b>{date[:4]}</b> · {len(present)} present · {step['appeared']} new · "
                                    f"{step['disappeared']} gone since {self.dates[index - 1][:4]}")
        else:
            self.date_label.setText(f"<b>{date[:4]}</b> · {len(present)} present (first date)")
        self._fill_table()

    def toggle_play(self) -> None:
        if self.play_timer.isActive():
            self.stop_play()
        elif self.result is not None:
            self.timeline.setValue(0)
            self.play_button.setText("■ Stop")
            self.play_timer.start(1100)

    def stop_play(self) -> None:
        self.play_timer.stop()
        self.play_button.setText("▶ Play")

    def _play_frame(self) -> None:
        if self.timeline.value() >= self.timeline.maximum():
            self.stop_play()
        else:
            self.timeline.setValue(self.timeline.value() + 1)

    # ------------------------------------------------------------- review

    def _step(self):
        return self.result["steps"][self.shown - 1] if self.result is not None and self.shown > 0 else None

    def _fill_table(self, states: dict | None = None) -> None:
        self.table.setRowCount(0)
        step = self._step()
        if step is None:
            self._controls()
            return
        states = states if states is not None else step["review"]["states"]
        for feature in step["features"]["features"]:
            properties = feature["properties"]
            state = states.get(properties["qa_id"], {})
            label = state.get("state", properties["qa_state"]) + (f" ({state['reviewer']})" if state.get("reviewer") else "")
            row = self.table.rowCount()
            self.table.insertRow(row)
            item = QTableWidgetItem(properties["change"])
            item.setData(Qt.ItemDataRole.UserRole, properties["qa_id"])
            item.setData(Qt.ItemDataRole.UserRole + 1, feature["geometry"])
            self.table.setItem(row, 0, item)
            self.table.setItem(row, 1, QTableWidgetItem(f"{properties['score']:.3f}"))
            self.table.setItem(row, 2, QTableWidgetItem(f"{properties['area_m2']:.0f}"))
            self.table.setItem(row, 3, QTableWidgetItem(label))
        self._controls()

    def locate_selected(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        geometry = self.table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole + 1)
        rings = geometry["coordinates"] if geometry["type"] == "Polygon" else [r for p in geometry["coordinates"] for r in p]
        xs = [x for ring in rings for x, _ in ring]
        ys = [y for ring in rings for _, y in ring]
        pad = 0.0006
        self.viewer.set_view_extent((min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad))

    def decide(self, action: str) -> None:
        step = self._step()
        reviewer = self.reviewer.text().strip()
        if step is None or not reviewer:
            return
        rows = self.table.selectionModel().selectedRows()
        feature_id = self.table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole) if rows else None
        if action != "approvePending" and feature_id is None:
            return
        try:
            review = self.task.review(self.shown - 1, action, reviewer, feature_id)
        except Exception as error:  # noqa: BLE001
            self.status.setText(str(error))
            return
        step["review"] = review
        row = rows[0].row() if rows else -1
        self._fill_table(review["states"])
        if 0 <= row + 1 < self.table.rowCount():
            self.table.selectRow(row + 1)

    def save_accepted(self) -> None:
        if self._step() is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save accepted changes", f"accepted-changes-{self.dates[self.shown][:4]}.gpkg",
                                              "GeoPackage (*.gpkg);;GeoJSON (*.geojson)")
        if path:
            Path(path).unlink(missing_ok=True)  # the dialog already confirmed overwriting
            exported = self.task.export(path, "accepted", self.shown - 1)
            self.status.setText(f"{exported['written']} accepted changes written to {path} (EPSG:25831, with QA state and reviewer).")

    def save_series(self) -> None:
        if self.result is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save series", "change-series.gpkg", "GeoPackage (*.gpkg)")
        if path:
            Path(path).unlink(missing_ok=True)
            self.task.export(path)
            self.status.setText(f"Series written to {path}: layer 'objects' (lifespans) and 'changes' (every interval).")

    def _controls(self) -> None:
        busy = self.busy()
        self.run_button.setEnabled(not busy and self.series_dir is not None)
        self.cancel_button.setEnabled(busy)
        for widget in (self.prompt, self.score, self.date_mode, self.area, self.provider):
            widget.setEnabled(not busy)
        ready = not busy and self.result is not None
        self.timeline.setEnabled(ready)
        self.play_button.setEnabled(ready)
        reviewing = ready and self._step() is not None
        for button in (self.approve_button, self.reject_button, self.pending_button):
            button.setEnabled(reviewing and bool(self.reviewer.text().strip()))
        self.save_accepted_button.setEnabled(reviewing)
        self.save_series_button.setEnabled(ready)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        self.cancel_event.set()
        self.play_timer.stop()
        self.poll_timer.stop()
        if self.task is not None:
            self.task.close()  # joins the current date if it is still running
            self.task = None
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.viewer.close()
        self.workspace.cleanup()
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    if ChangeTasks is None:
        print("This example needs a geokernel package with the change task API (newer than 1.5.40).")
        return 1
    window = Window(smoke="--smoke" in sys.argv[1:])
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
