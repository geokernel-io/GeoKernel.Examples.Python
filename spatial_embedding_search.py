"""Spatial embedding search: places that look alike, but only in one CRS, one area and one time span.

Python port of the Qt SpatialEmbeddingSearch example, built on geokernel.semantic.SpatialEmbeddingIndex.
The AlphaEarth embeddings of the Netherlands (2018 / 2021 / 2024, 1 km cells in UTM zones 31N and 32N,
GeoKernel.SampleData) become 227 424 index records, each with its extent, CRS and year. A query takes a
seed cell's embedding with a CRS, an extent and years; the index returns the most similar records that
pass all three filters and counts what each filter rejected. Needs geokernel newer than 1.5.40.

    python spatial_embedding_search.py [--smoke]
"""

from __future__ import annotations

import json
import struct
import sys
import tempfile
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from common import application_icon
from geoai_support import Cancelled, prepare_asset
from geokernel import Viewer, ViewerTool
from geokernel.crs import CoordinateSystemFactory
from geokernel.dll import find_bin_dir
from geokernel.semantic import SpatialEmbeddingIndex

TITLE = "Spatial embedding search"
DATA_URL = "https://github.com/geokernel-io/GeoKernel.SampleData/releases/download/v1/netherlands_alphaearth_2018_2024_1km_v1.zip"
DATA_SHA = "6d28e052793bd19c44e6c6e0ce22b52d12e392cbf83b5df931aa90652579762b"
YEARS = [2018, 2021, 2024]
CRS_CHOICES = [("EPSG:32631", "EPSG:32631 — UTM 31N, west of 6° E"), ("EPSG:32632", "EPSG:32632 — UTM 32N, east of 6° E")]
ATTRIBUTION = ("The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind (CC BY 4.0); "
               "2018, 2021 and 2024 layers, Source Cooperative mirror, resampled to 1 km by GeoKernel.")
RESULT_LAYERS = ["query-extent", "matches", "seed"]


def years_range(first: int, last: int) -> dict:
    return {"startUtc": f"{first}-01-01T00:00:00Z", "endUtc": f"{last + 1}-01-01T00:00:00Z"}


class EmbeddingData:
    """embeddings.json (layout, places, extents), embeddings.bin (int8 vectors) and centers.bin (WGS84 cell centres)."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.meta = json.loads((directory / "embeddings.json").read_text(encoding="utf-8"))
        self.raw = (directory / "embeddings.bin").read_bytes()
        self.centers = (directory / "centers.bin").read_bytes()
        self.scale = self.meta["scale"]

    def grid(self, year: int, crs: str) -> dict:
        return next(g for g in self.meta["grids"] if g["year"] == year and g["crs"] == crs)

    def embedding(self, grid: dict, column: int, row: int) -> list[float] | None:
        start = grid["offset"] + (row * grid["width"] + column) * 64
        cell = struct.unpack_from("64b", self.raw, start)
        return None if all(v == -128 for v in cell) else [v / self.scale for v in cell]

    def cell_extent(self, grid: dict, column: int, row: int) -> list[float]:
        size = grid["cellSize"]
        x0, y1 = grid["originX"] + column * size, grid["originY"] - row * size
        return [x0, y1 - size, x0 + size, y1]

    def center(self, crs: str, column: int, row: int) -> tuple[float, float]:
        entry = next(c for c in self.meta["centers"] if c["crs"] == crs)
        return struct.unpack_from("<2f", self.centers, entry["offset"] + (row * entry["width"] + column) * 8)


def build_index(data: EmbeddingData, cancel: threading.Event, report) -> SpatialEmbeddingIndex:
    """One record per cell with data: its 1 km extent in the zone's CRS and the year as time range."""
    index = SpatialEmbeddingIndex(find_bin_dir() / "GeoKernel.Core.dll", 64, options={"method": "hnsw", "efConstruction": 64})
    total, added, started = data.meta["records"], 0, time.perf_counter()
    for grid in data.meta["grids"]:
        year, crs, zone = grid["year"], grid["crs"], grid["crs"][-2:]
        period = years_range(year, year)
        for row in range(grid["height"]):
            if cancel.is_set():
                index.close()
                raise Cancelled("Cancelled.")
            for column in range(grid["width"]):
                embedding = data.embedding(grid, column, row)
                if embedding is None:
                    continue
                index.add({"id": f"{year}-{zone}-{column}-{row}", "embedding": embedding, "crs": crs, "time": period,
                           "extent": data.cell_extent(grid, column, row), "metadata": {"year": year, "column": column, "row": row}})
                added += 1
            if row % 32 == 0:
                report(int(100 * added / total), f"Building the index: {added:,} of {total:,} records…")
    report(100, f"Index built: {added:,} records in {time.perf_counter() - started:.1f} s.")
    return index


class Window(QMainWindow):
    def __init__(self, smoke: bool = False) -> None:
        super().__init__()
        self.smoke = smoke  # --smoke: run three searches that each show one filter, print, quit
        self.exit_code = 0
        self.viewer = Viewer()
        self.viewer.set_tool(ViewerTool.PAN)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="embedding-search-prepare")
        self.cancel_event = threading.Event()
        self.future: Future | None = None
        self.data: EmbeddingData | None = None
        self.index: SpatialEmbeddingIndex | None = None
        self.last: dict | None = None
        self.output = Path(tempfile.mkdtemp(prefix="geokernel-embedding-search-"))
        self.crs_factory = CoordinateSystemFactory()
        self.setWindowTitle(TITLE + " — Python")
        self.setWindowIcon(application_icon())
        self.resize(1460, 920)

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        panel = QWidget()
        panel.setFixedWidth(420)
        side = QVBoxLayout(panel)
        query = QGroupBox("Query")
        form = QFormLayout(query)
        self.place, self.seed_year, self.crs, self.area = QComboBox(), QComboBox(), QComboBox(), QComboBox()
        self.from_year, self.to_year = QComboBox(), QComboBox()
        self.maximum = QSpinBox()
        self.maximum.setRange(1, 200)
        self.maximum.setValue(20)
        self.search_button = QPushButton("Search")
        form.addRow("Look for places like", self.place)
        form.addRow("Seed year", self.seed_year)
        form.addRow("Search in CRS", self.crs)
        form.addRow("Extent", self.area)
        years = QHBoxLayout()
        years.addWidget(self.from_year)
        years.addWidget(QLabel("to"))
        years.addWidget(self.to_year)
        form.addRow("Years", years)
        form.addRow("Matches", self.maximum)
        form.addRow(self.search_button)
        side.addWidget(query)
        filters = QGroupBox("Filters")
        self.stats = QLabel("Search to see how many records each filter rejected.")
        self.stats.setWordWrap(True)
        QVBoxLayout(filters).addWidget(self.stats)
        side.addWidget(filters)
        side.addWidget(QLabel("Matches (click to zoom):"))
        self.matches = QListWidget()
        side.addWidget(self.matches, 1)
        self.progress = QProgressBar()
        side.addWidget(self.progress)
        self.status = QLabel("Preparing the Netherlands AlphaEarth embeddings (14 MB on the first run)…")
        self.status.setWordWrap(True)
        side.addWidget(self.status)
        credit = QLabel(ATTRIBUTION)
        credit.setWordWrap(True)
        credit.setStyleSheet("color: #666")
        side.addWidget(credit)
        layout.addWidget(panel)
        layout.addWidget(self.viewer.qt_widget(auto_close=False), 1)
        self.setCentralWidget(central)
        self.controls = [self.place, self.seed_year, self.crs, self.area, self.from_year, self.to_year, self.maximum, self.search_button]
        for control in self.controls:
            control.setEnabled(False)

        self.place.currentIndexChanged.connect(self._fill_seed_years)
        self.crs.currentIndexChanged.connect(self._fill_extents)
        self.search_button.clicked.connect(self.search)
        self.matches.currentRowChanged.connect(self._zoom)
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._poll)
        self.poll_timer.start(100)
        self.future = self.pool.submit(self._prepare)

    # ------------------------------------------------------------------ preparing

    def _report(self, percent: int, message: str) -> None:
        self.progress_message = (percent, message)

    def _prepare(self) -> tuple[EmbeddingData, SpatialEmbeddingIndex]:
        data = EmbeddingData(prepare_asset(DATA_URL, DATA_SHA, "embeddings.json", self.cancel_event, self._report).parent)
        return data, build_index(data, self.cancel_event, self._report)

    def _ready(self, data: EmbeddingData, index: SpatialEmbeddingIndex) -> None:
        self.data, self.index = data, index
        # The map is in RD New, the CRS of the false-colour previews; they stay at the bottom.
        for year in YEARS:
            self.viewer.add_layer(data.directory / f"preview_{year}.tif")
            self.viewer.set_layer_opacity(0, 0.75)
        self._show_background(2024)
        for place in data.meta["places"]:
            self.place.addItem(f"{place['name']} — {place['note']}", place)
        for value, label in CRS_CHOICES:
            self.crs.addItem(label, value)
        for year in YEARS:
            self.from_year.addItem(str(year), year)
            self.to_year.addItem(str(year), year)
        self.from_year.setCurrentIndex(2)
        self.to_year.setCurrentIndex(2)
        self._fill_seed_years()
        self._fill_extents()
        for control in self.controls:
            control.setEnabled(True)
        self.viewer.set_view_extent((0, 300000, 300000, 625000))
        self.progress.setValue(100)
        self.status.setText(f"Ready: {len(index):,} records (3 years × 2 UTM zones). Pick a place, a CRS, an extent and years, then Search.")
        if self.smoke:
            QTimer.singleShot(200, self._run_checks)

    def _fill_seed_years(self) -> None:
        place = self.place.currentData()
        self.seed_year.clear()
        for year in place["years"] if place else []:
            self.seed_year.addItem(str(year), year)
        self.seed_year.setCurrentIndex(self.seed_year.count() - 1)

    def _fill_extents(self) -> None:
        self.area.clear()
        for extent in self.data.meta["extents"] if self.data else []:
            if extent["crs"] == self.crs.currentData():
                self.area.addItem(extent["name"], extent)

    def _show_background(self, year: int) -> None:
        # The previews are the bottom three layers: 2018 at the very bottom, then 2021, then 2024.
        count = self.viewer.layer_count()
        for offset, preview_year in enumerate(YEARS):
            self.viewer.set_layer_visible(count - 1 - offset, preview_year == year)

    # ------------------------------------------------------------------ searching

    def search(self) -> None:
        first, last = sorted((self.from_year.currentData(), self.to_year.currentData()))
        self.run(self.place.currentData(), self.seed_year.currentData(), self.crs.currentData(), self.area.currentData(), first, last,
                 self.maximum.value())

    def run(self, place: dict, seed_year: int, crs: str, extent: dict, first: int, last: int, maximum: int = 20) -> bool:
        """The query: the seed cell's embedding with the CRS, extent and time filters."""
        data = self.data
        seed_grid = data.grid(seed_year, place["crs"])
        request = {"embedding": data.embedding(seed_grid, place["column"], place["row"]), "extent": extent["extent"], "crs": crs,
                   "time": years_range(first, last), "maximumResults": maximum}
        started = time.perf_counter()
        result = self.index.query(request)
        elapsed = (time.perf_counter() - started) * 1000
        self.last = result
        matches = result["matches"]
        budget = " (evaluation budget reached)" if result["candidateBudgetReached"] else ""
        cross = (f"The seed is a cell in {place['crs']}; its embedding is compared with records in {crs}, never its extent."
                 if place["crs"] != crs else "Every match shares the query's CRS, intersects its extent and lies in its years.")
        self.stats.setText(f"{len(matches)} matches in {elapsed:.1f} ms among {len(self.index):,} records.\n"
                           f"Similarity evaluated: {result['candidatesExamined']:,}{budget}\n"
                           f"Rejected by the CRS filter (not {crs}): {result['crsRejected']:,}\n"
                           f"Rejected by the extent filter (outside {extent['name']}): {result['spatialRejected']:,}\n"
                           f"Rejected by the time filter (not {first}–{last}): {result['temporalRejected']:,}\n{cross}")
        self.matches.blockSignals(True)
        self.matches.clear()
        for rank, match in enumerate(matches, 1):
            self.matches.addItem(f"#{rank}  {match['metadata']['year']}  similarity {match['similarity']:.3f}  ({match['id']})")
        self.matches.blockSignals(False)
        self._show_results(place, crs, extent, matches)
        self._show_background(last)
        self.status.setText(f"Seed: {place['name']}, {seed_year} (cell {place['column']}, {place['row']} in {place['crs']}).")
        # The guarantee: nothing comes from outside the filters.
        box = extent["extent"]
        return bool(matches) and all(
            m["crs"] == crs and first <= m["metadata"]["year"] <= last
            and m["extent"][0] <= box[2] and m["extent"][2] >= box[0] and m["extent"][1] <= box[3] and m["extent"][3] >= box[1]
            for m in matches)

    def _show_results(self, place: dict, crs: str, extent: dict, matches: list[dict]) -> None:
        """GeoJSON layers in WGS84 (the cell centres from centers.bin); the viewer projects them onto the map."""
        def collection(features):
            return {"type": "FeatureCollection", "features": features}

        point = lambda lon, lat, properties: {"type": "Feature", "properties": properties,  # noqa: E731
                                              "geometry": {"type": "Point", "coordinates": [lon, lat]}}
        layers = {
            "query-extent": collection([{"type": "Feature", "properties": {"name": extent["name"]},
                                         "geometry": {"type": "Polygon", "coordinates": [extent["outline"]]}}]),
            "matches": collection([point(*self.data.center(m["crs"], m["metadata"]["column"], m["metadata"]["row"]),
                                         {"rank": i + 1, "similarity": m["similarity"], "year": m["metadata"]["year"]})
                                   for i, m in enumerate(matches)]),
            "seed": collection([point(place["lon"], place["lat"], {"name": place["name"]})]),
        }
        styles = {
            "query-extent": {"lineColor": "#FFD400", "lineWidth": 2.0, "fillOpacity": 0},
            "matches": {"pointColor": "#E31A1C", "fillColor": "#E31A1C", "lineColor": "#7F0000", "pointSize": 9.0, "lineWidth": 1.0},
            "seed": {"pointColor": "#1F78B4", "fillColor": "#1F78B4", "lineColor": "#FFFFFF", "pointSize": 12.0, "lineWidth": 1.5},
        }
        for name in RESULT_LAYERS:
            self.viewer.remove_layer_by_name(name)
            path = self.output / f"{name}.geojson"
            path.write_text(json.dumps(layers[name]), encoding="utf-8")
            self.viewer.add_layer(path)
            self.viewer.set_layer_style(0, styles[name])
        self.viewer.refresh_layers()

    def _zoom(self, row: int) -> None:
        if self.last is None or row < 0 or row >= len(self.last["matches"]):
            return
        # The match is in a UTM zone, the map in RD New (the previews' CRS).
        match = self.last["matches"][row]
        e = match["extent"]
        x, y = self.crs_factory.transform_point(int(match["crs"][5:]), 28992, (e[0] + e[2]) / 2, (e[1] + e[3]) / 2)
        self.viewer.set_view_extent((x - 8000, y - 8000, x + 8000, y + 8000))

    def _run_checks(self) -> None:
        meta = self.data.meta
        place = {p["name"]: p for p in meta["places"]}
        extent = {(e["crs"], e["name"]): e for e in meta["extents"]}
        checks = [
            ("time: solar park 2024, zone 31, 2018 only",
             (place["Solar park"], 2024, "EPSG:32631", extent[("EPSG:32631", "Whole zone 31 (west of 6° E)")], 2018, 2018)),
            ("extent: greenhouses 2024, zone 31, Randstad, all years",
             (place["Greenhouses"], 2024, "EPSG:32631", extent[("EPSG:32631", "Randstad")], 2018, 2024)),
            ("crs: solar park 2024 (zone 31) searched in zone 32, Groningen and Drenthe, 2024",
             (place["Solar park"], 2024, "EPSG:32632", extent[("EPSG:32632", "Groningen and Drenthe")], 2024, 2024)),
        ]
        results = []
        for label, arguments in checks:
            ok = self.run(*arguments)
            r = self.last
            best = r["matches"][0]["similarity"] if r["matches"] else 0
            print(f"smoke | {label}: {'ok' if ok else 'FAILED'} — {len(r['matches'])} matches, best {best:.3f}, "
                  f"rejected crs {r['crsRejected']} / extent {r['spatialRejected']} / time {r['temporalRejected']}", flush=True)
            results.append(ok)
        self.exit_code = 0 if all(results) else 2
        QTimer.singleShot(1500, self.close)

    # ------------------------------------------------------------------ lifetime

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
                self._ready(*future.result())
            except Cancelled:
                self.status.setText("Cancelled.")
            except Exception as error:  # noqa: BLE001 - shown to the user
                self.status.setText(str(error))
                if self.smoke:
                    print(f"smoke | error: {error}", flush=True)
                    self.exit_code = 2
                    QTimer.singleShot(0, self.close)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        self.cancel_event.set()
        self.poll_timer.stop()
        self.pool.shutdown(wait=True, cancel_futures=True)
        if self.index is not None:
            self.index.close()
            self.index = None
        self.viewer.close()
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    window = Window(smoke="--smoke" in sys.argv[1:])
    window.show()
    code = app.exec()
    return window.exit_code or code


if __name__ == "__main__":
    sys.exit(main())
