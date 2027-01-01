import io
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import streamlit as st
from docx import Document
from docx.shared import Pt
from dotenv import load_dotenv
from fpdf import FPDF
from google import genai
from google.genai import types
from pypdf import PdfReader

load_dotenv()

for _secret_key in ("GEMINI_API_KEY", "MODEL", "AUDITOR_MODEL"):
    if _secret_key in st.secrets and not os.getenv(_secret_key):
        os.environ[_secret_key] = str(st.secrets[_secret_key])

ROOT = Path(__file__).resolve().parent
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from slo_guard.flow import SloGuardFlow  # noqa: E402

SAMPLE_PATH = ROOT / "data" / "sample_ch1_grade11_cs.txt"
LAST_RUN_PATH = ROOT / "last_run_output.json"

OCR_PROMPT = (
    "Extract all Grade 11 Computer Science textbook text, headings, definitions, "
    "truth tables, and code snippets accurately. Preserve technical terms and "
    "do not summarize or invent missing content."
)

MIME_MAP = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


def _normalize_gemini_model(model_name: str) -> str:
    cleaned = (model_name or "gemini-3.8-flash").strip()
    return cleaned.removeprefix("gemini/")


def _load_last_run() -> Dict[str, Any] | None:
    if not LAST_RUN_PATH.exists():
        return None
    try:
        return json.loads(LAST_RUN_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def _ocr_image_bytes(image_bytes: bytes, mime_type: str, model_id: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise ValueError("GEMINI_API_KEY is missing in .env or Streamlit Secrets.")

    client = genai.Client(api_key=api_key)
    try:
        response = client.models.generate_content(
            model=_normalize_gemini_model(model_id),
            contents=[
                types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                OCR_PROMPT,
            ],
        )
        return (response.text or "").strip()
    finally:
        client.close()


def _extract_pdf_with_fallback(
    pdf_bytes: bytes,
    max_pages: int = 8,
    ocr_model: str = "gemini-3.8-flash",
) -> Tuple[str, List[str]]:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    notes: List[str] = []
    extracted_pages: List[str] = []

    pages_to_read = reader.pages[:max_pages]
    for idx, page in enumerate(pages_to_read, start=1):
        text = (page.extract_text() or "").strip()
        if len(text) >= 40:
            extracted_pages.append(f"--- Page {idx} ---\n{text}")
        else:
            notes.append(f"Page {idx} had little/no embedded text; skipped in text-only pass.")

    combined = "\n\n".join(extracted_pages).strip()
    if combined:
        notes.append(f"Extracted text from {len(extracted_pages)} PDF page(s) using pypdf.")
        return combined, notes

    notes.append("Scanned/image-only PDF detected — running Gemini Vision OCR fallback.")
    ocr_text = _ocr_image_bytes(
        image_bytes=pdf_bytes,
        mime_type="application/pdf",
        model_id=ocr_model,
    )
    return ocr_text, notes


def _build_markdown_export(bundle: Dict[str, Any], teacher_notes: str) -> str:
    pack = bundle.get("assessment_pack") or {}
    slo_map = bundle.get("slo_map") or {}
    audit = bundle.get("audit_report") or {}

    lines = [
        f"# SLO-Guard Assessment Pack: {pack.get('chapter_title', 'Grade 11 Computer Science')}",
        f"**Status:** {bundle.get('final_status', 'DRAFT')} | **Total Marks:** {pack.get('total_marks', 0)}",
        "",
        "## Mapped SLOs",
    ]
    for slo in slo_map.get("slos", []):
        lines.append(
            f"- **{slo.get('slo_code')}** ({slo.get('bloom_level')}): {slo.get('statement')}"
        )

    lines.extend(["", "## Multiple Choice Questions (MCQs)"])
    for mcq in pack.get("mcqs", []):
        options = mcq.get("options", [])
        correct_idx = int(mcq.get("correct_option_index", 0) or 0)
        correct_label = options[correct_idx] if 0 <= correct_idx < len(options) else "N/A"
        lines.append(
            f"{mcq.get('id')}. [{mcq.get('slo_code')} | {mcq.get('bloom_level')}] {mcq.get('question_en')}"
        )
        for i, opt in enumerate(options):
            marker = " (Correct)" if i == correct_idx else ""
            lines.append(f"   - {chr(65 + i)}. {opt}{marker}")
        lines.append(f"   - *Answer Key:* {chr(65 + correct_idx)}. {correct_label}")
        lines.append(f"   - *Rationale:* {mcq.get('explanation_en', '')}")
        lines.append(f"   - *Urdu Remedial Hint:* {mcq.get('remedial_hint_ur', '')}")

    lines.extend(["", "## Subjective Questions & Marking Rubrics"])
    for q in pack.get("subjective_questions", []):
        lines.append(
            f"### Q{q.get('id')} ({q.get('question_type')} — {q.get('marks')} Marks | {q.get('slo_code')})"
        )
        lines.append(q.get("question_en", ""))
        lines.append("**Marking Scheme:**")
        for step in q.get("marking_scheme", []):
            lines.append(f"- {step}")
        lines.append(f"**Model Answer:** {q.get('model_answer', '')}")

    lines.extend(
        [
            "",
            "## Bilingual Remedial Summary (Urdu)",
            pack.get("remedial_summary_ur", ""),
            "",
            "## Audit & Teacher Sign-Off",
            f"- **Audit Passed:** {audit.get('passed')}",
            f"- **SLO Coverage:** {audit.get('slo_coverage_pct', 0)}%",
            f"- **Accuracy Score:** {audit.get('accuracy_score', 0)} / 10",
            f"- **Teacher Sign-Off Notes:** {teacher_notes or audit.get('teacher_signoff_notes', '')}",
        ]
    )
    return "\n".join(lines)


def _build_docx_export(bundle: Dict[str, Any], teacher_notes: str) -> bytes:
    pack = bundle.get("assessment_pack") or {}
    slo_map = bundle.get("slo_map") or {}
    audit = bundle.get("audit_report") or {}

    doc = Document()
    normal_style = doc.styles["Normal"]
    normal_style.font.name = "Calibri"
    normal_style.font.size = Pt(11)

    doc.add_heading(
        f"SLO-Guard Assessment Pack: {pack.get('chapter_title', 'Grade 11 Computer Science')}",
        level=0,
    )
    meta = doc.add_paragraph()
    meta.add_run("Status: ").bold = True
    meta.add_run(f"{bundle.get('final_status', 'DRAFT')}   |   ")
    meta.add_run("Total Marks: ").bold = True
    meta.add_run(str(pack.get("total_marks", 0)))

    doc.add_heading("1. Mapped Student Learning Outcomes (SLOs)", level=1)
    slos = slo_map.get("slos", [])
    if slos:
        table = doc.add_table(rows=1, cols=3)
        table.style = "Table Grid"
        hdr = table.rows[0].cells
        hdr[0].text = "SLO Code"
        hdr[1].text = "Bloom Level"
        hdr[2].text = "Statement"
        for slo in slos:
            row = table.add_row().cells
            row[0].text = str(slo.get("slo_code", ""))
            row[1].text = str(slo.get("bloom_level", ""))
            row[2].text = str(slo.get("statement", ""))

    doc.add_heading("2. Multiple Choice Questions (MCQs)", level=1)
    for mcq in pack.get("mcqs", []):
        options = mcq.get("options", [])
        correct_idx = int(mcq.get("correct_option_index", 0) or 0)
        correct_label = options[correct_idx] if 0 <= correct_idx < len(options) else "N/A"

        q_para = doc.add_paragraph()
        q_para.add_run(
            f"Q{mcq.get('id')}. [{mcq.get('slo_code')} | {mcq.get('bloom_level')}] "
        ).bold = True
        q_para.add_run(str(mcq.get("question_en", "")))

        for i, opt in enumerate(options):
            doc.add_paragraph(f"{chr(65 + i)}. {opt}", style="List Bullet")

        ans_para = doc.add_paragraph()
        ans_para.add_run("Answer Key: ").bold = True
        ans_para.add_run(f"{chr(65 + correct_idx)}. {correct_label}\n")
        ans_para.add_run("Rationale: ").bold = True
        ans_para.add_run(f"{mcq.get('explanation_en', '')}\n")
        ans_para.add_run("Urdu Remedial Hint: ").bold = True
        ans_para.add_run(str(mcq.get("remedial_hint_ur", "")))

    doc.add_heading("3. Subjective Questions & Marking Rubrics", level=1)
    for q in pack.get("subjective_questions", []):
        doc.add_heading(
            f"Q{q.get('id')} ({q.get('question_type')} — {q.get('marks')} Marks | {q.get('slo_code')})",
            level=2,
        )
        doc.add_paragraph(str(q.get("question_en", "")))

        ms_hdr = doc.add_paragraph()
        ms_hdr.add_run("Marking Scheme:").bold = True
        for step in q.get("marking_scheme", []):
            doc.add_paragraph(str(step), style="List Bullet")

        ma_para = doc.add_paragraph()
        ma_para.add_run("Model Answer: ").bold = True
        ma_para.add_run(str(q.get("model_answer", "")))

    doc.add_heading("4. Bilingual Remedial Summary (Urdu)", level=1)
    doc.add_paragraph(str(pack.get("remedial_summary_ur", "")))

    doc.add_heading("5. Audit & Teacher Sign-Off", level=1)
    sign_para = doc.add_paragraph()
    sign_para.add_run("Audit Passed: ").bold = True
    sign_para.add_run(f"{audit.get('passed')}\n")
    sign_para.add_run("SLO Coverage: ").bold = True
    sign_para.add_run(f"{audit.get('slo_coverage_pct', 0)}%\n")
    sign_para.add_run("Accuracy Score: ").bold = True
    sign_para.add_run(f"{audit.get('accuracy_score', 0)} / 10\n")
    sign_para.add_run("Teacher Sign-Off Notes: ").bold = True
    sign_para.add_run(str(teacher_notes or audit.get("teacher_signoff_notes", "")))

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _pdf_safe_text(text: Any) -> str:
    raw = str(text or "").replace("—", "-").replace("–", "-").replace("•", "*")
    ascii_safe = raw.encode("latin-1", errors="replace").decode("latin-1")
    return re.sub(r"(\S{45})", r"\1 ", ascii_safe)


def _pdf_write_block(pdf: FPDF, text: str, h: float = 5.5, gap: float = 1.5) -> None:
    pdf.set_x(pdf.l_margin)
    pdf.multi_cell(w=pdf.epw, h=h, text=_pdf_safe_text(text))
    if gap:
        pdf.ln(gap)


def _build_pdf_export(bundle: Dict[str, Any], teacher_notes: str) -> bytes:
    pack = bundle.get("assessment_pack") or {}
    slo_map = bundle.get("slo_map") or {}
    audit = bundle.get("audit_report") or {}

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 15)
    _pdf_write_block(
        pdf,
        f"SLO-Guard Assessment Pack: {pack.get('chapter_title', 'Grade 11 Computer Science')}",
        h=8,
        gap=1,
    )
    pdf.set_font("Helvetica", "", 10)
    _pdf_write_block(
        pdf,
        f"Status: {bundle.get('final_status', 'DRAFT')}  |  Total Marks: {pack.get('total_marks', 0)}",
        h=6,
        gap=4,
    )

    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(
        w=pdf.epw,
        h=7,
        text="1. Mapped Student Learning Outcomes (SLOs)",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.set_font("Helvetica", "", 10)
    for slo in slo_map.get("slos", []):
        _pdf_write_block(
            pdf,
            f"- {slo.get('slo_code')} ({slo.get('bloom_level')}): {slo.get('statement')}",
            h=5.5,
            gap=1,
        )
    pdf.ln(2)

    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(
        w=pdf.epw,
        h=7,
        text="2. Multiple Choice Questions (MCQs)",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    for mcq in pack.get("mcqs", []):
        options = mcq.get("options", [])
        correct_idx = int(mcq.get("correct_option_index", 0) or 0)
        correct_label = options[correct_idx] if 0 <= correct_idx < len(options) else "N/A"

        pdf.set_font("Helvetica", "B", 10)
        _pdf_write_block(
            pdf,
            f"Q{mcq.get('id')}. [{mcq.get('slo_code')} | {mcq.get('bloom_level')}] {mcq.get('question_en')}",
            h=5.5,
            gap=0.5,
        )
        pdf.set_font("Helvetica", "", 10)
        for i, opt in enumerate(options):
            _pdf_write_block(pdf, f"    {chr(65 + i)}. {opt}", h=5, gap=0.5)
        pdf.set_font("Helvetica", "I", 9.5)
        _pdf_write_block(
            pdf,
            f"    Answer: {chr(65 + correct_idx)}. {correct_label} | Rationale: {mcq.get('explanation_en', '')}",
            h=5,
            gap=2,
        )

    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(
        w=pdf.epw,
        h=7,
        text="3. Subjective Questions & Marking Rubrics",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    for q in pack.get("subjective_questions", []):
        pdf.set_font("Helvetica", "B", 10)
        _pdf_write_block(
            pdf,
            f"Q{q.get('id')} ({q.get('question_type')} - {q.get('marks')} Marks | {q.get('slo_code')}): {q.get('question_en', '')}",
            h=5.5,
            gap=0.5,
        )
        pdf.set_font("Helvetica", "", 10)
        for step in q.get("marking_scheme", []):
            _pdf_write_block(pdf, f"  - {step}", h=5, gap=0.5)
        pdf.set_font("Helvetica", "I", 9.5)
        _pdf_write_block(pdf, f"  Model Answer: {q.get('model_answer', '')}", h=5, gap=2)

    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(
        w=pdf.epw,
        h=7,
        text="4. Audit & Teacher Sign-Off",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.set_font("Helvetica", "", 10)
    _pdf_write_block(
        pdf,
        f"Audit Passed: {audit.get('passed')} | SLO Coverage: {audit.get('slo_coverage_pct', 0)}% | "
        f"Accuracy Score: {audit.get('accuracy_score', 0)} / 10\n"
        f"Teacher Sign-Off Notes: {teacher_notes or audit.get('teacher_signoff_notes', '')}",
        h=5.5,
        gap=0,
    )

    return bytes(pdf.output())


def main() -> None:
    st.set_page_config(
        page_title="SLO-Guard | AI Assessment & Remediation Studio",
        layout="wide",
    )
    st.title("SLO-Guard — Multi-Agent Assessment & Audit Studio")
    st.caption("Grade 11 Computer Science • Human-in-the-Loop CrewAI Flow")

    if "run_bundle" not in st.session_state:
        st.session_state["run_bundle"] = _load_last_run()

    if "chapter_draft" not in st.session_state:
        st.session_state["chapter_draft"] = (
            SAMPLE_PATH.read_text(encoding="utf-8") if SAMPLE_PATH.exists() else ""
        )

    if "ingest_notes" not in st.session_state:
        st.session_state["ingest_notes"] = []

    with st.sidebar:
        st.header("1. Chapter & Exam Specs")
        default_ocr_model = _normalize_gemini_model(
            os.getenv("AUDITOR_MODEL", "gemini/gemini-3.8-flash")
        )
        ocr_model = st.text_input("Vision OCR Model", value=default_ocr_model)
        max_pdf_pages = st.slider("Max PDF Pages", min_value=1, max_value=20, value=8)

        uploaded = st.file_uploader(
            "Upload Chapter (.txt, .md, .pdf, .png, .jpg, .webp)",
            type=["txt", "md", "pdf", "png", "jpg", "jpeg", "webp"],
        )

        if uploaded is not None:
            file_key = f"{uploaded.name}:{uploaded.size}"
            if st.session_state.get("last_uploaded_key") != file_key:
                raw_bytes = uploaded.getvalue()
                ext = Path(uploaded.name).suffix.lower()

                try:
                    with st.spinner("Extracting chapter content..."):
                        if ext in {".txt", ".md"}:
                            extracted_text = raw_bytes.decode("utf-8", errors="replace")
                            notes = [f"Loaded text from {uploaded.name}."]
                        elif ext == ".pdf":
                            extracted_text, notes = _extract_pdf_with_fallback(
                                pdf_bytes=raw_bytes,
                                max_pages=max_pdf_pages,
                                ocr_model=ocr_model,
                            )
                        else:
                            extracted_text = _ocr_image_bytes(
                                image_bytes=raw_bytes,
                                mime_type=MIME_MAP.get(ext, "image/jpeg"),
                                model_id=ocr_model,
                            )
                            notes = [f"Ran Gemini Vision OCR on {uploaded.name}."]

                    st.session_state["chapter_draft"] = extracted_text
                    st.session_state["chapter_text_editor"] = extracted_text
                    st.session_state["ingest_notes"] = notes
                    st.session_state["last_uploaded_key"] = file_key
                except Exception as exc:
                    st.error(f"Ingestion failed: {exc}")

        for note in st.session_state.get("ingest_notes", []):
            st.caption(note)

        if "chapter_text_editor" not in st.session_state:
            st.session_state["chapter_text_editor"] = st.session_state["chapter_draft"]

        chapter_text = st.text_area(
            "Extracted Chapter Content (editable before Flow)",
            height=220,
            key="chapter_text_editor",
        )
        st.session_state["chapter_draft"] = chapter_text

        mcq_count = st.number_input("MCQs", min_value=1, max_value=15, value=5)
        short_count = st.number_input("Short Questions (3m)", min_value=1, max_value=10, value=3)
        long_count = st.number_input("Long Questions (8m)", min_value=0, max_value=5, value=1)

        run_clicked = st.button("Run SloGuardFlow", type="primary", use_container_width=True)

    if run_clicked:
        if not chapter_text.strip():
            st.error("Please provide or extract chapter text before running.")
        else:
            try:
                with st.status("Executing SLO-Guard multi-agent flow...", expanded=True) as status:
                    st.write("Mapping SLOs, drafting bilingual paper, and auditing...")
                    flow = SloGuardFlow()
                    flow.kickoff(
                        inputs={
                            "chapter_text": chapter_text,
                            "mcq_count": int(mcq_count),
                            "short_count": int(short_count),
                            "long_count": int(long_count),
                        }
                    )
                    bundle = {
                        "final_status": flow.state.final_status,
                        "retry_count": flow.state.retry_count,
                        "slo_map": flow.state.slo_map.model_dump() if flow.state.slo_map else None,
                        "assessment_pack": (
                            flow.state.assessment_pack.model_dump()
                            if flow.state.assessment_pack
                            else None
                        ),
                        "audit_report": (
                            flow.state.audit_report.model_dump()
                            if flow.state.audit_report
                            else None
                        ),
                    }
                    LAST_RUN_PATH.write_text(
                        json.dumps(bundle, indent=2, ensure_ascii=False), encoding="utf-8"
                    )
                    st.session_state["run_bundle"] = bundle
                    status.update(label="Flow complete!", state="complete")
            except Exception as exc:
                st.error(f"Flow execution failed: {exc}")

    bundle = st.session_state.get("run_bundle")
    if not bundle:
        st.info("Upload a chapter or load `last_run_output.json` to start reviewing.")
        return

    audit = bundle.get("audit_report") or {}
    pack = bundle.get("assessment_pack") or {}
    slo_map = bundle.get("slo_map") or {}

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Flow Status", bundle.get("final_status", "N/A"))
    c2.metric("Retries", bundle.get("retry_count", 0))
    c3.metric("SLO Coverage", f"{float(audit.get('slo_coverage_pct', 0) or 0):.1f}%")
    c4.metric("Accuracy Score", f"{float(audit.get('accuracy_score', 0) or 0):.1f} / 10")

    tab_audit, tab_mcq, tab_rubric, tab_export = st.tabs(
        ["Audit Flags & SLOs", "Edit MCQs", "Edit Rubrics & Urdu", "Export Pack (DOCX / PDF / MD)"]
    )

    with tab_audit:
        if audit.get("passed", False):
            st.success("Auditor Gate: PASSED (no critical defects detected).")
        else:
            st.warning("Auditor Gate: FLAGGED — review critical/warning items below.")

        flags = audit.get("flags", [])
        if flags:
            st.dataframe(flags, use_container_width=True)
        else:
            st.write("No item flags reported.")

        st.subheader("Mapped Student Learning Outcomes")
        st.dataframe(slo_map.get("slos", []), use_container_width=True)

    with tab_mcq:
        mcqs = pack.get("mcqs", [])
        for idx, mcq in enumerate(mcqs):
            with st.expander(
                f"MCQ {mcq.get('id', idx + 1)} — {mcq.get('slo_code', '')}",
                expanded=(idx == 0),
            ):
                mcq["question_en"] = st.text_area(
                    "Question", value=mcq.get("question_en", ""), key=f"mcq_q_{idx}"
                )
                opts = list(mcq.get("options", ["", "", "", ""]))
                while len(opts) < 4:
                    opts.append("")
                for o_i in range(4):
                    opts[o_i] = st.text_input(
                        f"Option {chr(65 + o_i)}",
                        value=opts[o_i],
                        key=f"mcq_opt_{idx}_{o_i}",
                    )
                mcq["options"] = opts[:4]
                mcq["correct_option_index"] = st.selectbox(
                    "Correct Option",
                    options=[0, 1, 2, 3],
                    format_func=lambda i, current_opts=opts: f"{chr(65 + i)} ({current_opts[i]})",
                    index=min(max(int(mcq.get("correct_option_index", 0) or 0), 0), 3),
                    key=f"mcq_ans_{idx}",
                )
                mcq["explanation_en"] = st.text_input(
                    "Rationale (EN)", value=mcq.get("explanation_en", ""), key=f"mcq_exp_{idx}"
                )
                mcq["remedial_hint_ur"] = st.text_input(
                    "Remedial Hint (UR)",
                    value=mcq.get("remedial_hint_ur", ""),
                    key=f"mcq_ur_{idx}",
                )

    with tab_rubric:
        subj = pack.get("subjective_questions", [])
        for idx, q in enumerate(subj):
            with st.expander(
                f"Q{q.get('id', idx + 1)} ({q.get('question_type')} — {q.get('marks')}m)",
                expanded=(idx == 0),
            ):
                q["question_en"] = st.text_area(
                    "Question", value=q.get("question_en", ""), key=f"sub_q_{idx}"
                )
                scheme_text = "\n".join(q.get("marking_scheme", []))
                updated_scheme = st.text_area(
                    "Marking Scheme (one bullet per line)",
                    value=scheme_text,
                    key=f"sub_ms_{idx}",
                )
                q["marking_scheme"] = [
                    line.strip() for line in updated_scheme.splitlines() if line.strip()
                ]
                q["model_answer"] = st.text_area(
                    "Model Answer", value=q.get("model_answer", ""), key=f"sub_ans_{idx}"
                )

        pack["remedial_summary_ur"] = st.text_area(
            "Urdu Remedial Summary",
            value=pack.get("remedial_summary_ur", ""),
            height=120,
            key="ur_summary",
        )

    with tab_export:
        teacher_notes = st.text_area(
            "Teacher Sign-Off Notes",
            value=audit.get("teacher_signoff_notes", ""),
            key="teacher_notes",
        )
        markdown_doc = _build_markdown_export(bundle, teacher_notes)
        docx_bytes = _build_docx_export(bundle, teacher_notes)

        pdf_bytes: bytes | None = None
        pdf_error: str | None = None
        try:
            pdf_bytes = _build_pdf_export(bundle, teacher_notes)
        except Exception as exc:
            pdf_error = str(exc)

        col_docx, col_pdf, col_md = st.columns(3)
        with col_docx:
            st.download_button(
                label="Download Word (.docx)",
                data=docx_bytes,
                file_name="slo_guard_assessment_pack.docx",
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                type="primary",
                use_container_width=True,
            )
        with col_pdf:
            if pdf_bytes is not None:
                st.download_button(
                    label="Download PDF (.pdf)",
                    data=pdf_bytes,
                    file_name="slo_guard_assessment_pack.pdf",
                    mime="application/pdf",
                    use_container_width=True,
                )
            else:
                st.button(
                    "PDF Export Unavailable",
                    disabled=True,
                    use_container_width=True,
                    help=pdf_error or "PDF generation failed",
                )
        with col_md:
            st.download_button(
                label="Download Markdown (.md)",
                data=markdown_doc.encode("utf-8"),
                file_name="slo_guard_assessment_pack.md",
                mime="text/markdown",
                use_container_width=True,
            )

        if pdf_error:
            st.caption(f"PDF fallback note: {pdf_error}")

        st.code(markdown_doc, language="markdown")


if __name__ == "__main__":
    main()