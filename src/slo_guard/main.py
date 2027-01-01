import json
from pathlib import Path
from slo_guard.flow import SloGuardFlow

ROOT = Path(__file__).resolve().parents[2]
SAMPLE_PATH = ROOT / "data" / "sample_ch1_grade11_cs.txt"
OUT_PATH = ROOT / "last_run_output.json"


def kickoff() -> None:
    chapter_text = SAMPLE_PATH.read_text(encoding="utf-8").strip()
    if not chapter_text:
        raise RuntimeError(f"Sample file is empty: {SAMPLE_PATH}")

    flow = SloGuardFlow()
    flow.kickoff(
        inputs={
            "chapter_text": chapter_text,
            "mcq_count": 5,
            "short_count": 3,
            "long_count": 1,
        }
    )

    result = {
        "final_status": flow.state.final_status,
        "retry_count": flow.state.retry_count,
        "slo_map": flow.state.slo_map.model_dump() if flow.state.slo_map else None,
        "assessment_pack": (
            flow.state.assessment_pack.model_dump() if flow.state.assessment_pack else None
        ),
        "audit_report": (
            flow.state.audit_report.model_dump() if flow.state.audit_report else None
        ),
    }
    OUT_PATH.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Status: {flow.state.final_status} | Retries: {flow.state.retry_count}")
    print(f"Saved output to {OUT_PATH}")


if __name__ == "__main__":
    kickoff()