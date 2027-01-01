from typing import List, Literal, Optional
from pydantic import BaseModel, Field


class SLOItem(BaseModel):
    slo_code: str = Field(..., description="Unique code such as CS11-SLO01")
    statement: str = Field(..., description="Actionable, testable learning outcome from chapter")
    bloom_level: Literal["Remember", "Understand", "Apply", "Analyze"]
    key_concepts: List[str]


class SLOMapOutput(BaseModel):
    chapter_title: str
    grade: str = "Grade 11 Computer Science"
    slos: List[SLOItem] = Field(..., min_length=3, max_length=10)


class MCQItem(BaseModel):
    id: int
    slo_code: str
    bloom_level: Literal["Remember", "Understand", "Apply", "Analyze"]
    question_en: str
    options: List[str] = Field(..., min_length=4, max_length=4)
    correct_option_index: int = Field(..., ge=0, le=3)
    explanation_en: str = Field(..., description="Why correct option is right and distractors fail")
    remedial_hint_ur: str = Field(..., description="Concise Urdu hint in Nastaliq script for weak students")


class SubjectiveQuestion(BaseModel):
    id: int
    slo_code: str
    question_type: Literal["Short", "Long"]
    marks: int
    question_en: str
    marking_scheme: List[str] = Field(..., description="Step-by-step mark distribution")
    model_answer: str


class AssessmentPack(BaseModel):
    chapter_title: str
    total_marks: int
    mcqs: List[MCQItem]
    subjective_questions: List[SubjectiveQuestion]
    remedial_summary_ur: str = Field(..., description="1-paragraph Urdu revision summary for struggling learners")


class ItemFlag(BaseModel):
    item_type: Literal["MCQ", "Subjective"]
    item_id: int
    severity: Literal["CRITICAL", "WARNING"]
    issue: str
    suggested_fix: str


class AuditReport(BaseModel):
    passed: bool
    slo_coverage_pct: float = Field(..., ge=0.0, le=100.0)
    accuracy_score: float = Field(..., ge=0.0, le=10.0)
    flags: List[ItemFlag] = Field(default_factory=list)
    teacher_signoff_notes: str


class SloGuardState(BaseModel):
    chapter_text: str = ""
    mcq_count: int = 5
    short_count: int = 3
    long_count: int = 1
    retry_count: int = 0
    slo_map: Optional[SLOMapOutput] = None
    assessment_pack: Optional[AssessmentPack] = None
    audit_report: Optional[AuditReport] = None
    final_status: str = "INIT"