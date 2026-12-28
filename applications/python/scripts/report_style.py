"""Standalone report layout. Both renderers receive sanitized text only."""

from io import BytesIO

from demo_evidence import source_label
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

CSS = """
*{box-sizing:border-box}body{margin:0;background:#edf3f5;color:#16324a;font:16px/1.5 system-ui,sans-serif}
article{max-width:850px;margin:24px auto;padding:5%;background:white;border-top:6px solid #08766c}
header,h2{font-size:13px;letter-spacing:.09em;text-transform:uppercase;font-weight:700;color:#08675f}
span{float:right}h1{margin:24px 0 6px;font-size:clamp(26px,5vw,38px);line-height:1.2}
strong{color:#08675f;font-size:21px}h2{margin:30px 0 8px}
table{width:100%;border-collapse:collapse;font-size:15px}
th,td{padding:9px;text-align:left;border-bottom:1px solid #dae6ec;overflow-wrap:anywhere}
tr:nth-child(odd){background:#f3f7f9}th{font-weight:600}
td:last-child{width:58%}p{font-size:14px;color:#405870;margin:10px 0}
table+p{margin-top:25px}
@media(max-width:540px){article{padding:16px;margin:10px auto}
th,td{padding:6px;font-size:13px}header{font-size:11px}td:last-child{width:47%}}
@media print{article{page-break-before:always;margin:0;padding:0}article:first-child{page-break-before:auto}
td,th{font-size:10pt;padding:5px}tr{break-inside:avoid}}
"""


def pdf_report(run, pages, notes):
    buffer = BytesIO()
    pdf = Canvas(buffer, pagesize=A4)
    source = source_label(run)
    pdf.setTitle(source + " claim walkthrough")
    pdf.setAuthor("Claims demo")
    width, height = A4
    navy, teal, muted = "#16324a", "#08675f", "#405870"

    def label(x, y, content, size=11, color=navy, bold=False):
        pdf.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        pdf.setFillColor(HexColor(color))
        pdf.drawString(x, height - y, content)

    for page, (title, subtitle, sections) in enumerate(pages, 1):
        pdf.setFillColor(HexColor(teal))
        pdf.rect(0, height - 7, width, 7, fill=1, stroke=0)
        label(42, 46, source + " CLAIMS    /    DEMO", 10, teal, True)
        label(width - 132, 46, "ENDING  " + run["suffix"], 10, teal, True)
        label(42, 95, title, 29, navy, True)
        label(42, 125, subtitle, 17, teal, True)
        y = 147
        for heading, rows in sections:
            y += 22
            label(42, y, heading.upper(), 10, teal, True)
            y += 12
            for i, row in enumerate(rows):
                timeline = len(row) == 3
                h = 26 if timeline else 32
                if i % 2 == 0:
                    pdf.setFillColor(HexColor("#eff5f7"))
                    pdf.rect(42, height - y - h, width - 84, h, fill=1, stroke=0)
                if timeline:
                    label(50, y + 17, row[0], 10, muted)
                    label(114, y + 17, row[1], 10, teal, True)
                    label(198, y + 17, row[2], 10)
                else:
                    label(52, y + 21, row[0], 11, muted)
                    label(242, y + 21, row[1], 11, navy, True)
                y += h
            y += 6
        for line in notes(run, page == 1):
            y += 20
            label(42, y, line, 10, muted)
        pdf.setStrokeColor(HexColor("#dae6ec"))
        pdf.line(42, 55, width - 42, 55)
        label(
            42, height - 34, "INSURANCE CLAIMS     /     " + source + " WALKTHROUGH", 9, muted, True
        )
        label(width - 84, height - 34, f"{page:02d}  /  {len(pages):02d}", 9, teal, True)
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()
