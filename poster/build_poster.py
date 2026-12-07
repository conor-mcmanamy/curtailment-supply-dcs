"""Build the conference poster from the AACL template.

Usage: uv run poster/make_figures.py && uv run --with python-pptx --with pandas python poster/build_poster.py
(needs solved runs/*_all_sensitivities and runs/*_report_extras batches)
Content follows 15S09_final_project.pdf (the written report).
"""
import copy
from pathlib import Path
from lxml import etree
from pptx import Presentation
from pptx.util import Inches, Pt, Emu
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "poster" / "aacl_poster_template.pptx"
OUT = ROOT / "poster" / "curtailment_poster.pptx"
FIG = ROOT / "selected_results" / "all_sensitivities" / "figures"

A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NAVY = "004D90"
FONT = "Tahoma"

prs = Presentation(str(TEMPLATE))

# Drop the instructions slide; keep only the poster.
sldIdLst = prs.slides._sldIdLst
first = sldIdLst[0]
prs.part.drop_rel(first.rId)
sldIdLst.remove(first)
slide = prs.slides[0]

shapes = {sh.shape_id: sh for sh in slide.shapes}

# Remove template example art, logos and the QR block.
for sid in (93, 94, 96, 100, 102, 105, 106, 109):
    el = shapes[sid]._element
    el.getparent().remove(el)


def place(sh, x, y, w, h):
    sh.left, sh.top, sh.width, sh.height = Inches(x), Inches(y), Inches(w), Inches(h)


def run_xml(text, size, bold=False, color="dk1", italic=False):
    clr = (f'<a:schemeClr val="{color}"/>' if color in ("dk1", "lt1")
           else f'<a:srgbClr val="{color}"/>')
    t = (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    return (f'<a:r><a:rPr lang="en-US" sz="{int(size*100)}" b="{int(bold)}" i="{int(italic)}" dirty="0">'
            f'<a:solidFill>{clr}</a:solidFill><a:latin typeface="{FONT}"/><a:ea typeface="{FONT}"/>'
            f'<a:cs typeface="{FONT}"/><a:sym typeface="{FONT}"/></a:rPr><a:t>{t}</a:t></a:r>')


def para_xml(kind, runs, size, color="dk1", space_after=0):
    """kind: head | bullet | plain | center. runs: str or list of (text, bold)."""
    if isinstance(runs, str):
        runs = [(runs, kind == "head")]
    spc = f'<a:spcBef><a:spcPts val="0"/></a:spcBef><a:spcAft><a:spcPts val="{int(space_after*100)}"/></a:spcAft>'
    if kind == "bullet":
        ind = int(Pt(size) * 0.9)
        ppr = (f'<a:pPr marL="{ind}" indent="-{ind}" algn="l">{spc}'
               f'<a:buClr><a:srgbClr val="{NAVY}"/></a:buClr><a:buSzPct val="100000"/>'
               f'<a:buFont typeface="Arial"/><a:buChar char="&#8226;"/></a:pPr>')
    else:
        algn = "ctr" if kind in ("head", "center") else "l"
        ppr = f'<a:pPr marL="0" indent="0" algn="{algn}">{spc}<a:buNone/></a:pPr>'
    body = "".join(run_xml(t, size, b, color) for t, b in runs)
    return f'<a:p xmlns:a="{A}">{ppr}{body}</a:p>'


def set_text(sh, paras, anchor="t", inset=0.45):
    tb = sh._element.find(f"{{http://schemas.openxmlformats.org/presentationml/2006/main}}txBody")
    for p in tb.findall(f"{{{A}}}p"):
        tb.remove(p)
    for px in paras:
        tb.append(etree.fromstring(px))
    bp = tb.find(f"{{{A}}}bodyPr")
    bp.set("anchor", anchor)
    for k in ("lIns", "rIns"):
        bp.set(k, str(int(Inches(inset))))
    for k in ("tIns", "bIns"):
        bp.set(k, str(int(Inches(0.15))))


def head(text, size=40):
    return para_xml("head", [(text, True)], size, color=NAVY, space_after=10)


def bullets(items, size=28, after=10):
    return [para_xml("bullet", it, size, space_after=after) for it in items]


def textbox(x, y, w, h, paras, name, anchor="t"):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tb.name = name
    tb.text_frame.word_wrap = True
    set_text(tb, paras, anchor=anchor, inset=0.05)
    return tb


# ---------------------------------------------------------------- layout grid
M = 0.64            # outer margin
GAP = 0.45
TOP = 3.30
BOTTOM = 22.72       # boxes end here; the data-sources footnote sits below
FOOT_Y = 22.86
LX, LW = M, 9.9
CX, CW = LX + LW + GAP, 15.2
RX = CX + CW + GAP
RW = 36 - M - RX

# ---------------------------------------------------------------- title banner
title = shapes[92]
place(title, M, 0.45, 36 - 2 * M, 2.45)
set_text(title, [
    para_xml("center", [("Cost-Optimal Data Center Self-Supply Under Curtailment", True)], 60, color="lt1", space_after=4),
    para_xml("center", "Charles Loriot, Conor McManamy", 34, color="lt1"),
    para_xml("center", "Massachusetts Institute of Technology  ·  15.S09 Term Project  ·  December 2026", 28, color="lt1"),
], anchor="ctr")

# ---------------------------------------------------------------- left column
mot = shapes[95]
MOT_H = 6.75
place(mot, LX, TOP, LW, MOT_H)
set_text(mot, [head("Motivation")] + bullets([
    "Data center load growth is straining grid planning and interconnection",
    [("New deals let the grid operator ", False), ("curtail", True),
     (" a data center during system stress, in exchange for a faster, cheaper interconnection", False)],
    "The data center's own customers still expect firm, high-availability service",
    [("Question: ", True), ("what mix of backup resources meets every curtailment event at the lowest annual cost?", False)],
]))

# The template's second left box (light blue) becomes the problem/model box.
shapes[97]._element.getparent().remove(shapes[97]._element)

meth = shapes[98]
METH_Y = TOP + MOT_H + GAP
place(meth, LX, METH_Y, LW, BOTTOM - METH_Y)
set_text(meth, [head("Method")] + bullets([
    [("Two-stage stochastic LP: ", True),
     ("build first, then dispatch in every event (Julia, Gurobi)", False)],
    [("84 equally weighted events: ", True),
     ("19 events/yr that start 4, 5 or 6 p.m., last 3–9 h, and cut between 25 and 100% of load (ERCOT North Hub)", False)],
    [("100 MW data center; ", True), ("up to 10% of load can be shifted at $10/MWh", False)],
], size=28, after=16))

# Candidate resource table (report Table 2)
rows = [
    ("Resource", "Build\nk$/MW-yr", "Run\n$/MWh", "t CO₂\n/MWh"),
    ("Diesel", "85.2", "291", "0.631"),
    ("Li-ion", "91.4*", "0", "0"),
    ("Iron-air (100 h)", "218.2", "0", "0"),
    ("Solar PV", "146.4", "0", "0"),
    ("VPP contract", "60.0", "1,000", "0"),
]
TBL_Y = METH_Y + 5.85
tw = LW - 0.9
gt = slide.shapes.add_table(len(rows), 4, Inches(LX + 0.45), Inches(TBL_Y), Inches(tw), Inches(5.0))
gt.name = "Resource table"
tbl = gt.table
colw = [2.95, 2.35, 1.6, tw - 3.5 - 2.0 - 1.75]
for i, w in enumerate(colw):
    tbl.columns[i].width = Inches(w)
tbl.rows[0].height = Inches(1.2)
for r in range(1, len(rows)):
    tbl.rows[r].height = Inches(0.7)
for r, row in enumerate(rows):
    for c, val in enumerate(row):
        cell = tbl.cell(r, c)
        cell.fill.solid()
        cell.fill.fore_color.rgb = RGBColor.from_string(NAVY if r == 0 else ("FFFFFF" if r % 2 else "F2F7FB"))
        cell.margin_left = cell.margin_right = Inches(0.08)
        cell.margin_top = cell.margin_bottom = Inches(0.04)
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        tf = cell.text_frame
        lines = val.split("\n")
        for li, line in enumerate(lines):
            p = tf.paragraphs[0] if li == 0 else tf.add_paragraph()
            p.alignment = PP_ALIGN.LEFT if c == 0 else PP_ALIGN.RIGHT
            run = p.add_run()
            run.text = line
            run.font.name = FONT
            run.font.size = Pt(26)
            run.font.bold = (r == 0) or (r == 1)
            run.font.color.rgb = RGBColor.from_string("FFFFFF" if r == 0 else "000000")
# Plain table style (no banding from the default style id)
tblPr = gt._element.graphic.graphicData.tbl.tblPr
tblPr.set("firstRow", "1"); tblPr.set("bandRow", "0")

textbox(LX + 0.45, TBL_Y + 1.2 + 0.7 * 5 + 0.12, tw, 1.2, [
    para_xml("plain", "*plus 24.6 k$/MWh-yr of storage. Costs annualized at 7.7% over 20 years; the VPP has no build cost, only a yearly fee and a call price.", 22),
], "Table note")

# ---------------------------------------------------------------- centre column
main = shapes[99]
MAIN_H = 11.3
place(main, CX, TOP, CW, MAIN_H)
set_text(main, [
    head("Main Finding", 44),
    para_xml("center", [("Diesel alone is the least-cost backup after load shifting. ", True),
                        ("Clean resources enter only under extreme carbon prices or limits on diesel.", False)],
             32, color="000000"),
])
# Poster-scale small multiples (poster/make_figures.py); SIXTH picks the bottom-right panel.
SIXTH = "sigma_max"          # or "p_max_vpp", "unserved_penalty"
slide.shapes.add_picture(str(ROOT / "poster" / "figures" / f"sensitivity_power_{SIXTH}.png"),
                         Inches(11.51), Inches(5.61), Inches(14.15), Inches(8.79))
slide.shapes[-1].name = "Installed power across sensitivities"

sup = shapes[101]
SUP_Y = TOP + MAIN_H + GAP
SUP_H = BOTTOM - SUP_Y
place(sup, CX, SUP_Y, CW, SUP_H)
set_text(sup, [head("Optimization Model")])
mw = CW - 1.4
mh = mw * 6.55 / 14.2
slide.shapes.add_picture(str(ROOT / "poster" / "figures" / "model.png"), Inches(CX + 0.7),
                         Inches(SUP_Y + 1.05 + (SUP_H - 1.05 - mh) / 2 - 0.1), Inches(mw), Inches(mh))
slide.shapes[-1].name = "Optimization model"

# ---------------------------------------------------------------- right column
kf = shapes[107]
KF_H = 6.4
place(kf, RX, TOP, RW, KF_H)
set_text(kf, [head("Key Findings")] + bullets([
    [("$9.47M/yr ", True), ("for 90 MW of diesel, about ", False), ("$95/\u2060kW-yr", True), (" to accept curtailment", False)],
    [("Without diesel, ", True), ("90 MW of iron-air costs $19.6M/yr, twice the base case: about $2,700 per tonne of CO₂ avoided", False)],
    [("Load flexibility is cheapest: ", True), ("shifting up to 50% of load cuts cost from $10.6M to $5.0M/\u2060yr", False)],
    "Event frequency, Li-ion cost (even 0.4×), the unserved-load penalty and VPP terms never change the mix",
], size=24, after=8))

# Carbon sweep: clean share of backup energy (report Table 5 definition)
cb = shapes[104]
CB_Y = TOP + KF_H + GAP
CB_H = 6.85
place(cb, RX, CB_Y, RW, CB_H)
set_text(cb, [head("Carbon Price Sweep")])
cw = RW - 0.5
chh = cw * 4.4 / 8.2
slide.shapes.add_picture(str(ROOT / "poster" / "figures" / "carbon_clean_share.png"),
                         Inches(RX + 0.25), Inches(CB_Y + 0.95), Inches(cw), Inches(chh))
slide.shapes[-1].name = "Clean share vs carbon price"
textbox(RX + 0.35, CB_Y + CB_H - 1.35, RW - 0.7, 1.31, [
    para_xml("plain", [("Iron-air enters only between $950 and $1,900/t. ", True),
                       ("Clean share is defined as share of backup energy from zero-emission resources.", False)], 20),
], "Carbon chart note")

fw = shapes[108]
FW_Y = CB_Y + CB_H + GAP
FW_H = BOTTOM - FW_Y
place(fw, RX, FW_Y, RW, FW_H)
set_text(fw, [head("Limits & Next Steps")] + bullets([
    "Events are independent; fuel and storage start every event full; curtailment scenarios are exogenous",
    [("Next: ", True), ("model grid interaction and allow market participation, so resources can earn revenue outside of curtailment events", False)],
    [("Next: ", True), ("fuel resupply costs that rise with scarcity", False)],
    [("Next: ", True), ("incorporate local externalities, like noise", False)],
], size=24, after=6))

# Data sources as a one-line footnote inside the bottom margin.
refs = shapes[103]
refs._element.getparent().remove(refs._element)
textbox(M, FOOT_Y, 36 - 2 * M, 0.5, [
    para_xml("plain", [("Data: ", True), ("Aurora 2026; Lazard 2026; NREL 2025; Form Energy; Berkeley Lab 2024; EIA; EPA; Brattle 2024; PJM; PVWatts. See the report for full references.", False)], 24),
], "Data sources footnote")

OUT.parent.mkdir(exist_ok=True)
prs.save(str(OUT))
print("wrote", OUT)
