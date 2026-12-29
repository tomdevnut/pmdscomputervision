"""Self-contained HTML report: one file to mail, archive or print to PDF."""

import base64
from datetime import datetime
from html import escape
from pathlib import Path

from cadmatch.defects import Defect
from cadmatch.features import FeatureResult, Measurement
from cadmatch.palette import scale_limit_mm
from cadmatch.pipeline import InspectionResult
from cadmatch.render import Picture, render_views

VERDICTS = {
    "pass": ("Within tolerance", "ok"),
    "fail": ("Out of tolerance", "bad"),
    "inconclusive": ("Cannot tell from this scan", "open"),
}
STATUS_TEXT = {
    "ok": "OK",
    "out": "Out",
    "uncertain": "Unclear",
    "missing": "Missing",
    "not_seen": "Not seen",
}

_STYLE = """
:root{--ink:#1b2422;--soft:#5d6866;--line:#d5dad7;--ok:#256d49;--bad:#a5261f;--open:#80601a}
*{box-sizing:border-box}
body{font:15px/1.5 -apple-system,"Segoe UI",Roboto,sans-serif;color:var(--ink);background:#fff;
 max-width:980px;margin:0 auto;padding:40px 28px;font-variant-numeric:tabular-nums}
h1{font-size:26px;margin:0;line-height:1.2}h2{font-size:17px;margin:36px 0 10px}
.meta,.note{color:var(--soft);margin:4px 0 0}
.verdict{margin:26px 0 0;padding:16px 20px;border:2px solid;border-radius:6px}
.verdict strong{font-size:21px}.verdict ul{margin:8px 0 0;padding-left:20px}
.ok{color:var(--ok)}.bad{color:var(--bad)}.open{color:var(--open)}
.verdict li{color:var(--ink)}
.views{display:grid;grid-template-columns:1fr 1fr;gap:14px}
figure{margin:0}figcaption{color:var(--soft)}svg{width:100%;height:auto;display:block}
.scale{height:12px;border-radius:2px;margin:14px 0 4px;background:linear-gradient(90deg,
 #163e94,#4285d6 22%,#a8c8e2 37%,#dee0db 50%,#f0c4a0 63%,#e2703a 78%,#9e181e)}
.ticks{display:flex;justify-content:space-between;color:var(--soft)}
dl{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;margin:0}
dt{color:var(--soft)}dd{margin:0;font-size:19px;font-weight:600}
table{width:100%;border-collapse:collapse}
th,td{text-align:left;padding:7px 10px 7px 0;border-bottom:1px solid var(--line);vertical-align:top}
th{font-weight:600;color:var(--soft)}td.n,th.n{text-align:right}
@media print{body{padding:0}h2{break-after:avoid}tr,figure{break-inside:avoid}
 *{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
@media(max-width:640px){.views{grid-template-columns:1fr}dl{grid-template-columns:1fr 1fr}}
"""


def write_report(result: InspectionResult, path: Path, title: str) -> None:
    path.write_text(build_report(result, title, render_views(result)), encoding="utf-8")


def build_report(result: InspectionResult, title: str, pictures: list[Picture]) -> str:
    text, css = VERDICTS[result.verdict]
    stats, limit = result.statistics, scale_limit_mm(result.config.tolerance_mm)
    when = f"{datetime.now().astimezone():%d %B %Y at %H:%M}"
    size = " × ".join(f"{side:.1f}" for side in result.cad.size_mm)
    reasons = "".join(f"<li>{escape(reason)}</li>" for reason in result.reasons)
    warnings = "".join(f'<p class="note">{escape(w)}</p>' for w in result.warnings)
    facts = (
        ("Surface within tolerance", f"{stats.conformity_pct:.1f}%"),
        ("Average deviation", f"{stats.mean_mm:+.2f} mm"),
        ("Typical range", f"{stats.min_mm:+.2f} to {stats.max_mm:+.2f} mm"),
        ("Surface scanned", f"{stats.coverage_pct:.0f}%"),
        ("Tolerance", f"±{result.config.tolerance_mm:g} mm"),
        ("Overall size", f"{stats.overall_size_error_pct:+.2f}%"),
        ("Measuring uncertainty", f"±{stats.uncertainty_mm:.2f} mm"),
        ("Points on the part", f"{len(result.scan.points):,}"),
    )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)} – inspection report</title><style>{_STYLE}</style></head><body>
<h1>{escape(title)}</h1>
<p class="meta">Inspected on {when} · part size {size} mm</p>
<section class="verdict {css}"><strong>{text}</strong><ul>{reasons}</ul></section>
{warnings}
<h2>Deviation from the CAD model</h2>
<div class="views">{"".join(_figure(p) for p in pictures)}</div>
<div class="scale"></div>
<div class="ticks"><span>−{limit:g} mm, material missing</span><span>as drawn</span>
<span>+{limit:g} mm, extra material</span></div>
<p class="note">Grey areas were not scanned. Numbers mark the defects listed below.</p>
<h2>Key figures</h2>
<dl>{"".join(f"<div><dt>{k}</dt><dd>{v}</dd></div>" for k, v in facts)}</dl>
{_defect_table(result)}
<h2>Holes, bosses and planes</h2>
{_feature_table(result.features)}
<p class="note">± values are 95% uncertainties. A dimension is out of tolerance only when the
error exceeds the tolerance by more than its uncertainty, and within tolerance only when it stays
inside by the same margin.</p>
</body></html>"""


def _figure(picture: Picture) -> str:
    data = base64.b64encode(picture.png).decode("ascii")
    marks = "".join(
        f'<circle cx="{x:.0f}" cy="{y:.0f}" r="17" fill="#1b2422" stroke="#fff" stroke-width="3"/>'
        f'<text x="{x:.0f}" y="{y + 7:.0f}" text-anchor="middle" font-size="20" '
        f'font-weight="700" fill="#fff">{index + 1}</text>'
        for index, x, y in picture.markers
    )
    return (
        f'<figure><svg viewBox="0 0 {picture.width} {picture.height}" role="img" '
        f'aria-label="{picture.name} view coloured by deviation">'
        f'<image href="data:image/png;base64,{data}" width="{picture.width}" '
        f'height="{picture.height}"/>{marks}</svg>'
        f"<figcaption>{picture.name}</figcaption></figure>"
    )


def _defect_table(result: InspectionResult) -> str:
    if not result.defects:
        return ""
    rows = "".join(
        f"<tr><td>{index}</td><td>{_kind(d)}</td>"
        f'<td>{escape(d.where)}</td><td class="n">{d.peak_mm:+.2f} mm</td>'
        f'<td class="n">{d.area_mm2 / 100:.2f} cm²</td></tr>'
        for index, d in enumerate(result.defects, 1)
    )
    return (
        "<h2>Surface defects</h2><table><thead><tr><th>#</th><th>Kind</th><th>Where</th>"
        f'<th class="n">Peak</th><th class="n">Area</th></tr></thead><tbody>{rows}</tbody></table>'
    )


def _kind(defect: Defect) -> str:
    text = "Extra material" if defect.kind == "excess" else "Missing material"
    return f"{text}, check by eye" if defect.needs_check else text


def _feature_table(features: tuple[FeatureResult, ...]) -> str:
    rows = []
    for feature in features:
        css = {"ok": "ok", "out": "bad", "missing": "bad", "uncertain": "open"}.get(
            feature.status, "meta"
        )
        detail = "<br>".join(_measurement(m) for m in feature.measurements)
        rows.append(
            f'<tr><td>{escape(feature.name)}</td><td class="{css}">{STATUS_TEXT[feature.status]}'
            f"</td><td>{detail or escape(feature.message)}</td></tr>"
        )
    head = "<tr><th>Feature</th><th>Result</th><th>Measured</th></tr>"
    return f"<table><thead>{head}</thead><tbody>{''.join(rows)}</tbody></table>"


def _measurement(m: Measurement) -> str:
    unit = "°" if m.unit == "deg" else " mm"
    if m.nominal:
        return (
            f"{escape(m.label)} {m.measured:.2f}{unit} instead of {m.nominal:.2f}{unit} "
            f"({m.deviation:+.2f} ± {m.uncertainty:.2f})"
        )
    return f"{escape(m.label)} {m.measured:+.2f} ± {m.uncertainty:.2f}{unit}"
