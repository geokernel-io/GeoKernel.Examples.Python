"""Classify every point of an aerial LiDAR crop with a GeoKernel AI model and compare the result
with the provider's own classes in the 3D viewer.

The sample (swisstopo swissSURFACE3D, Zurich) and the model package (geokernel.pointcloud-classifier/1)
are downloaded once, SHA-256 verified against point_cloud_classification-*-assets.json and cached in
data/. Classification runs through GeoKernel.AI (`geokernel.ai.AI.classify_point_cloud`) on a worker
thread and writes a new LAS file; the input file is not changed.
"""

import argparse
import sys
import threading
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDockWidget, QFormLayout, QHeaderView, QLabel,
    QMainWindow, QMessageBox, QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QWidget,
)

import dsm_support as ds
from common import DATA_DIR, application_icon
from point_cloud import PointCloudViewer

ROOT_DIR = Path(__file__).resolve().parent
SAMPLE_ASSETS = ROOT_DIR / "point_cloud_classification-sample-assets.json"
MODEL_ASSETS = ROOT_DIR / "point_cloud_classification-model-assets.json"
AGENT = "GeoKernel-PointCloudClassification-Python/1.0"
SAMPLE_FILE = "zurich_2677_1251_crop.laz"
PREVIEW_POINTS = 250000
# Point styles of GeoKernel3D_SetPointCloudStyle.
HEIGHT, INTENSITY, CLASSIFICATION = 1, 2, 3
# The viewer's classification colours (ASPRS / LiDAR HD codes).
BASE_COLORS = [(170, 170, 170), (230, 210, 160), (150, 105, 65), (70, 185, 80), (30, 145, 50), (15, 105, 30),
               (235, 95, 65), (235, 40, 235), (230, 200, 30), (50, 140, 240)]
CLASS_COLORS = {10: (125, 85, 165), 11: (95, 95, 100), 12: (205, 205, 205), 13: (250, 165, 40), 14: (250, 165, 40),
                15: (250, 165, 40), 16: (250, 165, 40), 17: (165, 60, 205), 18: (255, 0, 140), 64: (0, 190, 200),
                65: (255, 150, 200), 66: (185, 150, 255)}


def class_color(code):
    return QColor(*CLASS_COLORS.get(code, BASE_COLORS[code % 10]))


class Job:
    """Result of a worker thread, read by the GUI thread's poll timer."""

    def __init__(self, target):
        self.result = self.error = None
        self.percent, self.message = 0, ""
        self.thread = threading.Thread(target=self._run, args=(target,), daemon=True)
        self.thread.start()

    def _run(self, target):
        try:
            self.result = target(self)
        except Exception as error:  # reported on the GUI thread
            self.error = error

    def done(self):
        return not self.thread.is_alive()


class PointCloudClassificationWindow(QMainWindow):
    def __init__(self, arguments):
        super().__init__()
        self.arguments = arguments
        self.cancel = threading.Event()
        self.input = self.output = self.package = None
        self.prepare = self.classify_job = None
        self.classified = False
        self.loaded_path = None
        self.loading = self.framed = False
        self.setWindowTitle("PointCloudClassification — GeoKernel")
        self.setWindowIcon(application_icon())
        self.resize(1360, 860)
        self.viewer = PointCloudViewer(self)
        self.setCentralWidget(self.viewer)

        panel = QWidget()
        form = QFormLayout(panel)

        def caption(text):
            label = QLabel(text)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(label)
            return label

        caption("<b>Zurich, swissSURFACE3D</b><br>300 × 300 m aerial LiDAR crop")
        self.provider = QComboBox()
        self.provider.addItem("CPU", "cpu")
        self.provider.addItem("CUDA (falls back to CPU)", "cuda")
        form.addRow("Run on", self.provider)
        self.classify = QPushButton("Classify with AI")
        self.classify.clicked.connect(self.start_classification)
        form.addRow(self.classify)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        form.addRow(self.progress)
        self.display = QComboBox()
        self.display.addItems(["AI classes", "Source classes (swisstopo)", "Height", "Intensity"])
        self.display.setCurrentIndex(1)
        self.display.currentIndexChanged.connect(self.show_display)
        form.addRow("Display", self.display)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Class", "AI points", "Share", "Source points", "IoU"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setMinimumHeight(260)
        form.addRow(self.table)
        self.summary = caption("Not classified yet.")
        caption("The model labels every point; the preview shows 250,000 evenly sampled points, the same ones "
                "for the AI and the source classes. IoU compares with the provider's classes mapped to the "
                "model's classes (3/4/5 vegetation, 1 other). Point cloud: swisstopo swissSURFACE3D (free "
                "geodata, attribution required). Model: GeoKernel, trained on IGN FRACTAL (Etalab Open "
                "Licence 2.0).")
        caption("Left drag: pan\nWheel/right drag: zoom\nMiddle/Ctrl+left drag: orbit\nShift+left drag: look")
        reset = QPushButton("Reset view")
        reset.clicked.connect(lambda: self.perform(self.viewer.reset_camera))
        form.addRow(reset)
        dock = QDockWidget("Classification", self)
        dock.setFeatures(QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
        dock.setMinimumWidth(430)
        dock.setWidget(panel)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)

        self.poll = QTimer(self)
        self.poll.setInterval(100)
        self.poll.timeout.connect(self.poll_work)
        self.set_busy(True)

    # ----- helpers ---------------------------------------------------------------------------------
    def perform(self, action):
        try:
            action()
        except Exception as error:
            self.statusBar().showMessage(str(error))

    def set_busy(self, busy):
        self.classify.setEnabled(not busy and self.input is not None)
        self.provider.setEnabled(not busy)
        self.display.setEnabled(not busy and self.input is not None)

    def fail(self, title, error):
        self.statusBar().showMessage(title)
        QMessageBox.warning(self, "PointCloudClassification", str(error))

    # ----- data ------------------------------------------------------------------------------------
    def start(self):
        def prepare(job):
            def progress(percent, message):
                job.percent, job.message = percent, message
            sample = ds.prepare_sample(ds.read_json(SAMPLE_ASSETS), DATA_DIR, self.arguments.sample_archive,
                                       ds.read_json(SAMPLE_ASSETS)["url"], self.cancel, progress, AGENT)
            model_assets = ds.read_json(MODEL_ASSETS)
            package = ds.prepare_sample(model_assets, DATA_DIR, self.arguments.model_archive, model_assets["url"],
                                        self.cancel, progress, AGENT,
                                        "The model ZIP must be published; pass --model-archive to use a local copy.")
            return sample, package

        self.statusBar().showMessage("Preparing the point cloud and the model…")
        self.prepare = Job(prepare)
        self.poll.start()

    def load(self, path, style):
        self.viewer.initialize()
        self.viewer.set_point_style(style)
        if path == self.loaded_path:
            return
        self.viewer.load_cloud(path, PREVIEW_POINTS)
        self.loaded_path = path
        self.loading = True
        self.set_busy(True)
        self.poll.start()

    def show_display(self):
        if self.input is None or self.loading:
            return
        choice = self.display.currentIndex()
        path = self.output if choice == 0 and self.classified else self.input
        style = CLASSIFICATION if choice <= 1 else HEIGHT if choice == 2 else INTENSITY
        self.perform(lambda: self.load(path, style))

    # ----- classification --------------------------------------------------------------------------
    def start_classification(self):
        if self.classify_job or self.input is None:
            return
        request = {"packagePath": str(self.package), "inputPath": str(self.input), "outputPath": str(self.output),
                   "provider": self.provider.currentData(), "fallbackToCpu": True}

        def classify(job):
            from geokernel.ai import AI

            def progress(state):
                if state["totalTiles"]:
                    job.percent = 100 * state["completedTiles"] // state["totalTiles"]
            return AI().classify_point_cloud(request, progress)

        self.progress.setValue(0)
        self.set_busy(True)
        self.statusBar().showMessage("Classifying every point…")
        self.classify_job = Job(classify)
        self.poll.start()

    def fill_table(self, result):
        classes = result["classes"]
        evaluation = result.get("evaluation")
        scores = {c["name"]: c for c in evaluation["classes"]} if evaluation else {}
        total = result["points"]
        self.table.setRowCount(len(classes))
        for row, item in enumerate(classes):
            swatch = QPixmap(14, 14)
            swatch.fill(class_color(item["code"]))
            self.table.setItem(row, 0, QTableWidgetItem(QIcon(swatch), f'{item["name"]} ({item["code"]})'))
            score = scores.get(item["name"])
            reference = score["referencePoints"] if score else None
            cells = [f'{item["points"]:,}', f'{100 * item["points"] / total:.1f} %' if total else "–",
                     f"{reference:,}" if reference is not None else "–",
                     f'{score["iou"]:.3f}' if reference else "–"]
            for column, text in enumerate(cells, start=1):
                cell = QTableWidgetItem(text)
                cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row, column, cell)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        text = (f'{total:,} points in {result["windows"]} windows on {result["provider"]}, '
                f'{result["elapsedMilliseconds"] / 1000:.1f} s.')
        if result.get("fallbackReason"):
            text += " " + result["fallbackReason"]
        if evaluation:
            text += (f'\nAgreement with the source classes: {100 * evaluation["overallAccuracy"]:.1f} % of points; '
                     f'mean IoU {evaluation["meanIou"]:.3f} over the {evaluation["meanIouClasses"]} classes the '
                     "source contains.")
        self.summary.setText(text)

    # ----- polling ---------------------------------------------------------------------------------
    def poll_work(self):
        busy = False
        if self.prepare:
            if not self.prepare.done():
                self.progress.setValue(self.prepare.percent)
                self.statusBar().showMessage(self.prepare.message)
                return
            job, self.prepare = self.prepare, None
            if job.error:
                self.fail("Sample or model unavailable. Restart to retry.", job.error)
                return
            sample, self.package = job.result
            self.input = sample / SAMPLE_FILE
            self.output = sample / "classified" / "zurich_2677_1251_crop_ai.las"
            self.output.parent.mkdir(parents=True, exist_ok=True)
            self.progress.setValue(0)
            self.statusBar().showMessage("Reading the point cloud preview…")
            self.perform(lambda: self.load(self.input, CLASSIFICATION))
        if self.loading:
            try:
                state = self.viewer.poll_load()
            except Exception as error:
                state = -1
                self.statusBar().showMessage(str(error))
            if state == 0:
                busy = True
            else:
                self.loading = False
                if state == 1:
                    if not self.framed:
                        self.framed = True
                        self.perform(self.viewer.reset_camera)
                    cloud = self.viewer.cloud_state()
                    which = "AI classes" if self.loaded_path == self.output else "Source"
                    self.statusBar().showMessage(
                        f'{which}: {int(cloud["total"]):,} points, preview {int(cloud["sample"]):,}.')
                else:
                    self.loaded_path = None
        if self.classify_job:
            if not self.classify_job.done():
                self.progress.setValue(self.classify_job.percent)
                busy = True
            else:
                job, self.classify_job = self.classify_job, None
                if job.error:
                    self.progress.setValue(0)
                    self.fail("Classification failed.", job.error)
                elif job.result.get("cancelled"):
                    self.progress.setValue(0)
                    self.statusBar().showMessage("Classification cancelled.")
                else:
                    self.progress.setValue(100)
                    self.classified = True
                    self.loaded_path = None
                    self.fill_table(job.result)
                    self.display.blockSignals(True)
                    self.display.setCurrentIndex(0)
                    self.display.blockSignals(False)
                    self.perform(lambda: self.load(self.output, CLASSIFICATION))
                    self.statusBar().showMessage("Classified file: " + str(self.output))
                    busy = self.loading
        self.set_busy(busy)
        if not busy:
            self.poll.stop()

    def closeEvent(self, event):
        self.cancel.set()
        if self.classify_job:
            self.statusBar().showMessage("Waiting for the classification to finish…")
            self.classify_job.thread.join()
        self.poll.stop()
        self.viewer.close_viewer()
        super().closeEvent(event)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sample-archive", help="Use this local sample ZIP instead of downloading it.")
    parser.add_argument("--model-archive", help="Use this local model ZIP instead of downloading it.")
    arguments = parser.parse_args()
    app = QApplication(sys.argv[:1])
    app.setApplicationName("PointCloudClassification")
    app.setWindowIcon(application_icon())
    try:
        window = PointCloudClassificationWindow(arguments)
    except Exception as error:
        QMessageBox.critical(None, "PointCloudClassification", str(error))
        return 1
    app.aboutToQuit.connect(window.viewer.close_viewer)
    window.show()
    QTimer.singleShot(0, window.start)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
