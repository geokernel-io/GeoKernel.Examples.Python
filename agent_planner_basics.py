"""Agent Planner Basics: how a natural-language request becomes a safe, recorded map operation.

Python port of the Qt AgentPlannerBasics example. Every request goes through the planner's
five stages, one at a time:

    1 request -> 2 proposal (workflow DSL v2) -> 3 validation -> 4 deterministic execution -> 5 provenance

Five lessons show what each stage guarantees: a plan that runs, the same plan giving the
same result, proposals that never run, confirmation bound to one exact plan, and a
provenance record that shows any change made to it. The lessons run offline with
prepared proposals; your own requests need an LLM (GEOKERNEL_LLM_PROVIDER).
Needs a geokernel package with the agent API (newer than 1.5.40).

    python agent_planner_basics.py [--smoke]
"""

from __future__ import annotations

import copy
import json
import os
import sys
import threading
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from common import application_icon
from geokernel import Viewer, ViewerTool

try:
    from geokernel.agent import GisAgent, propose
except ImportError:  # geokernel 1.5.40 and earlier
    GisAgent = None

DATA_DIR = Path(__file__).resolve().parent / "agent_planner_basics-data"
TITLE = "Agent Planner Basics"

# Bottom to top; each new layer becomes index 0.
LAYERS = [
    ("parks.geojson", {"fillColor": "#A1D99B", "fillOpacity": 255, "lineColor": "#41AB5D", "lineWidth": 1.0}),
    ("streets.geojson", {"lineColor": "#9E9E9E", "lineWidth": 3.0}),
    ("buildings.geojson", {"fillColor": "#E7D8C3", "fillOpacity": 255, "lineColor": "#A08B70", "lineWidth": 0.8}),
    ("schools.geojson", {"pointColor": "#2171B5", "fillColor": "#2171B5", "lineColor": "#08306B", "pointSize": 12.0, "lineWidth": 1.2}),
]

LESSONS = [
    "1. A plan that reads data and changes the view",
    "2. Same plan, same result",
    "3. Proposals that never run",
    "4. Changing data needs confirmation",
    "5. A record that shows any change",
]

STATUS = {"confirmation-required": "confirmation required"}


def proposal_text(value) -> str:
    """A proposal as the planner receives it: JSON text, or the prose of a model that ignored the contract."""
    return value if isinstance(value, str) else json.dumps(value, separators=(",", ":"))


def short(value: str | None) -> str:
    return value[:12] + "…" if value else "(none)"


def status(value: str) -> str:
    return STATUS.get(value, value)


class PlannerLessons:
    """The five lessons on one agent session; writes each stage to log()."""

    def __init__(self, agent: GisAgent, lessons: dict, log: Callable[[str], None]) -> None:
        self.agent = agent
        self.lessons = lessons
        self.log = log
        self.runs: list[int] = []  # completed steps per executed workflow, for undo

    # -------------------------------------------------------------- lessons

    def basic(self) -> bool:
        lesson = self.lessons["basic"]
        self.heading(1, lesson["title"])
        self.reset()
        proposal = proposal_text(lesson["proposal"])
        self.stage_request(lesson["request"])
        self.stage_proposal("prepared, exactly as a model returns it", proposal)
        evaluation = self.stage_validation(proposal)
        run = self.execute(proposal)
        self.stage_execution(run)
        self.stage_provenance(run)
        return evaluation["status"] == "validated" and run["status"] == "executed"

    def determinism(self) -> bool:
        proposal = proposal_text(self.lessons["basic"]["proposal"])
        self.heading(2, "Same plan, same result")
        self.note("The plan from lesson 1 runs, is undone, and runs again on the same data.")
        self.reset()
        first = self.execute(proposal)
        first_record = self.agent.provenance()["records"][-1]
        self.line("④ First run", f"{status(first['status'])} · {first['completedSteps']} steps · record #{first_record['sequence']}")
        self.reset()
        second = self.execute(proposal)
        second_record = self.agent.provenance()["records"][-1]
        self.line("④ Second run", f"{status(second['status'])} · {second['completedSteps']} steps · record #{second_record['sequence']}")
        same_inputs = first_record["inputSha256"] == second_record["inputSha256"]
        same_steps = first_record.get("stepOutputs") == second_record.get("stepOutputs")
        same_output = bool(first_record["outputSha256"]) and first_record["outputSha256"] == second_record["outputSha256"]
        verdict = "✓ identical, step by step" if same_output and same_steps else "✗ different"
        self.line("⑤ Compare", f"input hashes {'identical' if same_inputs else 'DIFFERENT'} · output "
                  f"{short(first_record['outputSha256'])} = {short(second_record['outputSha256'])} {verdict}")
        for step in second_record.get("stepOutputs", []):
            self.detail(f"{step['stepId']:<14} {short(step['outputSha256'])}")
        self.note(f"Records #{first_record['sequence']} and #{second_record['sequence']} differ only in their execution id, "
                  "time and chain position; anyone can replay a record and compare the output hash.")
        return same_inputs and same_steps and same_output

    def rejected(self) -> bool:
        self.heading(3, "Proposals that never run")
        self.note("A careless or manipulated model can return anything. Each proposal below goes to the same planner; none reaches the map.")
        self.reset()
        before = len(self.agent.provenance()["records"])
        all_stopped = True
        for index, item in enumerate(self.lessons["rejected"], start=1):
            proposal = proposal_text(item["proposal"])
            self.log("")
            self.log(f"{index}. {item['title']}")
            self.stage_proposal("bad", proposal)
            evaluation = self.agent.evaluate(proposal)
            run = self.execute(proposal)
            stopped = run.get("completedSteps", 0) == 0 and run["status"] != "executed" and evaluation["status"] != "validated"
            all_stopped = all_stopped and stopped
            self.line("③ Validation", f"{status(evaluation['status'])} · {evaluation['code']} — {evaluation['message']}")
            self.line("④ Execution", "not started: nothing ran" if stopped else "✗ it ran")
            self.detail(item["why"])
        after = len(self.agent.provenance()["records"])
        self.line("⑤ Provenance", f"{before} records before, {after} after: refused proposals leave nothing to record")
        return all_stopped and before == after

    def confirmation(self) -> bool:
        lesson = self.lessons["confirm"]
        self.heading(4, lesson["title"])
        self.reset()
        proposal = proposal_text(lesson["proposal"])
        self.stage_request(lesson["request"])
        self.stage_proposal("prepared", proposal)
        evaluation = self.stage_validation(proposal)
        plan_id = evaluation["planId"]

        unconfirmed = self.execute(proposal)
        self.line("④ Run, not confirmed", f"{status(unconfirmed['status'])} · {unconfirmed.get('completedSteps', 0)} steps ran")

        changed = copy.deepcopy(lesson["proposal"])
        for step in changed["steps"]:
            if step["id"] == lesson["changedStep"]:
                step["parameters"]["values"] = lesson["changedValues"]
        changed_text = proposal_text(changed)
        changed_id = self.agent.evaluate(changed_text)["planId"]
        swapped = self.execute(changed_text, plan_id)
        self.line("④ Swapped plan", f"{lesson['changedTitle']}: plan {short(changed_id)} with the confirmation of {short(plan_id)} "
                  f"→ {status(swapped['status'])} · {swapped.get('completedSteps', 0)} steps ran")

        confirmed = self.execute(proposal, plan_id)
        self.line("④ Confirmed run", f"the user confirms plan {short(plan_id)}")
        self.stage_execution(confirmed)
        self.stage_provenance(confirmed)
        return (evaluation["status"] == "confirmation-required"
                and unconfirmed["status"] == "confirmation-required" and unconfirmed.get("completedSteps", 0) == 0
                and changed_id != plan_id
                and swapped["status"] == "confirmation-required" and swapped.get("completedSteps", 0) == 0
                and confirmed["status"] == "executed")

    def tamper(self) -> bool:
        self.heading(5, "A record that shows any change")
        if not self.agent.provenance()["records"]:
            self.note("No workflow has run yet; running lesson 1 first.")
            self.basic()
        exported = self.agent.provenance()
        records = exported["records"]
        self.line("⑤ Export", f"{len(records)} records, {len(json.dumps(exported))} bytes of JSON")
        for record in records:
            self.detail(f"#{record['sequence']} {record['executionId']:<12} {short(record['hash'])} ← {short(record['previousHash'])}")
        intact = self.agent.verify_provenance(exported)
        self.line("⑤ Verify", "✓ every record matches its hash and the chain" if intact["verified"] else f"✗ {intact['message']}")

        # Somebody edits one output hash in the saved file.
        edited = copy.deepcopy(exported)
        value = edited["records"][0]["outputSha256"]
        edited["records"][0]["outputSha256"] = value[:-1] + ("1" if value.endswith("0") else "0")
        broken = self.agent.verify_provenance(edited)
        detected = not broken["verified"] and broken["brokenAtSequence"] == 1
        self.line("⑤ Edited copy", "record #1 output hash changed in one character → "
                  + ("✗ record 1 no longer matches its hash: the change is detected" if detected else "not detected"))
        self.note("Each record's hash covers the normalized plan, the validation decision, the input and output hashes "
                  "and the previous record's hash.")
        return intact["verified"] and detected

    # -------------------------------------------------------------- your own request

    def evaluate_own(self, request: str, proposal: str) -> dict | None:
        """Stages 2–3 of a model's proposal; returns the evaluation when the plan may run."""
        self.stage_proposal("from the model", proposal)
        evaluation = self.stage_validation(proposal)
        if evaluation["status"] == "confirmation-required":
            self.note("The plan changes data. Clicking Confirm and run confirms this exact plan.")
        elif evaluation["status"] == "validated":
            self.note("Click Run to execute the plan.")
        else:
            return None
        return evaluation

    def run_own(self, proposal: str, evaluation: dict) -> None:
        confirmed = evaluation["planId"] if evaluation["needsConfirmation"] else None
        run = self.execute(proposal, confirmed)
        self.stage_execution(run)
        self.stage_provenance(run)

    def reset(self) -> None:
        while self.runs:
            self.agent.undo(self.runs.pop())

    # -------------------------------------------------------------- stages

    def execute(self, proposal: str, confirmed: str | None = None) -> dict:
        result = self.agent.run(proposal, confirmed)
        if result.get("completedSteps", 0) > 0:
            self.runs.append(result["completedSteps"])
        return result

    def heading(self, lesson: int, title: str) -> None:
        self.log("")
        self.log(f"━━ {'Lesson %d · ' % lesson if lesson else ''}{title}")

    def line(self, stage: str, text: str) -> None:
        self.log(f"{stage}  {text}")

    def detail(self, text: str) -> None:
        self.log(f"      {text}")

    def note(self, text: str) -> None:
        self.log(text)

    def stage_request(self, request: str) -> None:
        self.line("① Request", f"“{request}”")

    def stage_proposal(self, source: str, proposal: str) -> None:
        self.line("② Proposal", source)
        try:
            plan = json.loads(proposal)
        except ValueError:
            plan = None
        if not isinstance(plan, dict):
            self.detail(proposal[:160])
            return
        steps = plan.pop("steps", [])
        self.detail(json.dumps(plan, separators=(",", ":"))[:-1] + ',"steps":[')
        for step in steps:
            self.detail("  " + json.dumps(step, separators=(",", ":")))
        self.detail("]}")

    def stage_validation(self, proposal: str) -> dict:
        evaluation = self.agent.evaluate(proposal)
        self.line("③ Validation", f"{status(evaluation['status'])} · {evaluation['code']} — {evaluation['message']}")
        plan_id = evaluation.get("planId", "")
        for summary_line in evaluation.get("summary", "").splitlines():
            self.detail(summary_line.replace(plan_id, short(plan_id)) if plan_id else summary_line)
        return evaluation

    def stage_execution(self, run: dict) -> None:
        self.line("④ Execution", f"{status(run['status'])} · {run.get('completedSteps', 0)} steps · {run['message']}")
        for report_line in (run.get("report") or "").splitlines():
            self.detail(report_line)

    def stage_provenance(self, run: dict) -> None:
        records = self.agent.provenance()["records"]
        if not run.get("provenanceHash") or not records:
            self.line("⑤ Provenance", "nothing ran, nothing recorded")
            return
        record = records[-1]
        self.line("⑤ Provenance", f"record #{record['sequence']} · hash {short(record['hash'])} ← previous {short(record['previousHash'])}")
        self.detail(f"plan    {short(record['validationAudit'].get('planId'))}")
        for name, value in record["inputSha256"].items():
            self.detail(f"input   {name:<18} {short(value)}")
        self.detail(f"output  {short(record['outputSha256'])} ({len(record.get('stepOutputs', []))} step outputs)")


def llm_label() -> str | None:
    provider = os.environ.get("GEOKERNEL_LLM_PROVIDER", "").strip().lower()
    if not provider:
        return None
    model = os.environ.get("GEOKERNEL_LLM_MODEL", "").strip() or ("claude-opus-5-5" if provider == "anthropic" else "model not set")
    return f"Your requests: {provider} ({model})"


class ProposalSignals(QObject):
    finished = Signal(str, str, str)  # request, proposal, error


class AgentPlannerBasics(QMainWindow):
    def __init__(self, smoke: bool = False) -> None:
        super().__init__()
        self.smoke = smoke
        self.exit_code = 0
        self.lessons_data = json.loads((DATA_DIR / "planner-lessons.json").read_text(encoding="utf-8"))
        self.llm = llm_label()
        self.viewer = Viewer()
        self.viewer.set_tool(ViewerTool.PAN)
        self.viewer_widget = self.viewer.qt_widget()
        self.agent: GisAgent | None = None
        self.lessons: PlannerLessons | None = None
        self.pending: tuple[str, dict] | None = None
        self.busy = False
        self.initialized = False
        self.signals = ProposalSignals()
        self.signals.finished.connect(self.on_proposal)

        self.setWindowTitle(TITLE)
        self.setWindowIcon(application_icon())
        self.resize(1440, 900)
        self.create_ui()

    def create_ui(self) -> None:
        panel = QWidget(self)
        side = QVBoxLayout(panel)
        intro = QLabel("Each lesson sends a request through the planner's five stages: ① request → ② proposal → "
                       "③ validation → ④ execution → ⑤ provenance. A lesson starts from the original map; its result "
                       "stays on the map.", panel)
        intro.setWordWrap(True)
        side.addWidget(intro)
        self.lesson_buttons = []
        for index, title in enumerate(LESSONS):
            button = QPushButton(title, panel)
            button.setStyleSheet("text-align:left; padding:4px 8px")
            button.clicked.connect(lambda _=False, i=index: self.run_lesson(i))
            side.addWidget(button)
            self.lesson_buttons.append(button)
        side.addSpacing(6)
        side.addWidget(QLabel("Your own request:", panel))
        row = QHBoxLayout()
        self.request = QLineEdit(panel)
        if self.llm:
            self.request.setText("Show the parks with more than 50 trees in dark green")
        else:
            self.request.setPlaceholderText("Set GEOKERNEL_LLM_PROVIDER (anthropic, openai or ollama) to plan your own requests")
        self.plan_button = QPushButton("Plan", panel)
        self.plan_button.clicked.connect(self.plan_own)
        self.run_button = QPushButton("Run", panel)
        self.run_button.clicked.connect(self.run_own)
        row.addWidget(self.request, 1)
        row.addWidget(self.plan_button)
        row.addWidget(self.run_button)
        side.addLayout(row)
        self.log = QPlainTextEdit(panel)
        self.log.setReadOnly(True)
        self.log.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.log.setFont(QFont("Consolas", 9))
        side.addWidget(self.log, 1)
        bottom = QHBoxLayout()
        undo = QPushButton("Undo all", panel)
        undo.clicked.connect(self.undo_all)
        clear = QPushButton("Clear log", panel)
        clear.clicked.connect(self.log.clear)
        bottom.addWidget(undo)
        bottom.addWidget(clear)
        bottom.addStretch(1)
        side.addLayout(bottom)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.addWidget(self.viewer_widget)
        splitter.addWidget(panel)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([860, 580])
        self.setCentralWidget(splitter)
        self.statusBar().addPermanentWidget(QLabel(self.llm or "Lessons run offline; set GEOKERNEL_LLM_PROVIDER to plan your own requests", self))
        self.refresh()

    def write(self, text: str) -> None:
        self.log.appendPlainText(text)
        if self.smoke:
            print(text, flush=True)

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
            self.agent = GisAgent(self.viewer)
            self.lessons = PlannerLessons(self.agent, self.lessons_data, self.write)
        except Exception as error:
            QMessageBox.critical(self, TITLE, f"The map could not be prepared:\n{error}")
        self.refresh()
        if self.smoke:
            QTimer.singleShot(200, self.run_smoke)

    def refresh(self) -> None:
        ready = self.lessons is not None and not self.busy
        for button in self.lesson_buttons:
            button.setEnabled(ready)
        self.request.setEnabled(ready and bool(self.llm))
        self.plan_button.setEnabled(ready and bool(self.llm))
        self.run_button.setEnabled(ready and self.pending is not None)
        self.run_button.setText("Confirm and run" if self.pending and self.pending[1]["needsConfirmation"] else "Run")

    def lesson_functions(self) -> list[Callable[[], bool]]:
        assert self.lessons is not None
        return [self.lessons.basic, self.lessons.determinism, self.lessons.rejected, self.lessons.confirmation, self.lessons.tamper]

    def run_lesson(self, index: int) -> bool:
        if self.lessons is None or self.busy:
            return False
        self.pending = None
        ok = self.lesson_functions()[index]()
        self.viewer.refresh_layers()
        self.statusBar().showMessage(f"Lesson {index + 1} {'done' if ok else 'did not behave as described'}", 8000)
        self.refresh()
        return ok

    def run_smoke(self) -> None:
        results = [self.run_lesson(i) for i in range(len(LESSONS))]
        for index, ok in enumerate(results, start=1):
            print(f"smoke | lesson {index}: {'ok' if ok else 'FAILED'}", flush=True)
        self.exit_code = 0 if all(results) else 2
        # Closing the window releases the agent before the viewer (closeEvent).
        QTimer.singleShot(500, self.close)

    def plan_own(self) -> None:
        request = self.request.text().strip()
        if not request or self.lessons is None or self.busy:
            return
        self.pending = None
        self.lessons.heading(0, "Your request")
        self.lessons.reset()
        self.lessons.stage_request(request)
        grounding = self.agent.grounding() + "\n" + self.lessons_data["groundingNotes"]
        self.busy = True
        self.statusBar().showMessage("Asking the model for a plan…")
        self.refresh()

        def work() -> None:
            try:
                self.signals.finished.emit(request, propose(request, grounding, viewer=self.viewer), "")
            except Exception as error:  # GisAgentError, configuration errors
                self.signals.finished.emit(request, "", str(error))

        threading.Thread(target=work, daemon=True).start()

    def on_proposal(self, request: str, proposal: str, error: str) -> None:
        self.busy = False
        self.statusBar().clearMessage()
        if error:
            self.lessons.line("② Proposal", f"the model returned no plan: {error}")
        else:
            evaluation = self.lessons.evaluate_own(request, proposal)
            if evaluation is not None:
                self.pending = (proposal, evaluation)
        self.refresh()

    def run_own(self) -> None:
        if self.pending is None or self.lessons is None:
            return
        proposal, evaluation = self.pending
        self.pending = None
        self.lessons.run_own(proposal, evaluation)
        self.viewer.refresh_layers()
        self.refresh()

    def undo_all(self) -> None:
        if self.lessons is not None:
            self.lessons.reset()
            self.viewer.refresh_layers()
            self.statusBar().showMessage("Every lesson result was undone", 5000)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self.initialize_viewer)

    def closeEvent(self, event) -> None:
        if self.agent is not None:
            self.agent.close()
            self.agent = None
        try:
            self.viewer.close()
        except Exception:
            pass
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    if GisAgent is None:
        QMessageBox.critical(None, TITLE, "This geokernel package has no agent API. AgentPlannerBasics needs a "
                             "geokernel release newer than 1.5.40.")
        return 1
    window = AgentPlannerBasics(smoke="--smoke" in sys.argv[1:])
    window.show()
    code = app.exec()
    return window.exit_code or code


if __name__ == "__main__":
    sys.exit(main())
