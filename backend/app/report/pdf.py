"""PDF export of a report (RPT-04, PLT-04). Drafts carry a 'DRAFT, AI generated' watermark on every page."""
import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from xml.sax.saxutils import escape

from .compose import clock


def render(header: dict, sections: list[dict], status: str, approval: str | None) -> bytes:
    buf = io.BytesIO()
    approved = status in ("approved", "superseded")

    def decorate(canvas, doc):
        canvas.saveState()
        if not approved:
            canvas.setFont("Helvetica-Bold", 54)
            canvas.setFillColor(colors.Color(0.85, 0.2, 0.15, alpha=0.12))
            canvas.translate(A4[0] / 2, A4[1] / 2)
            canvas.rotate(40)
            canvas.drawCentredString(0, 0, "DRAFT, AI generated")
            canvas.restoreState()
            canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.grey)
        canvas.drawString(18 * mm, 10 * mm, "Healthcare Intelligence Network MVP. Synthetic data only.")
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    ss = getSampleStyleSheet()
    h1, h2, body = ss["Title"], ss["Heading3"], ss["BodyText"]
    small = ParagraphStyle("small", parent=body, fontSize=8, textColor=colors.grey)
    state = ParagraphStyle("state", parent=body, textColor=colors.HexColor("#20622a" if approved else "#9b1c13"), fontName="Helvetica-Bold")
    story = [Paragraph("Interaction report", h1),
             Paragraph(escape(approval if approved and approval else "DRAFT, AI generated. Not approved: do not rely on this as a clinical record."), state),
             Spacer(1, 4 * mm)]
    rows = [[Paragraph(f"<b>{escape(k)}</b>", body), Paragraph(escape(str(v)), body)] for k, v in header.items()]
    t = Table(rows, colWidths=[45 * mm, 125 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.lightgrey)]))
    story += [t, Spacer(1, 4 * mm)]
    for sec in sections:
        story.append(Paragraph(escape(sec["title"]), h2))
        if not sec["bullets"]:
            story.append(Paragraph(escape(sec.get("none") or "None stated"), body))
            continue
        items = []
        for b in sec["bullets"]:
            refs = ", ".join(clock(s["start"]) for s in b["sources"])
            items.append(ListItem(Paragraph(f"{escape(b['text'])} <font size=8 color='grey'>[{refs}]</font>", body), leftIndent=10))
        story.append(ListFlowable(items, bulletType="bullet", start="•"))
    story += [Spacer(1, 6 * mm), Paragraph("Times in brackets are where each statement was said in the recording.", small)]
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=18 * mm,
                      title="Interaction report").build(story, onFirstPage=decorate, onLaterPages=decorate)
    return buf.getvalue()
