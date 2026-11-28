"""What is in this area? Describe an area of an aerial photo, mark objects, ask questions.

Python port of the Qt VlmImageQA example. Florence-2 runs on this computer and describes the
picked area or marks objects named in plain language (e.g. car); a remote vision model answers
questions about the area when GEOKERNEL_LLM_PROVIDER / GEOKERNEL_LLM_MODEL and the provider's key
are set (the area's pixels are then sent to that provider). geokernel.vlm, C ABI
GeoKernelVlmAssistant_*. Needs a geokernel package with the VLM assistant API (newer than 1.5.40).

    python vlm_image_qa.py [--smoke]

GEOKERNEL_FLORENCE2_PACKAGE (florence2.geokernel.json of an extracted package) skips the model download.
"""

from __future__ import annotations

import os
import sys
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QApplication, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QProgressBar, QPushButton, QTextBrowser,
    QVBoxLayout, QWidget,
)

from common import application_icon
from geoai_support import Cancelled, prepare_asset
from geokernel import Viewer, ViewerTool

try:
    from geokernel.vlm import VlmAssistant, VlmError
except ImportError:  # geokernel 1.5.40 and earlier
    VlmAssistant = None

TITLE = "What is in this area?"
PHOTO_URL = "https://github.com/geokernel-io/GeoKernel.SampleData/releases/download/v1/almere_oosterwold_series_2016_2025_v1.zip"
PHOTO_SHA = "080742d758d9c471ee23cebd379821f61c2e5b28a28947f20ac6e20f5cc44f4d"
PHOTO = "oosterwold_2025-epsg25831-50cm.tif"
MODEL_URL = "https://pub-00d214f25f754884b22349c19ac37bbf.r2.dev/geokernel-models/microsoft-florence-2-base-ft-fp32-geokernel-onnx-v1.zip"
MODEL_SHA = "d848b2a7cbb2b1b2a68c6387abd6c5d0c79575d5b89a93f3373053d950b9e20a"
MODEL = "florence2.geokernel.json"
# Example areas in EPSG:25831 (the CRS of the photo and of the map), 512 x 512 pixels each.
PRESETS = [
    ("Houses", "Detached houses with gardens", (657883, 5800850, 658139, 5801106)),
    ("Road crossing", "Houses along a road crossing", (657683, 5800550, 657939, 5800806)),
    ("Round garden", "A circular building and garden plots", (658233, 5800450, 658489, 5800706)),
]
CREDIT = "Aerial photo: Beeldmateriaal Nederland / PDOK (CC BY 4.0). Florence-2: Microsoft (MIT)."


class Window(QMainWindow):
    def __init__(self, smoke: bool = False) -> None:
        super().__init__()
        self.smoke = smoke  # --smoke: describe the houses, mark cars (and ask), print, quit
        self.smoke_step = 0
        self.viewer = Viewer()
        self.viewer.set_tool(ViewerTool.PAN)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vlm-prepare")
        self.cancel_event = threading.Event()
        self.future: Future | None = None
        self.vlm = None
        self.revision = 0
        self.setWindowTitle(TITLE + " — Python")
        self.setWindowIcon(application_icon())
        self.resize(1400, 900)

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        panel = QWidget()
        panel.setFixedWidth(420)
        controls = QVBoxLayout(panel)
        presets = QGroupBox("Example areas")
        row = QHBoxLayout(presets)
        self.buttons = []
        for index, (name, note, _) in enumerate(PRESETS):
            button = QPushButton(name)
            button.setToolTip(note)
            button.clicked.connect(lambda _=False, i=index: self.pick(i))
            row.addWidget(button)
            self.buttons.append(button)
        controls.addWidget(presets)
        self.interactive = QPushButton("Pick an area on the map (drag a box or click)")
        self.interactive.setCheckable(True)
        controls.addWidget(self.interactive)
        describe = QHBoxLayout()
        self.describe_button = QPushButton("Describe")
        self.detail_button = QPushButton("In detail")
        describe.addWidget(self.describe_button)
        describe.addWidget(self.detail_button)
        controls.addLayout(describe)
        ask = QHBoxLayout()
        self.question = QLineEdit("How many houses are in this area?")
        self.ask_button = QPushButton("Ask")
        ask.addWidget(self.question, 1)
        ask.addWidget(self.ask_button)
        controls.addLayout(ask)
        mark = QHBoxLayout()
        self.prompt = QLineEdit("car")
        self.mark_button = QPushButton("Mark")
        mark.addWidget(self.prompt, 1)
        mark.addWidget(self.mark_button)
        controls.addLayout(mark)
        self.answer = QTextBrowser()
        controls.addWidget(self.answer, 1)
        self.progress = QProgressBar()
        controls.addWidget(self.progress)
        self.status = QLabel("Preparing the aerial photo (56 MB) and the Florence-2 model (1 GB) on the first run…")
        self.status.setWordWrap(True)
        controls.addWidget(self.status)
        credit = QLabel(CREDIT)
        credit.setWordWrap(True)
        controls.addWidget(credit)
        layout.addWidget(panel)
        layout.addWidget(self.viewer.qt_widget(auto_close=False), 1)
        self.setCentralWidget(central)
        self.actions = [*self.buttons, self.interactive, self.describe_button, self.detail_button, self.ask_button, self.mark_button]
        self._enable(False)

        self.interactive.toggled.connect(lambda on: self.vlm.set_interactive(on))
        self.describe_button.clicked.connect(lambda: self.run(lambda: self.vlm.describe("caption", wait=False)))
        self.detail_button.clicked.connect(lambda: self.run(lambda: self.vlm.describe("paragraph", wait=False)))
        self.ask_button.clicked.connect(lambda: self.run(lambda: self.vlm.ask(self.question.text(), wait=False)))
        self.mark_button.clicked.connect(lambda: self.run(lambda: self.vlm.find(self.prompt.text(), wait=False)))
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._poll)
        self.poll_timer.start(100)
        self.future = self.pool.submit(self._prepare)

    def _enable(self, enabled: bool) -> None:
        for widget in self.actions:
            widget.setEnabled(enabled)
        if enabled and self.vlm is not None and not self.vlm.info()["remote"]:
            self.ask_button.setEnabled(False)
            self.question.setEnabled(False)
            self.question.setPlaceholderText("Set GEOKERNEL_LLM_PROVIDER to ask questions")

    def _report(self, percent: int, message: str) -> None:
        self.progress_message = (percent, message)

    def _prepare(self) -> tuple[Path, Path]:
        photo = prepare_asset(PHOTO_URL, PHOTO_SHA, PHOTO, self.cancel_event, self._report)
        local = os.environ.get("GEOKERNEL_FLORENCE2_PACKAGE")
        model = Path(local) if local else prepare_asset(MODEL_URL, MODEL_SHA, MODEL, self.cancel_event, self._report)
        return photo, model

    def _ready(self, photo: Path, model: Path) -> None:
        self.viewer.add_layer(photo)
        self.status.setText("Loading Florence-2…")
        options = {"localModel": str(model)}
        if os.environ.get("GEOKERNEL_LLM_PROVIDER"):
            options["remote"] = True  # questions go to the configured provider
        self.vlm = VlmAssistant(self.viewer, photo, options)
        self.viewer.set_view_extent((657533, 5800382, 658557, 5801406))
        self.progress.setValue(100)
        remote = self.vlm.info()["remote"]
        self.status.setText("Ready: Florence-2 on this computer" + (", questions go to the remote model." if remote else
                            ". Set GEOKERNEL_LLM_PROVIDER to ask questions."))
        self._enable(True)
        if self.smoke:
            self.pick(0)
            self.run(lambda: self.vlm.describe("caption", wait=False))

    def pick(self, index: int) -> None:
        try:
            self.vlm.set_area(*PRESETS[index][2])
            self.vlm.zoom_to_area()
        except VlmError as error:
            self.status.setText(str(error))

    def run(self, start) -> None:
        try:
            start()
        except VlmError as error:
            self.status.setText(str(error))
            return
        self._enable(False)
        self.status.setText("Working… (Florence-2 on this computer, or the remote model for questions)")

    def _show(self, result: dict) -> None:
        self._enable(True)
        if "error" in result:
            self.status.setText(result["error"])
            return
        where = "remote" if result.get("remote") else "local"
        self.status.setText(f"{result['kind']}: {result['model']} ({where}), {result['elapsedMs'] / 1000:.1f} s")
        if result["kind"] == "find":
            self.answer.setHtml(f"<p>{len(result['objects'])} objects marked as <i>{result['prompt']}</i> (red boxes). "
                                "The model reports no confidence: review them.</p>")
        else:
            question = f"<p><b>{result['question']}</b></p>" if result.get("question") else ""
            self.answer.setHtml(question + f"<p>{result['text']}</p>")
        if self.smoke:
            self._smoke(result)

    def _smoke(self, result: dict) -> None:
        if result["kind"] == "describe":
            print(f"describe: {result['text']} ({result['elapsedMs']:.0f} ms)")
            self.run(lambda: self.vlm.find("car", wait=False))
        elif result["kind"] == "find":
            print(f"find car: {len(result['objects'])} objects ({result['elapsedMs']:.0f} ms)")
            if self.vlm.info()["remote"]:
                self.run(lambda: self.vlm.ask("How many houses are in this area?", wait=False))
            else:
                QTimer.singleShot(300, self.close)
        else:
            print(f"ask: {result['text']} ({result['elapsedMs']:.0f} ms)")
            QTimer.singleShot(300, self.close)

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
                    print(f"error: {error}")
                    QTimer.singleShot(0, self.close)
        # Runs finish inside the viewer (also those started on the map); pick up their results.
        if self.vlm is not None and self.vlm.revision != self.revision:
            self.revision = self.vlm.revision
            self._show(self.vlm.result())

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        self.cancel_event.set()
        self.poll_timer.stop()
        self.pool.shutdown(wait=True, cancel_futures=True)
        if self.vlm is not None:
            self.vlm.wait(600)
            self.vlm.close()
            self.vlm = None
        self.viewer.close()
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    if VlmAssistant is None:
        print("This example needs a geokernel package with the VLM assistant API (newer than 1.5.40).")
        return 1
    window = Window(smoke="--smoke" in sys.argv[1:])
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
