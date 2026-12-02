"""Agent Map Assistant: natural-language map requests as validated, previewed and recorded workflows.

Python port of the Qt AgentMapAssistant example, built on the SDK chat panel
(geokernel.agent_panel.GisAgentPanel, roadmap AGT-05). A planner (an LLM, or the offline
demo with prepared plans) proposes a workflow DSL v2 plan; GeoKernel validates it, the plan
is shown before anything runs, steps that change data need the user's confirmation of that
exact plan, and every executed workflow is undoable and recorded with hash-chained
provenance. Needs a geokernel package with the agent panel (newer than 1.5.40).

    python agent_map_assistant.py [--smoke]

--smoke runs the six prepared requests through the panel, prints one line per request and quits.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QHBoxLayout, QMainWindow, QMessageBox, QPushButton, QSplitter, QVBoxLayout, QWidget

from common import application_icon
from geokernel import Viewer, ViewerTool

try:
    from geokernel.agent_panel import GisAgentPanel
except ImportError:  # geokernel 1.5.40 and earlier
    GisAgentPanel = None

DATA_DIR = Path(__file__).resolve().parent / "agent_map_assistant-data"
TITLE = "Agent Map Assistant"

# Bottom to top; each new layer becomes index 0.
LAYERS = [
    ("parks.geojson", {"fillColor": "#A1D99B", "fillOpacity": 255, "lineColor": "#41AB5D", "lineWidth": 1.0}),
    ("streets.geojson", {"lineColor": "#9E9E9E", "lineWidth": 3.0}),
    ("buildings.geojson", {"fillColor": "#E7D8C3", "fillOpacity": 255, "lineColor": "#A08B70", "lineWidth": 0.8}),
    ("schools.geojson", {"pointColor": "#2171B5", "fillColor": "#2171B5", "lineColor": "#08306B", "pointSize": 12.0, "lineWidth": 1.2}),
]


def load_demo() -> dict:
    return json.loads((DATA_DIR / "agent-demo.json").read_text(encoding="utf-8"))


class AgentMapAssistant(QMainWindow):
    def __init__(self, smoke: bool = False) -> None:
        super().__init__()
        self.smoke = smoke
        self.smoke_result = 1
        self.demo = load_demo()
        self.viewer = Viewer()
        self.viewer.set_tool(ViewerTool.PAN)
        self.viewer_widget = self.viewer.qt_widget()
        self.initialized = False

        self.setWindowTitle(TITLE)
        self.setWindowIcon(application_icon())
        self.resize(1360, 820)

        root = QWidget(self)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        toolbar = QWidget(root)
        bar = QHBoxLayout(toolbar)
        bar.setContentsMargins(6, 4, 6, 4)
        full = QPushButton("Full Extent", toolbar)
        full.clicked.connect(self.viewer.full_extent)
        bar.addWidget(full)
        bar.addStretch(1)

        self.panel = GisAgentPanel(root)
        splitter = QSplitter(Qt.Orientation.Horizontal, root)
        splitter.addWidget(self.viewer_widget)
        splitter.addWidget(self.panel)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([920, 440])
        layout.addWidget(toolbar)
        layout.addWidget(splitter, 1)
        self.setCentralWidget(root)

    def initialize_viewer(self) -> None:
        if self.initialized:
            return
        self.initialized = True
        self.viewer.resize(self.viewer_widget.width(), self.viewer_widget.height())
        self.viewer.show()
        try:
            for name, style in LAYERS:
                self.viewer.add_layer(DATA_DIR / name)
                self.viewer.set_layer_style(0, style)
            self.viewer.refresh_layers()
            self.viewer.full_extent()
            if self.smoke:
                os.environ.pop("GEOKERNEL_LLM_PROVIDER", None)  # the smoke test always uses the prepared plans
            conversation = self.panel.attach(
                self.viewer,
                grounding_notes=self.demo["groundingNotes"],
                prepared_plans={item["request"]: item["proposal"] for item in self.demo["requests"]},
            )
            self.statusBar().showMessage(conversation.planner_description)
        except Exception as error:
            if self.smoke:
                print(f"smoke: failed: {error}", file=sys.stderr)
                self.close()
                return
            QMessageBox.critical(self, TITLE, f"The map could not be prepared:\n{error}")
            return
        if self.smoke:
            QTimer.singleShot(0, self.run_smoke)

    def run_smoke(self) -> None:
        conversation = self.panel.conversation
        try:
            for item in self.demo["requests"]:
                conversation.submit(item["request"])
                if not conversation.has_plan:
                    raise RuntimeError(f"No plan for '{item['request']}': {self.panel.conversation_text().splitlines()[-1]}")
                confirmed = conversation.needs_confirmation
                result = self.panel.run_pending()
                if not result or result.get("status") != "executed":
                    raise RuntimeError(f"'{item['request']}' did not run: {result and result.get('message')}")
                last = [line.strip() for line in (result.get("report") or "").splitlines() if line.strip()]
                print(f"{item['request']}{' [confirmed]' if confirmed else ''}: {last[-1] if last else ''}")
            workflows = conversation.undoable_workflows
            conversation.undo_last()
            undone = conversation.undoable_workflows == workflows - 1
            summary = conversation.provenance()[0].split(".")[0]
            print(f"undo: {'ok' if undone else 'failed'}; provenance: {summary}")
            self.smoke_result = 0 if undone else 1
            print("smoke: passed" if undone else "smoke: failed")
        except Exception as error:
            print(f"smoke: failed: {error}", file=sys.stderr)
        self.close()

    def showEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().showEvent(event)
        QTimer.singleShot(0, self.initialize_viewer)

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self.panel.detach()
        try:
            self.viewer.close()
        except Exception:
            pass
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    smoke = "--smoke" in sys.argv[1:]
    if GisAgentPanel is None:
        message = "This geokernel package has no agent panel. AgentMapAssistant needs a geokernel release newer than 1.5.40."
        if smoke:
            print(f"smoke: failed: {message}", file=sys.stderr)
        else:
            QMessageBox.critical(None, TITLE, message)
        return 1
    window = AgentMapAssistant(smoke)
    window.show()
    code = app.exec()
    return window.smoke_result if smoke else code


if __name__ == "__main__":
    sys.exit(main())
