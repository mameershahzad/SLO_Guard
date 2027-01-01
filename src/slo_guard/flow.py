import os
from pathlib import Path
from typing import Any, Tuple
import yaml
from crewai import Agent, Crew, LLM, Process, Task
from crewai.flow.flow import Flow, listen, router, start
from dotenv import load_dotenv

from slo_guard.schemas import (
    AssessmentPack,
    AuditReport,
    SLOMapOutput,
    SloGuardState,
)

load_dotenv()

CONFIG_DIR = Path(__file__).resolve().parent / "config"


def _load_yaml(filename: str) -> dict:
    with open(CONFIG_DIR / filename, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def validate_assessment_guardrail(result: Any) -> Tuple[bool, Any]:
    """Deterministic Python guardrail before the Auditor agent runs."""
    pack = getattr(result, "pydantic", None)
    if pack is None:
        return (False, "Output failed Pydantic parsing for AssessmentPack.")
    for mcq in pack.mcqs:
        if len(set(mcq.options)) < 4:
            return (False, f"MCQ {mcq.id} has duplicate options; all 4 must be unique.")
    computed_marks = len(pack.mcqs) + sum(q.marks for q in pack.subjective_questions)
    if pack.total_marks != computed_marks:
        pack.total_marks = computed_marks
    return (True, result)


class SloGuardFlow(Flow[SloGuardState]):
    def _build_llms(self) -> tuple[LLM, LLM]:
        api_key = os.getenv("GEMINI_API_KEY")
        draft_model = os.getenv("MODEL", "gemini/gemini-3.5-flash-lite")
        audit_model = os.getenv("AUDITOR_MODEL", draft_model)
        draft_llm = LLM(model=draft_model, api_key=api_key, temperature=0.2)
        audit_llm = LLM(model=audit_model, api_key=api_key, temperature=0.1)
        return draft_llm, audit_llm

    @start()
    def ingest_chapter(self) -> None:
        cleaned = (self.state.chapter_text or "").strip()[:15000]
        if not cleaned:
            raise ValueError("chapter_text is empty. Provide chapter content before running.")
        self.state.chapter_text = cleaned
        self.state.final_status = "INGESTED"

    @listen(ingest_chapter)
    def generate_slos_and_paper(self) -> None:
        agents_cfg = _load_yaml("agents.yaml")
        tasks_cfg = _load_yaml("tasks.yaml")
        draft_llm, _ = self._build_llms()

        slo_mapper = Agent(
            config=agents_cfg["slo_mapper"],
            llm=draft_llm,
            allow_delegation=False,
            verbose=False,
        )
        paper_architect = Agent(
            config=agents_cfg["paper_architect"],
            llm=draft_llm,
            allow_delegation=False,
            verbose=False,
        )

        map_task = Task(
            config=tasks_cfg["map_slos_task"],
            agent=slo_mapper,
            output_pydantic=SLOMapOutput,
        )
        draft_task = Task(
            config=tasks_cfg["draft_assessment_task"],
            agent=paper_architect,
            context=[map_task],
            output_pydantic=AssessmentPack,
            guardrail=validate_assessment_guardrail,
            guardrail_max_retries=2,
        )

        audit_feedback = (
            "None (Initial Draft)"
            if not self.state.audit_report
            else str([f.model_dump() for f in self.state.audit_report.flags])
        )

        crew = Crew(
            agents=[slo_mapper, paper_architect],
            tasks=[map_task, draft_task],
            process=Process.sequential,
            verbose=False,
        )
        crew.kickoff(
            inputs={
                "chapter_text": self.state.chapter_text,
                "mcq_count": self.state.mcq_count,
                "short_count": self.state.short_count,
                "long_count": self.state.long_count,
                "audit_feedback": audit_feedback,
            }
        )

        self.state.slo_map = map_task.output.pydantic
        self.state.assessment_pack = draft_task.output.pydantic
        self.state.final_status = "DRAFTED"

    @listen(generate_slos_and_paper)
    def audit_paper(self) -> None:
        agents_cfg = _load_yaml("agents.yaml")
        tasks_cfg = _load_yaml("tasks.yaml")
        _, audit_llm = self._build_llms()

        auditor = Agent(
            config=agents_cfg["pedagogue_auditor"],
            llm=audit_llm,
            allow_delegation=False,
            verbose=False,
        )
        audit_task = Task(
            config=tasks_cfg["audit_assessment_task"],
            agent=auditor,
            output_pydantic=AuditReport,
        )

        crew = Crew(
            agents=[auditor],
            tasks=[audit_task],
            process=Process.sequential,
            verbose=False,
        )
        payload = {
            "slo_map": self.state.slo_map.model_dump() if self.state.slo_map else {},
            "assessment_pack": (
                self.state.assessment_pack.model_dump() if self.state.assessment_pack else {}
            ),
            "chapter_text": self.state.chapter_text,
        }
        crew.kickoff(inputs={"chapter_text": str(payload)})
        self.state.audit_report = audit_task.output.pydantic
        self.state.final_status = "AUDITED"

    @router(audit_paper)
    def check_quality_gate(self) -> str:
        report = self.state.audit_report
        if report and not report.passed and self.state.retry_count < 1:
            self.state.retry_count += 1
            return "auto_revise"
        self.state.final_status = "READY_FOR_TEACHER"
        return "complete"

    @listen("auto_revise")
    def trigger_revision(self) -> None:
        self.generate_slos_and_paper()
        self.audit_paper()