from __future__ import annotations

import csv
import json
from html import escape
from pathlib import Path
from typing import Any

from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.graphics.shapes import Circle, Drawing, Line, Rect, String
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

if __package__ in (None, ""):
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.build_models import PROJECT_ROOT


OUTPUT = PROJECT_ROOT / "outputs" / "executive_readout.pdf"
GREEN = colors.HexColor("#173b32")
TOMATO = colors.HexColor("#c64232")
MUTED = colors.HexColor("#586773")
PALE = colors.HexColor("#eef3f1")


def _money(value: float, decimals: int = 0) -> str:
    return f"INR {value:,.{decimals}f}"


def _paragraph(text: str, style: ParagraphStyle) -> Paragraph:
    return Paragraph(escape(text), style)


def _bullet(text: str, style: ParagraphStyle) -> Paragraph:
    return Paragraph(f"<bullet>&bull;</bullet> {escape(text)}", style)


def _metric_table(rows: list[list[Any]], widths: list[float]) -> Table:
    table = Table(rows, colWidths=widths, repeatRows=1, hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), GREEN),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("BACKGROUND", (0, 1), (-1, -1), PALE),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d8e0dc")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    return table


def _roas_chart(attributed_roas: float, incremental_roas: dict[str, float]) -> Drawing:
    drawing = Drawing(480, 96)
    minimum, maximum = -0.5, 4.0
    left, right = 148, 465
    zero = left + (0 - minimum) * (right - left) / (maximum - minimum)
    scale = (right - left) / (maximum - minimum)
    drawing.add(
        String(
            0,
            83,
            "Treatment-period ROAS: attributed vs incremental (95% CI)",
            fontName="Helvetica-Bold",
            fontSize=8,
            fillColor=GREEN,
        )
    )
    for tick in (-0.5, 0, 1, 2, 3, 4):
        x = left + (tick - minimum) * scale
        drawing.add(Line(x, 20, x, 72, strokeColor=colors.HexColor("#dce4e0"), strokeWidth=0.5))
        drawing.add(
            String(x - 5, 7, f"{tick:g}", fontSize=7, fillColor=MUTED)
        )
    drawing.add(Line(zero, 18, zero, 73, strokeColor=MUTED, strokeWidth=0.8))
    rows = [
        ("Attributed", attributed_roas, None, 55, GREEN),
        ("Incremental", incremental_roas["estimate"], incremental_roas, 33, TOMATO),
    ]
    for label, value, interval, y, fill in rows:
        drawing.add(String(0, y + 2, label, fontSize=8, fillColor=MUTED))
        end = left + (value - minimum) * scale
        drawing.add(Rect(min(zero, end), y, abs(end - zero), 9, fillColor=fill, strokeColor=None))
        drawing.add(String(end + 4, y + 1, f"{value:.2f}x", fontSize=8, fillColor=GREEN))
        if interval is not None:
            low = left + (interval["ci_95_low"] - minimum) * scale
            high = left + (interval["ci_95_high"] - minimum) * scale
            drawing.add(Line(low, y + 4.5, high, y + 4.5, strokeColor=GREEN, strokeWidth=1.4))
            drawing.add(Line(low, y + 1, low, y + 8, strokeColor=GREEN, strokeWidth=1.2))
            drawing.add(Line(high, y + 1, high, y + 8, strokeColor=GREEN, strokeWidth=1.2))
            drawing.add(Circle(end, y + 4.5, 2.5, fillColor=GREEN, strokeColor=colors.white))
    drawing.add(String(left, 0, "ROAS multiple", fontSize=6.5, fillColor=MUTED))
    return drawing


def _decomposition_chart(decomposition: dict[str, float]) -> Drawing:
    drawing = Drawing(480, 96)
    zero = 300
    scale = 170 / 400000
    drawing.add(
        String(
            0,
            83,
            "Kolkata week-21 GMV change by driver (INR)",
            fontName="Helvetica-Bold",
            fontSize=8,
            fillColor=GREEN,
        )
    )
    for tick in (-400000, -300000, -200000, -100000, 0):
        x = zero + tick * scale
        drawing.add(Line(x, 20, x, 72, strokeColor=colors.HexColor("#dce4e0"), strokeWidth=0.5))
        drawing.add(
            String(x - 10, 7, f"{tick // 1000}k" if tick else "0", fontSize=6.5, fillColor=MUTED)
        )
    drawing.add(Line(zero, 18, zero, 73, strokeColor=MUTED, strokeWidth=0.8))
    rows = [
        ("Traffic", decomposition["traffic"], 57),
        ("Conversion", decomposition["conversion"], 38),
        ("Order value", decomposition["average_order_value"], 19),
    ]
    for label, value, y in rows:
        end = zero + value * scale
        drawing.add(String(0, y + 2, label, fontSize=8, fillColor=MUTED))
        drawing.add(Rect(end, y, zero - end, 9, fillColor=TOMATO, strokeColor=None))
        drawing.add(String(zero + 5, y + 1, _money(value), fontSize=7.5, fillColor=GREEN))
    return drawing


def _footer(canvas, document) -> None:
    canvas.saveState()
    page_width, _ = A4
    canvas.setStrokeColor(colors.HexColor("#d8e0dc"))
    canvas.line(18 * mm, 14 * mm, page_width - 18 * mm, 14 * mm)
    canvas.setFont("Helvetica", 7)
    canvas.setFillColor(MUTED)
    canvas.drawString(18 * mm, 9 * mm, "Tomato Boost | Analysis based on 6 Apr-4 Oct 2026 data")
    canvas.drawRightString(page_width - 18 * mm, 9 * mm, f"{document.page} / 2")
    canvas.restoreState()


def create_readout(
    output_path: Path = OUTPUT,
    output_dir: Path = PROJECT_ROOT / "outputs",
) -> Path:
    did = json.loads((output_dir / "incrementality_summary.json").read_text(encoding="utf-8"))
    anomaly = json.loads((output_dir / "week21_summary.json").read_text(encoding="utf-8"))
    with (output_dir / "answers.csv").open(encoding="utf-8-sig", newline="") as answers_file:
        answers = {
            int(row["question_id"]): row
            for row in csv.DictReader(answers_file)
        }

    styles = getSampleStyleSheet()
    title = ParagraphStyle(
        "ReportTitle", parent=styles["Title"], fontName="Helvetica-Bold",
        fontSize=19, leading=22, textColor=GREEN, alignment=TA_CENTER, spaceAfter=5,
    )
    subtitle = ParagraphStyle(
        "Subtitle", parent=styles["Normal"], fontSize=8, leading=11,
        textColor=MUTED, alignment=TA_CENTER, spaceAfter=10,
    )
    heading = ParagraphStyle(
        "Section", parent=styles["Heading2"], fontName="Helvetica-Bold",
        fontSize=11, leading=13, textColor=GREEN, spaceBefore=7, spaceAfter=4,
    )
    body = ParagraphStyle(
        "BodySmall", parent=styles["BodyText"], fontSize=8.2, leading=10.8,
        spaceAfter=4,
    )
    small = ParagraphStyle(
        "Small", parent=body, fontSize=7.2, leading=9, textColor=MUTED,
    )
    table_style = ParagraphStyle(
        "TableText", parent=body, fontSize=7.2, leading=9, spaceAfter=0,
    )

    gmv = did["incremental_gmv_inr"]
    orders = did["incremental_orders"]
    iroas = did["incremental_roas"]
    pretrend = did["pretrend_differential_gmv_per_week"]
    attribution = float(answers[6]["value"])
    treated_attribution = float(did["attributed_roas_same_click_window"])
    city = anomaly["affected_city"]
    week20 = anomaly["week_20"]
    week21 = anomaly["week_21"]
    decomposition = anomaly["decomposition_inr"]
    benchmark = anomaly["app_version_benchmark"]

    story: list[Any] = [
        _paragraph("Boost ads: attributed sales look strong; causal lift is uncertain", title),
        _paragraph(
            "Executive readout | Six months of data across nine cities | INR values",
            subtitle,
        ),
        _paragraph("Bottom line", heading),
        _paragraph(
            f"Under the documented seven-day click rule, Boost generated {attribution:.2f}x "
            f"attributed ROAS overall. The staggered city rollout estimates {iroas['estimate']:.2f}x "
            f"incremental ROAS, with a 95% interval from {iroas['ci_95_low']:.2f}x to "
            f"{iroas['ci_95_high']:.2f}x. The interval includes zero: the data do not establish "
            "that Boost created positive incremental revenue, despite strong attributed ROAS.",
            body,
        ),
        _metric_table(
            [
                [
                    _paragraph("Measure", table_style),
                    _paragraph("Estimate", table_style),
                    _paragraph("95% interval / comparison", table_style),
                ],
                [
                    _paragraph("Overall attributed ROAS", table_style),
                    _paragraph(f"{attribution:.2f}x", table_style),
                    _paragraph("Seven-day click attribution; not causal", table_style),
                ],
                [
                    _paragraph("Incremental delivered orders", table_style),
                    _paragraph(f"{orders['estimated_total_increment']:,.0f}", table_style),
                    _paragraph(
                        f"{orders['estimated_total_ci_95'][0]:,.0f} to "
                        f"{orders['estimated_total_ci_95'][1]:,.0f}",
                        table_style,
                    ),
                ],
                [
                    _paragraph("Incremental GMV", table_style),
                    _paragraph(_money(gmv["estimated_total_increment"]), table_style),
                    _paragraph(
                        f"{_money(gmv['estimated_total_ci_95'][0])} to "
                        f"{_money(gmv['estimated_total_ci_95'][1])}",
                        table_style,
                    ),
                ],
                [
                    _paragraph("Incremental ROAS", table_style),
                    _paragraph(f"{iroas['estimate']:.2f}x", table_style),
                    _paragraph(f"{iroas['ci_95_low']:.2f}x to {iroas['ci_95_high']:.2f}x", table_style),
                ],
            ],
            [43 * mm, 40 * mm, 91 * mm],
        ),
        _roas_chart(treated_attribution, iroas),
        _paragraph("What the rollout analysis says", heading),
        _bullet(
            "Difference-in-differences compares Bengaluru, Hyderabad, Pune, and Chennai after "
            "1 June with five not-yet-launched cities through 26 July; the pre-period is 6 April-31 May.",
            body,
        ),
        _bullet(
            f"The point estimate is +{orders['estimated_total_increment']:,.0f} delivered orders "
            f"and {_money(gmv['estimated_total_increment'])} GMV over 32 treated city-weeks. "
            f"The GMV interval includes zero, and same-window attributed ROAS is {treated_attribution:.2f}x.",
            body,
        ),
        _bullet(
            f"The estimated pre-launch differential GMV trend is "
            f"{_money(pretrend['estimate'])} per week "
            f"(95% interval {_money(pretrend['ci_95_low'])} to {_money(pretrend['ci_95_high'])}; "
            f"p={pretrend['p_value_t_clusters_minus_1_df']:.2f}). This does not reject a linear "
            "pretrend difference, but it does not prove parallel trends.",
            body,
        ),
        _bullet(
            "Inference uses city-clustered standard errors with only nine clusters; confidence "
            "intervals are approximate and should not be treated as a definitive causal verdict.",
            body,
        ),
        _paragraph("Commercial recommendation", heading),
        _paragraph(
            "Do not price or scale Boost on attributed ROAS alone. Keep bids capped until randomized "
            "restaurant or geo holdouts establish incremental contribution after merchant margins. "
            "Use city/cuisine performance to choose controlled pilots, not as proof of lift; for "
            "example, Pizza has the highest attributed conversion (7.21%), but its incremental "
            "effect has not been estimated.",
            body,
        ),
        PageBreak(),
        _paragraph("Week-21 diagnosis and actions", title),
        _paragraph(
            "Week 21 is 24-30 August 2026 under dataset-relative Monday-Sunday numbering.",
            subtitle,
        ),
        _paragraph(f"{city}: a sharp conversion-led GMV decline", heading),
        _paragraph(
            f"{city} delivered GMV fell from {_money(week20['gmv_inr'])} in week 20 to "
            f"{_money(week21['gmv_inr'])} in week 21, a decline of "
            f"{_money(abs(anomaly['gmv_change_inr']))} ({abs(anomaly['gmv_change_inr']) / week20['gmv_inr']:.1%}). "
            "Traffic was nearly flat; conversion explains most of the drop.",
            body,
        ),
        _metric_table(
            [
                [
                    _paragraph("GMV driver", table_style),
                    _paragraph("Week 20", table_style),
                    _paragraph("Week 21", table_style),
                    _paragraph("Contribution to change", table_style),
                ],
                [
                    _paragraph("Sessions", table_style),
                    _paragraph(f"{week20['sessions']:,}", table_style),
                    _paragraph(f"{week21['sessions']:,}", table_style),
                    _paragraph(_money(decomposition["traffic"]), table_style),
                ],
                [
                    _paragraph("Delivered orders / sessions", table_style),
                    _paragraph(f"{week20['conversion_rate']:.2%}", table_style),
                    _paragraph(f"{week21['conversion_rate']:.2%}", table_style),
                    _paragraph(_money(decomposition["conversion"]), table_style),
                ],
                [
                    _paragraph("GMV / delivered order", table_style),
                    _paragraph(_money(week20["aov_inr"], 2), table_style),
                    _paragraph(_money(week21["aov_inr"], 2), table_style),
                    _paragraph(_money(decomposition["average_order_value"]), table_style),
                ],
            ],
            [42 * mm, 36 * mm, 36 * mm, 60 * mm],
        ),
        _decomposition_chart(decomposition),
        _paragraph("Most likely driver: Kolkata Android 7.4.0 conversion", heading),
        _paragraph(
            f"In Kolkata during week 21, Android 7.4.0 had {benchmark['suspect_sessions']:,} sessions "
            f"and {benchmark['suspect_delivered_orders']:,} delivered orders "
            f"({benchmark['suspect_conversion_rate']:.2%} conversion). Same-city Android 7.3.5 "
            f"converted at {benchmark['comparison_conversion_rate']:.2%} that week. Applying the "
            f"7.3.5 rate to 7.4.0 traffic implies about {benchmark['estimated_order_shortfall']:,.0f} "
            f"fewer orders and {_money(benchmark['estimated_gmv_shortfall_inr'])} lower GMV, "
            f"about {benchmark['share_of_city_week_gmv_decline']:.0%} of Kolkata's decline.",
            body,
        ),
        _paragraph(
            f"Rainfall increased from {anomaly['calendar']['week_20']['rain_mm']:.1f} mm to "
            f"{anomaly['calendar']['week_21']['rain_mm']:.1f} mm, with no festival days. The "
            "version comparison is observational, not proof of a software defect; client-side "
            "error logs are absent.",
            small,
        ),
        _paragraph("Actions", heading),
        _bullet(
            "Investigate or roll back Android 7.4.0 for Kolkata; add app-version conversion and "
            "checkout-success alerts before expanding releases.",
            body,
        ),
        _bullet(
            "Run randomized holdouts by restaurant or city/cuisine before changing CPCs or shifting "
            "large budgets. Set bids against estimated incremental contribution, not click-attributed GMV.",
            body,
        ),
        _bullet(
            "Report attributed and incremental ROAS separately. Treat the 3x sales claim as an "
            "attribution result under a declared rule, not as a causal return.",
            body,
        ),
        _paragraph("Definitions and data limits", heading),
        _paragraph(
            "GMV is delivered items_value_inr before discounts and excludes delivery fees. CTR uses "
            "served impressions. Attributed orders require the same known customer and restaurant "
            "within seven days; credit goes to the nearest prior click. Duplicate order IDs are "
            "collapsed after validation; order cities are standardized to restaurant cities. "
            "AOV comparisons among advertisers are descriptive because Boost adoption is voluntary.",
            small,
        ),
    ]

    output_path.parent.mkdir(parents=True, exist_ok=True)
    document = SimpleDocTemplate(
        str(output_path),
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=13 * mm,
        bottomMargin=19 * mm,
        title="Tomato Boost Executive Readout",
        author="Tomato Ads Analytics",
    )
    document.build(story, onFirstPage=_footer, onLaterPages=_footer)
    page_count = len(PdfReader(str(output_path)).pages)
    if page_count != 2:
        raise ValueError(f"Executive readout must be 2 pages; generated {page_count}.")
    return output_path


if __name__ == "__main__":
    path = create_readout()
    print(f"Created verified 2-page report: {path}")
