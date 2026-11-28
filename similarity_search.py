"""Find similar: scan Flevoland for places like a solar park, a lake, a town or a field.

Python port of the Qt SimilaritySearch example. Every 80 m cell of the AlphaEarth 2024
embedding grid (64 values per cell, GeoKernel.SampleData) is ranked by cosine similarity to
the query (one cell, or the mean of a box); the viewer shows a heat map of the most similar
cells and outlines the best separated matches (geokernel.similarity, C ABI GeoKernelSimilarity_*).
Needs a geokernel package with the find-similar API (newer than 1.5.40).

    python similarity_search.py [--smoke]
"""

from __future__ import annotations

import sys
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QListWidget, QMainWindow, QProgressBar, QPushButton,
    QSlider, QVBoxLayout, QWidget,
)

from common import application_icon
from geoai_support import Cancelled, prepare_asset
from geokernel import Viewer, ViewerTool

try:
    from geokernel.similarity import SimilarityError, SimilaritySearch
except ImportError:  # geokernel 1.5.40 and earlier
    SimilaritySearch = None

TITLE = "Find similar"
DATA_URL = "https://github.com/geokernel-io/GeoKernel.SampleData/releases/download/v1/flevoland_alphaearth_2024_80m_v1.zip"
DATA_SHA = "c0a9f05f8680be32f46b9db4f43fa22345f0753a9bfdd9e9ff7fad83bffc4d88"
GRID = "flevoland_alphaearth_2024_80m.tif"
# Example places in EPSG:32631 (the CRS of the grid and of the map): a box or a point.
PRESETS = [
    ("Solar park", "Zonnepark Zuyderzon, Almere (OpenStreetMap outline)", (652172, 5809772, 652868, 5810511)),
    ("Open water", "Markermeer", (652727, 5819032)),
    ("Town centre", "Almere Stad", (650788, 5804723)),
    ("Farmland", "Oostelijk Flevoland", (683392, 5816743)),
]
ATTRIBUTION = ("The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind "
               "(CC BY 4.0); 2024 layer, 80 m, Source Cooperative mirror, resampled by GeoKernel.")


class Window(QMainWindow):
    def __init__(self, smoke: bool = False) -> None:
        super().__init__()
        self.smoke = smoke  # --smoke: search the solar park, print the result, quit
        self.viewer = Viewer()
        self.viewer.set_tool(ViewerTool.PAN)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="similarity-prepare")
        self.cancel_event = threading.Event()
        self.future: Future | None = None
        self.search = None
        self.revision = 0
        self.setWindowTitle(TITLE + " — Python")
        self.setWindowIcon(application_icon())
        self.resize(1400, 900)

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        panel = QWidget()
        panel.setFixedWidth(400)
        controls = QVBoxLayout(panel)
        presets = QGroupBox("Look for places like…")
        grid = QGridLayout(presets)
        self.preset_buttons = []
        for index, (name, note, _) in enumerate(PRESETS):
            button = QPushButton(name)
            button.setToolTip(note)
            button.setEnabled(False)
            button.clicked.connect(lambda _=False, i=index: self.search_preset(i))
            grid.addWidget(button, index // 2, index % 2)
            self.preset_buttons.append(button)
        controls.addWidget(presets)
        self.interactive = QPushButton("Find similar on the map (click or drag a box)")
        self.interactive.setCheckable(True)
        self.interactive.setEnabled(False)
        controls.addWidget(self.interactive)
        row = QHBoxLayout()
        self.threshold_label = QLabel("Heat map ≥ 0.90")
        self.threshold = QSlider(Qt.Orientation.Horizontal)
        self.threshold.setRange(50, 99)
        self.threshold.setValue(90)
        row.addWidget(self.threshold_label)
        row.addWidget(self.threshold, 1)
        controls.addLayout(row)
        self.matches = QListWidget()
        controls.addWidget(self.matches, 1)
        self.progress = QProgressBar()
        controls.addWidget(self.progress)
        self.status = QLabel("Preparing the Flevoland AlphaEarth embeddings (31 MB on the first run)…")
        self.status.setWordWrap(True)
        controls.addWidget(self.status)
        credit = QLabel(ATTRIBUTION)
        credit.setWordWrap(True)
        controls.addWidget(credit)
        layout.addWidget(panel)
        layout.addWidget(self.viewer.qt_widget(auto_close=False), 1)
        self.setCentralWidget(central)

        self.interactive.toggled.connect(self._interactive)
        self.threshold.valueChanged.connect(self._threshold)
        self.matches.currentRowChanged.connect(self._zoom)
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._poll)
        self.poll_timer.start(100)
        self.future = self.pool.submit(self._prepare)

    def _report(self, percent: int, message: str) -> None:
        self.progress_message = (percent, message)

    def _prepare(self) -> Path:
        return prepare_asset(DATA_URL, DATA_SHA, GRID, self.cancel_event, self._report)

    def _ready(self, path: Path) -> None:
        # The embedding grid itself is the background: its first three dimensions as muted false colour.
        self.viewer.add_layer(path)
        self.viewer.set_layer_opacity(0, 0.45)
        self.search = SimilaritySearch(self.viewer, path, {"maximumResults": 20, "threshold": 0.9})
        info = self.search.info()
        self.viewer.set_view_extent(tuple(info["extent"]))
        for button in self.preset_buttons:
            button.setEnabled(True)
        self.interactive.setEnabled(True)
        self.progress.setValue(100)
        self.status.setText(f"Ready: {info['width']} × {info['height']} cells of 80 m, {info['dimensions']} dimensions. "
                            "Pick an example or search on the map.")
        if self.smoke:
            QTimer.singleShot(0, lambda: self.search_preset(0))

    def search_preset(self, index: int) -> None:
        name, _, place = PRESETS[index]
        started = time.perf_counter()
        try:
            result = self.search.search_extent(*place) if len(place) == 4 else self.search.search_point(*place)
        except SimilarityError as error:
            self.status.setText(str(error))
            return
        elapsed = (time.perf_counter() - started) * 1000
        self._show(result)
        # The query place and the ten best matches.
        boxes = [list(place) if len(place) == 4 else [place[0], place[1], place[0], place[1]]]
        boxes += [m["extent"] for m in result["matches"][:10]]
        x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
        x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
        margin = max(x1 - x0, y1 - y0) * 0.15 + 500
        self.viewer.set_view_extent((x0 - margin, y0 - margin, x1 + margin, y1 + margin))
        if self.smoke:
            best = result["matches"][0]["similarity"] if result["matches"] else 0
            print(f"{name}: {len(result['matches'])} matches of {result['validCells']} cells, best {best:.3f}, {elapsed:.0f} ms")
            QTimer.singleShot(500, self.close)

    def _show(self, result: dict) -> None:
        self.revision = self.search.revision
        self.matches.blockSignals(True)
        self.matches.clear()
        for rank, match in enumerate(result["matches"], 1):
            self.matches.addItem(f"{rank}.  {match['similarity']:.3f}   ({match['column']}, {match['row']})")
        self.matches.blockSignals(False)
        best = result["matches"][0]["similarity"] if result["matches"] else 0
        self.status.setText(f"{len(result['matches'])} matches among {result['validCells']} cells in "
                            f"{result['elapsedMs']:.0f} ms (best similarity {best:.3f}).")

    def _interactive(self, enabled: bool) -> None:
        self.search.set_interactive(enabled)

    def _threshold(self, value: int) -> None:
        self.threshold_label.setText(f"Heat map ≥ {value / 100:.2f}")
        if self.search is not None:
            self.search.set_heatmap_threshold(value / 100)

    def _zoom(self, row: int) -> None:
        if self.search is not None and row >= 0:
            self.search.zoom_to_match(row)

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
                self._ready(future.result())
            except Cancelled:
                self.status.setText("Cancelled.")
            except Exception as error:  # noqa: BLE001 - shown to the user
                self.status.setText(str(error))
        # Interactive clicks search inside the viewer; pick up their results.
        if self.search is not None and self.search.revision != self.revision:
            self._show(self.search.result())

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        self.cancel_event.set()
        self.poll_timer.stop()
        self.pool.shutdown(wait=True, cancel_futures=True)
        if self.search is not None:
            self.search.close()
            self.search = None
        self.viewer.close()
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    if SimilaritySearch is None:
        print("This example needs a geokernel package with the find-similar API (newer than 1.5.40).")
        return 1
    window = Window(smoke="--smoke" in sys.argv[1:])
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
