\# SLO-Guard — Multi-Agent Assessment, Audit \& Bilingual Remediation Studio



\*\*SLO-Guard\*\* is a human-in-the-loop multi-agent AI workflow built for Pakistani secondary and intermediate educators—starting with \*\*Grade 11 Computer Science\*\* (HSSC-I / board-aligned syllabi). It converts textbook chapters, PDFs, or photographed textbook pages into \*\*Student Learning Outcome (SLO)-mapped exam papers, marking rubrics, Urdu remedial hints, and audited answer keys\*\*, while keeping teachers in full editorial control before export.



\---



\## Problem Statement



Teachers across Pakistan's public, cantonment, and private school networks spend substantial time turning chapter content into balanced assessments, rubrics, and bilingual remediation sheets. Generic single-prompt AI wrappers often introduce:



\- Wrong MCQ answer keys or ambiguous distractors

\- Off-SLO or out-of-syllabus questions

\- Arithmetic mismatches in total marks

\- Uneditable exports with no audit trail or Urdu scaffolding for struggling learners



\*\*SLO-Guard\*\* separates \*\*extraction\*\*, \*\*drafting\*\*, \*\*verification\*\*, and \*\*teacher sign-off\*\* into typed stages.



\---



\## Architecture



SLO-Guard pairs a deterministic \*\*CrewAI Flow\*\* (`SloGuardFlow`) with specialized agents, \*\*Pydantic v2\*\* schemas (`src/slo\_guard/schemas.py`), and a \*\*Streamlit\*\* review studio (`app.py`).



```text

Textbook (.txt, .md, .pdf, .png/.jpg/.webp)

&#x20;       │

&#x20;       ▼

\[Ingestion \& OCR Layer] ── pypdf text pass ──► Gemini Vision OCR fallback (if scanned)

&#x20;       │

&#x20;       ▼

\[SloGuardFlow — @start ingest\_chapter]

&#x20;       │

&#x20;       ▼

\[Crew 1: Curriculum \& Assessment]

&#x20; ├── slo\_mapper       ──► SLOMapOutput (SLO codes, Bloom levels, concepts)

&#x20; └── paper\_architect  ──► AssessmentPack (MCQs, Short/Long Qs, Rubrics, Urdu hints)

&#x20;       │                    └─ Task Guardrail: validate\_assessment\_guardrail()

&#x20;       ▼

\[Crew 2: Verification Gate]

&#x20; └── pedagogue\_auditor ──► AuditReport (coverage %, accuracy score, CRITICAL/WARNING flags)

&#x20;       │

&#x20;       ▼

\[@router check\_quality\_gate]

&#x20; ├── CRITICAL flags \& retry\_count < 1 ──► auto\_revise (1 bounded loop with feedback)

&#x20; └── Passed or max retries reached     ──► READY\_FOR\_TEACHER

&#x20;       │

&#x20;       ▼

\[Streamlit Review Studio (app.py)]

&#x20; └── Edit MCQs, keys, rubrics \& Urdu summary ──► Export Markdown (.md) + last\_run\_output.json

