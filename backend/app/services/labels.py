import html
import io

from reportlab.graphics import renderPDF, renderSVG
from reportlab.graphics.barcode import qr
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from .traceability import lot_code

LABEL_W_MM, LABEL_H_MM = 75, 50
LABEL = (LABEL_W_MM * mm, LABEL_H_MM * mm)


def _fit(text: str, font: str, size: float, width: float, limit: int) -> list[str]:
    lines = simpleSplit(text, font, size, width)
    if len(lines) > limit:
        lines = lines[:limit]
        lines[-1] = lines[-1][: max(len(lines[-1]) - 1, 1)] + "..."
    return lines


def _shrink(text: str, font: str, size: float, width_mm: float, floor: float) -> tuple[str, float]:
    """One line made to fit its width: the font gets smaller (never below `floor`) before anything is cut off with dots."""
    text = " ".join(text.split())
    while size > floor and stringWidth(text, font, size) > width_mm * mm:
        size = round(size - 0.1, 2)
    if stringWidth(text, font, size) <= width_mm * mm:
        return text, size
    return _clip(text, font, size, width_mm), size


def _side(info: dict) -> list[tuple[str, bool]]:
    """Short lines under the item name, to the right of the QR code: which pack this is, and where the meat came from."""
    lines = [((info.get("pack") or "").upper(), True), ((info.get("warning") or "").upper(), True), (f"Origin: {info['origin']}" if info.get("origin") else "", False)]
    return [(line, bold) for line, bold in lines if line]


def _bare(info: dict) -> bool:
    """The label is printed without a QR code (a setting): the text is laid out over the whole width and the lot code is larger."""
    return info.get("qr") is False and not info.get("custom")


def _facts(info: dict) -> list[str]:
    """The readable lines under the item: who supplied it, the original dates, and when it was received or portioned."""
    supplier = info.get("supplier") or ""  # the supplier's batch and the original dates stay on the lot and behind the QR code: the label keeps one small date and the big use-by
    stamped = f"{info.get('stamp_label', 'Received')} {info['stamped']}" + (f"  by {info['by']}" if info.get("by") else "") if info.get("stamped") else ""
    return [line for line in (f"Supplier: {supplier}" if supplier else "", stamped) if line]


# A frozen lot label has a blank dotted box for the outlet to stick the small date-gun label (defrosted, use by) on: two columns, the QR code and the box on the left, the text on the right.
BOX_W, BOX_H, BOX_X, BOX_Y = 25.0, 16.0, 3.0, 21.0  # mm from the top left
BOX_QR = 17.0
BOX_COL, BOX_COL_W = 31.0, 41.0
TICK = 2.0  # mm: the short corner marks at the foot of the sticker area
BAND_TOP, BAND_BOTTOM = 37.8, 43.4  # the use-by line sits between two dotted lines instead of inside a thick outline, which spares the thermal head


def _clip(text: str, font: str, size: float, width_mm: float) -> str:
    text = " ".join(text.split())
    if stringWidth(text, font, size) <= width_mm * mm:
        return text
    while len(text) > 1 and stringWidth(text + "...", font, size) > width_mm * mm:
        text = text[:-1]
    return text.rstrip() + "..."


def _boxed_layout(info: dict) -> list[dict]:
    """The text of a frozen label with a date-gun box: every line with its size, weight and baseline (mm from the top), in one right-hand column."""
    out: list[dict] = []
    y = 3.0

    def add(text: str, size: float, bold: bool = False) -> None:
        nonlocal y
        if text:
            out.append({"text": text, "size": size, "bold": bold, "x": BOX_COL, "base": y + size * 0.3528 * 0.8})
            y += size * 0.3528 * 1.18

    font = lambda bold: "Helvetica-Bold" if bold else "Helvetica"
    for line in _fit(info["item"], font(True), 10, BOX_COL_W * mm, 2):
        add(line, 10, True)
    add(_clip(info.get("detail") or "", font(False), 7.2, BOX_COL_W), 7.2)
    y += 0.6
    add(_clip((info.get("pack") or "").upper(), font(True), 8.5, BOX_COL_W), 8.5, True)
    add(_clip((info.get("warning") or "").upper(), font(True), 8.5, BOX_COL_W), 8.5, True)
    if not _bare(info):
        for line in _fit(info.get("condition") or "", font(False), 6.8, BOX_COL_W * mm, 2):
            add(line, 6.8)
    add(_clip(f"Origin: {info['origin']}" if info.get("origin") else "", font(False), 6.8, BOX_COL_W), 6.8)
    y += 1.0
    stamped = f"{info.get('stamp_label', 'Received')} {info['stamped']}" + (f" by {info['by']}" if info.get("by") else "") if info.get("stamped") else ""
    for text in (f"Supplier: {info['supplier']}" if info.get("supplier") else "", "" if _bare(info) else stamped):
        if text:
            fitted, size = _shrink(text, font(False), 6.6, BOX_COL_W, 5.4)
            add(fitted, size)
    return out


def _box_captions() -> list[dict]:
    """Two small captions inside the date-gun box, a hint of the two lines the gun prints; the sticker covers them."""
    return [{"text": "AFTER DEFROSTING", "size": 5.5, "bold": True, "x": BOX_X + 1.5, "base": BOX_Y + 3.4}, {"text": "DEFROSTED", "size": 5, "bold": False, "x": BOX_X + 1.5, "base": BOX_Y + 7.6},
            {"text": "USE BY", "size": 5, "bold": False, "x": BOX_X + 1.5, "base": BOX_Y + 12.6}]


def labels_pdf(labels: list[dict], flip: bool = False) -> bytes:
    """One 75 x 50 mm page per label: QR, the readable facts, a bold use-by band and the lot code. `flip` turns each page 180 degrees for printers that feed the label the other way up."""
    buf = io.BytesIO()
    page = canvas.Canvas(buf, pagesize=LABEL)
    for info in labels:
        page.setPageRotation(180 if flip else 0)
        custom = bool(info.get("custom"))  # a manual label has no lot, so no QR code: its text uses the whole width
        boxed = bool(info.get("date_box")) and not custom
        bare = _bare(info)  # printed without a QR code: the text uses the whole width and the lot code is larger
        side, size = 3 * mm, (BOX_QR if boxed else 21) * mm
        if not custom and not bare:
            widget = qr.QrCodeWidget(info.get("link") or info["code"], barLevel="M")
            x0, y0, x1, y1 = widget.getBounds()
            drawing = Drawing(size, size, transform=[size / (x1 - x0), 0, 0, size / (y1 - y0), 0, 0])
            drawing.add(widget)
            renderPDF.draw(drawing, page, side, LABEL[1] - side - size)
        page.setFillColor(colors.black)
        if boxed:
            page.setLineWidth(0.25 * mm)
            page.setDash(1.2 * mm, 1.2 * mm)
            page.line(BOX_X * mm, LABEL[1] - BOX_Y * mm, (BOX_X + BOX_W) * mm, LABEL[1] - BOX_Y * mm)
            page.setDash()
            foot = LABEL[1] - (BOX_Y + BOX_H) * mm
            for x, dx in ((BOX_X * mm, 1), ((BOX_X + BOX_W) * mm, -1)):
                page.line(x, foot, x + dx * TICK * mm, foot)
                page.line(x, foot, x, foot + TICK * mm)
            for line in [*_boxed_layout(info), *_box_captions()]:
                page.setFont("Helvetica-Bold" if line["bold"] else "Helvetica", line["size"])
                page.drawString(line["x"] * mm, LABEL[1] - line["base"] * mm, line["text"])
        if boxed and bare:  # the corner where the QR code would be: what kind of food it is and when it was done
            page.setFont("Helvetica-Bold", 11)
            page.drawString(side, LABEL[1] - 8 * mm, info.get("condition") or "")
            page.setFont("Helvetica", 9)
            for n, part in enumerate(_fit(f"{info.get('stamp_label', 'Received')} {info.get('stamped') or ''}", "Helvetica", 9, BOX_W * mm, 2)):
                page.drawString(side, LABEL[1] - 12.8 * mm - n * 10.6, part)
        page.setFont("Helvetica", 6.5)
        for n, line in enumerate(_fit(info.get("condition") or "", "Helvetica", 6.5, size + 2 * mm, 2) if not custom and not boxed and not bare else []):
            page.drawString(side, LABEL[1] - side - size - 7 - n * 6.8, line)

        left = side if custom or bare else 29 * mm
        width = LABEL[0] - left - side
        y = LABEL[1] - 6 * mm
        if not boxed:
            item_pt, detail_pt, side_pt, bold_pt, fact_pt = (12, 8.4, 8.4, 9.5, 7.6) if bare else (10, 7.2, 7.4, 8.5, 7.4)
            page.setFont("Helvetica-Bold", item_pt)
            for line in _fit(info["item"], "Helvetica-Bold", item_pt, width, 2):
                page.drawString(left, y, line)
                y -= item_pt * 1.15
            if bare:
                y = LABEL[1] - 13.4 * mm
            page.setFont("Helvetica", detail_pt)
            for line in _fit(info.get("detail") or "", "Helvetica", detail_pt, width, 2):
                page.drawString(left, y, line)
                y -= detail_pt * 1.2

            lines = ([(info.get("condition") or "", True)] if bare and info.get("condition") else []) + _side(info)
            y = LABEL[1] - (19.6 if bare else 20.5) * mm
            for line, bold in lines:
                page.setFont("Helvetica-Bold" if bold else "Helvetica", bold_pt if bold else side_pt)
                for part in _fit(line, "Helvetica-Bold" if bold else "Helvetica", bold_pt if bold else side_pt, width, 1):
                    page.drawString(left, y, part)
                y -= 10.5 if bare else 9
            page.setFont("Helvetica", fact_pt)
            y = (50 - 33.2 if bare else 18.3) * mm
            for line in _facts(info):
                for part in _fit(line, "Helvetica", fact_pt, LABEL[0] - 2 * side, 1):
                    page.drawString(side, y, part)
                y -= 8.2

        band_y, band_h = 6.6 * mm, 5.6 * mm
        page.setLineWidth(0.35 * mm)
        if boxed:
            page.setDash(1.2 * mm, 1.2 * mm)
            for top in (BAND_TOP, BAND_BOTTOM):
                page.line(side, LABEL[1] - top * mm, LABEL[0] - side, LABEL[1] - top * mm)
            page.setDash()
        if not custom or info.get("use_by"):
            if not boxed:
                page.rect(side, band_y, LABEL[0] - 2 * side, band_h, stroke=1, fill=0)  # an outline, not a solid block: kinder to a thermal print head
            page.setFont("Helvetica-Bold", 12)
            page.drawCentredString(LABEL[0] / 2, band_y + 1.6 * mm, f"USE BY {info['use_by']}" if info.get("use_by") else "NO USE-BY SET")
        page.setFillColor(colors.black)
        page.setFont("Helvetica-Bold", 15 if bare else 12.5)
        page.drawCentredString(LABEL[0] / 2, (1.6 if bare else 2.2) * mm, info["code"])
        page.showPage()
    page.save()
    return buf.getvalue()


def _qr_svg(text: str) -> str:
    widget = qr.QrCodeWidget(text, barLevel="M")
    x0, y0, x1, y1 = widget.getBounds()
    drawing = Drawing(100, 100, transform=[100 / (x1 - x0), 0, 0, 100 / (y1 - y0), 0, 0])
    drawing.add(widget)
    svg = renderSVG.drawToString(drawing)
    return svg[svg.index("<svg"):].replace('width="100" height="100"', 'width="100%" height="100%"', 1)


_HTML_CSS = '''
@page { size: 75mm 50mm; margin: 0 }
* { box-sizing: border-box }
html, body { margin: 0; padding: 0; background: #fff; font-family: Helvetica, Arial, sans-serif; color: #000 }
.label { position: relative; width: 75mm; height: 50mm; overflow: hidden; page-break-after: always; break-after: page; background: #fff }
.label.flip { transform: rotate(180deg) }
.label > * { position: absolute; margin: 0 }
.qr { left: 3mm; top: 3mm; width: 21mm; height: 21mm }
.cond { left: 3mm; top: 24.4mm; width: 23mm; font-size: 6.5pt; line-height: 1; max-height: 4.8mm; overflow: hidden }
.item { left: 29mm; top: 3mm; width: 43mm; font-size: 10pt; font-weight: bold; line-height: 1.15; max-height: 8.3mm; overflow: hidden }
.detail { left: 29mm; top: 12mm; width: 43mm; font-size: 7.2pt; line-height: 1.15; max-height: 6mm; overflow: hidden }
.side { left: 29mm; width: 43mm; font-size: 7.4pt; line-height: 1; white-space: nowrap; overflow: hidden }
.side.b { font-size: 8.5pt; font-weight: bold }
.fact { left: 3mm; width: 69mm; font-size: 7pt; line-height: 1; white-space: nowrap; overflow: hidden }
.band { left: 3mm; top: 37.8mm; width: 69mm; height: 5.6mm; border: 0.35mm solid #000; color: #000; font-size: 12pt; font-weight: bold; text-align: center; line-height: 4.9mm }
.code { left: 3mm; top: 43.6mm; width: 69mm; font-size: 12.5pt; font-weight: bold; text-align: center }
.boxed .qr { width: 17mm; height: 17mm }
.boxed .datebox { left: 3mm; top: 21mm; width: 25mm; height: 16mm; border-top: 0.3mm dashed #000 }
.boxed .datebox::before, .boxed .datebox::after { content: ""; position: absolute; bottom: 0; width: 2mm; height: 2mm; border-bottom: 0.3mm solid #000 }
.boxed .datebox::before { left: 0; border-left: 0.3mm solid #000 }
.boxed .datebox::after { right: 0; border-right: 0.3mm solid #000 }
.boxed .band { border: 0; border-top: 0.3mm dashed #000; border-bottom: 0.3mm dashed #000; height: 5.6mm; line-height: 4.9mm }
.boxed .t { left: 31mm; width: 41mm; line-height: 1.2; white-space: nowrap }
.boxed .t.cap { left: 4.5mm; width: 22mm }
.boxed .code { top: 44.2mm }
.custom .item, .custom .detail, .custom .side { left: 3mm; width: 69mm }
.noqr .item { left: 3mm; width: 69mm; font-size: 12pt; max-height: 9mm }
.noqr .detail { left: 3mm; width: 69mm; top: 11.4mm; font-size: 8.4pt; max-height: 6.5mm }
.noqr .side { left: 3mm; width: 69mm; font-size: 8.4pt }
.noqr .side.b { font-size: 9.5pt }
.noqr .fact { font-size: 7.6pt }
.noqr .code { font-size: 15pt }
.noqr.boxed .cap { left: 3mm; top: 3mm; width: 25mm; font-size: 9pt; line-height: 1.2; white-space: normal }
.noqr.boxed .cap b { display: block; font-size: 11pt }
.custom .item { max-height: 8.3mm }
@media screen { body { background: #e5e7eb; padding: 12px } .label { margin: 0 0 12px; box-shadow: 0 1px 4px rgba(0,0,0,.3) } }
'''


def labels_html(labels: list[dict], flip: bool = False, layout: str = "landscape") -> str:
    """The same label as a web page that asks the browser for 75 x 50 mm paper and no margins, so the print dialog starts at the right size."""
    e = html.escape
    if layout == "portrait":
        return _portrait_html(labels, flip)
    pages = []
    for info in labels:
        if info.get("date_box") and not info.get("custom"):
            pages.append(_boxed_html(info, flip))
            continue
        bare = _bare(info)  # no QR code: the condition is one more line and the text uses the whole width
        facts = "".join(f'<div class="fact" style="top:{(31.4 if bare else 29.8) + n * 2.9:.1f}mm">{e(line)}</div>' for n, line in enumerate(_facts(info)))
        lines = ([(info.get("condition") or "", True)] if bare and info.get("condition") else []) + _side(info)
        side = "".join(f'<div class="side{" b" if bold else ""}" style="top:{(17.6 if bare else 18.6) + n * (3.7 if bare else 3.2):.1f}mm">{e(line)}</div>' for n, (line, bold) in enumerate(lines))
        use_by = f"USE BY {info['use_by']}" if info.get("use_by") else "NO USE-BY SET"
        pages.append(
            f'<div class="label{" flip" if flip else ""}{" custom" if info.get("custom") else ""}{" noqr" if bare else ""}">'
            + ("" if info.get("custom") or bare else f'<div class="qr">{_qr_svg(info.get("link") or info["code"])}</div><div class="cond">{e(info.get("condition") or "")}</div>') +
            f'<div class="item">{e(info["item"])}</div><div class="detail">{e(info.get("detail") or "")}</div>{side}{facts}'
            + ("" if info.get("custom") and not info.get("use_by") else f'<div class="band">{e(use_by)}</div>') + f'<div class="code">{e(info["code"])}</div></div>')
    return ('<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Labels</title>'
            f'<style>{_HTML_CSS}</style></head><body>{"".join(pages)}<script>window.addEventListener("load", function () {{ setTimeout(function () {{ window.print() }}, 300) }})</script></body></html>')


def _boxed_html(info: dict, flip: bool) -> str:
    e = html.escape
    lines = "".join(f'<div class="t{" cap" if l["x"] == BOX_X + 1.5 else ""}" style="top:{l["base"] - l["size"] * 0.3528 * 0.8:.2f}mm;font-size:{l["size"]}pt;font-weight:{"bold" if l["bold"] else "normal"}">{e(l["text"])}</div>'
                    for l in [*_boxed_layout(info), *_box_captions()])
    use_by = f"USE BY {info['use_by']}" if info.get("use_by") else "NO USE-BY SET"
    bare = _bare(info)
    corner = (f'<div class="cap"><b>{e(info.get("condition") or "")}</b>{e(str(info.get("stamp_label", "Received")) + " " + str(info.get("stamped") or ""))}</div>' if bare
              else f'<div class="qr">{_qr_svg(info.get("link") or info["code"])}</div>')
    return (f'<div class="label boxed{" flip" if flip else ""}{" noqr" if bare else ""}">{corner}<div class="datebox"></div>{lines}'
            f'<div class="band">{e(use_by)}</div><div class="code">{e(info["code"])}</div></div>')


_PORTRAIT_CSS = '''
@page { size: 50mm 75mm; margin: 0 }
* { box-sizing: border-box }
html, body { margin: 0; padding: 0; background: #fff; font-family: Helvetica, Arial, sans-serif; color: #000 }
.label { position: relative; width: 50mm; height: 75mm; overflow: hidden; page-break-after: always; break-after: page; background: #fff }
.label.flip { transform: rotate(180deg) }
.label > * { position: absolute; margin: 0; left: 3mm; width: 44mm }
.item { top: 3mm; font-size: 11pt; font-weight: bold; line-height: 1.12; max-height: 9.6mm; overflow: hidden }
.detail { top: 12.8mm; font-size: 7.5pt; line-height: 1.1; max-height: 5.6mm; overflow: hidden }
.meta { top: 18.8mm }
.meta > * { position: static; line-height: 1.1; white-space: nowrap; overflow: hidden }
.pack { font-size: 9.5pt; font-weight: bold }
.origin { font-size: 7.8pt }
.qr { top: 25mm; width: 19mm; height: 19mm }
.cond { top: 25.4mm; left: 27.5mm; width: 19.5mm; font-size: 7pt; line-height: 1.1; max-height: 14mm; overflow: hidden }
.facts { top: 45.4mm; font-size: 6.6pt; line-height: 1.08; max-height: 12.4mm; overflow: hidden }
.facts div { margin-bottom: 0.4mm }
.band { top: 58.6mm; height: 8mm; border: 0.35mm solid #000; color: #000; text-align: center; padding-top: 0.5mm; line-height: 1.05 }
.band small { display: block; font-size: 6.5pt; letter-spacing: .08em }
.band b { display: block; font-size: 10.5pt }
.code { top: 67.6mm; font-size: 10.5pt; font-weight: bold; text-align: center; line-height: 1 }
.custom .facts { top: 28mm; font-size: 7.5pt; max-height: 28mm }
.boxed .meta { max-height: 16mm; overflow: hidden }
.boxed .condline { font-size: 6.8pt; white-space: normal; max-height: 5.4mm }
.boxed .facts div { white-space: nowrap; line-height: 1; margin-bottom: 0.1mm }
.boxed .qr { top: 35.5mm; width: 16mm; height: 16mm }
.boxed .datebox { left: 22mm; top: 35.5mm; width: 25mm; height: 16mm; border-top: 0.3mm dashed #000 }
.boxed .datebox::before, .boxed .datebox::after { content: ""; position: absolute; bottom: 0; width: 2mm; height: 2mm; border-bottom: 0.3mm solid #000 }
.boxed .datebox::before { left: 0; border-left: 0.3mm solid #000 }
.boxed .datebox::after { right: 0; border-right: 0.3mm solid #000 }
.boxed .datebox span { position: absolute; left: 1.5mm; font-size: 5pt; line-height: 1; white-space: nowrap }
.boxed .facts { top: 51.9mm; max-height: none; overflow: visible }
.boxed .band { top: 62.4mm; height: 8mm; border: 0; border-top: 0.3mm dashed #000; border-bottom: 0.3mm dashed #000; padding-top: 0.6mm }
.boxed .code { top: 70.9mm }
.noqr .item { font-size: 12pt; max-height: 10.6mm }
.noqr .detail { top: 14.2mm; font-size: 8.4pt; max-height: 6.9mm }
.noqr .meta { top: 21.6mm }
.noqr .pack { font-size: 10.5pt }
.noqr .origin { font-size: 8.6pt }
.noqr .cond { left: 3mm; width: 44mm; top: 28.5mm; max-height: 5mm; font-size: 9.4pt; font-weight: bold; line-height: 1.1; white-space: nowrap }
.noqr .facts { top: 36mm; font-size: 7.4pt; max-height: 20mm }
.noqr .facts div { font-size: 7.6pt !important; margin-bottom: 0.8mm; white-space: normal; line-height: 1.12 }
.noqr .code { top: 67.4mm; font-size: 14pt }
.noqr.boxed .meta { max-height: 19mm }
.noqr.boxed .datebox { left: 3mm; top: 33.6mm; width: 44mm; height: 16mm }
.noqr.boxed .facts { top: 50.6mm; max-height: none }
.noqr.boxed .facts div { font-size: 6.8pt !important; margin-bottom: 0.3mm }
.noqr.boxed .band { top: 61.2mm }
.noqr.boxed .code { top: 70mm; font-size: 12pt }
.noqr.boxed .condline { font-size: 9pt; font-weight: bold; max-height: 5.4mm }
@media screen { body { background: #e5e7eb; padding: 12px } .label { margin: 0 0 12px; box-shadow: 0 1px 4px rgba(0,0,0,.3) } }
'''


def _portrait_facts(info: dict) -> list[tuple[str, float]]:
    """The supplier, dates and received lines of the portrait label with the size each needs. The supplier may take two lines; the dates shrink and use short words, and take a second line rather than lose the expiry. Four lines fit at full size; five fit when all are a little smaller."""
    width = 44.0
    blocks: list[list[tuple[str, float]]] = []
    for line in _facts(info):
        if line.startswith("Supplier:"):
            blocks.append([(part, 6.4) for part in _fit(line, "Helvetica", 6.4, width * mm, 2)])
            continue
        short = line.replace("Produced", "Prod").replace("Expiry", "Exp")
        fitted = None
        for variant in (line, short):
            text, size = _shrink(variant, "Helvetica", 6.6, width, 5.6)
            if text == " ".join(variant.split()):
                fitted = [(text, size)]
                break
        blocks.append(fitted or [(part, 6.0) for part in _fit(short, "Helvetica", 6.0, width * mm, 2)])
    lines = [line for block in blocks for line in block]
    if len(lines) > 4:  # a long supplier and long dates: everything smaller so five lines still fit above the use-by band
        lines = [(text, min(size, 5.4)) for text, size in lines]
    return lines


def _boxed_portrait(info: dict, flip: bool) -> str:
    """A frozen lot label on 50 x 75 mm stock: the QR code and the blank date-gun sticker area side by side, the text above and below, REFROZEN among the bold lines."""
    e = html.escape
    meta = "".join(f'<div class="{"pack" if bold else "origin"}">{e(line)}</div>' for line, bold in _side(info) if not line.startswith("Origin:"))
    meta += f'<div class="origin condline">{e(info.get("condition") or "")}</div>' + (f'<div class="origin">{e("Origin: " + info["origin"])}</div>' if info.get("origin") else "")
    facts = "".join(f'<div style="font-size:{size}pt">{e(text)}</div>' for text, size in _portrait_facts(info))
    use_by = e(info["use_by"]) if info.get("use_by") else "NOT SET"
    caps = "".join(f'<span style="top:{c["base"] - BOX_Y - c["size"] * 0.3528 * 0.8:.2f}mm;font-weight:{"bold" if c["bold"] else "normal"};font-size:{c["size"]}pt">{e(c["text"])}</span>' for c in _box_captions())
    bare = _bare(info)
    return (f'<div class="label boxed{" flip" if flip else ""}{" noqr" if bare else ""}"><div class="item">{e(info["item"])}</div><div class="detail">{e(info.get("detail") or "")}</div><div class="meta">{meta}</div>'
            + ("" if bare else f'<div class="qr">{_qr_svg(info.get("link") or info["code"])}</div>') + f'<div class="datebox">{caps}</div><div class="facts">{facts}</div>'
            f'<div class="band"><small>USE BY</small><b>{use_by}</b></div><div class="code">{e(info["code"])}</div></div>')


def _portrait_html(labels: list[dict], flip: bool) -> str:
    """The label for 50 x 75 mm stock fed the tall way: the same facts stacked, so the print dialog starts in portrait with no margins."""
    e = html.escape
    pages = []
    for info in labels:
        if info.get("date_box") and not info.get("custom"):
            pages.append(_boxed_portrait(info, flip))
            continue
        side = _side(info)
        meta = "".join(f'<div class="{"pack" if bold else "origin"}">{e(line)}</div>' for line, bold in side)
        facts = "".join(f"<div>{e(line)}</div>" for line in _facts(info))
        use_by = e(info["use_by"]) if info.get("use_by") else "NOT SET"
        bare = _bare(info)
        pages.append(
            f'<div class="label{" flip" if flip else ""}{" custom" if info.get("custom") else ""}{" noqr" if bare else ""}"><div class="item">{e(info["item"])}</div><div class="detail">{e(info.get("detail") or "")}</div><div class="meta">{meta}</div>'
            + ("" if info.get("custom") else ("" if bare else f'<div class="qr">{_qr_svg(info.get("link") or info["code"])}</div>') + f'<div class="cond">{e(info.get("condition") or "")}</div>') + f'<div class="facts">{facts}</div>'
            + ("" if info.get("custom") and not info.get("use_by") else f'<div class="band"><small>USE BY</small><b>{use_by}</b></div>') + f'<div class="code">{e(info["code"])}</div></div>')
    return ('<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Labels</title>'
            f'<style>{_PORTRAIT_CSS}</style></head><body>{"".join(pages)}<script>window.addEventListener("load", function () {{ setTimeout(function () {{ window.print() }}, 300) }})</script></body></html>')


def _zpl_text(text: str) -> str:
    return text.replace("^", " ").replace("~", " ")


def _boxed_zpl(info: dict, dot: float, width: int, height: int, flip: bool) -> list[str]:
    side = round(3 * dot)
    full = width - 2 * side
    magnification = max(2, int(BOX_QR * dot / 29))
    out = ["^XA", "^POI" if flip else "^PON", f"^PW{width}", f"^LL{height}", "^LH0,0", "^CI28"]
    if _bare(info):  # no QR code: the corner says what kind of food it is and when it was done
        big, small = round(3.9 * dot), round(3.2 * dot)
        out += [f"^FO{side},{side}^A0N,{big},{big}^FB{round(BOX_W * dot)},1,0,L^FD{_zpl_text(info.get('condition') or '')}^FS",
                f"^FO{side},{round(8.2 * dot)}^A0N,{small},{small}^FB{round(BOX_W * dot)},2,0,L^FD{_zpl_text(str(info.get('stamp_label', 'Received')) + ' ' + str(info.get('stamped') or ''))}^FS"]
    else:
        out.append(f"^FO{side},{side}^BQN,2,{magnification}^FDMA,{_zpl_text(info.get('link') or info['code'])}^FS")
    x0, y0, w, h, thick = round(BOX_X * dot), round(BOX_Y * dot), round(BOX_W * dot), round(BOX_H * dot), max(1, round(0.3 * dot))
    dash, step, tick = round(1.2 * dot), round(2.4 * dot), round(TICK * dot)

    def dotted(x: int, y: int, length: int) -> list[str]:  # a dotted line, drawn as short dashes
        return [f"^FO{x + k},{y}^GB{min(dash, length - k)},{thick},{thick}^FS" for k in range(0, length, step)]

    out += dotted(x0, y0, w)  # the sticker area: a dotted top line and two short marks at its lower corners
    out += [f"^FO{x0},{y0 + h - thick}^GB{tick},{thick},{thick}^FS", f"^FO{x0},{y0 + h - tick}^GB{thick},{tick},{thick}^FS",
            f"^FO{x0 + w - tick},{y0 + h - thick}^GB{tick},{thick},{thick}^FS", f"^FO{x0 + w - thick},{y0 + h - tick}^GB{thick},{tick},{thick}^FS"]
    out += dotted(side, round(BAND_TOP * dot), full) + dotted(side, round(BAND_BOTTOM * dot), full)
    for line in [*_boxed_layout(info), *_box_captions()]:
        size = round(line["size"] * 0.3528 * dot)
        wide = round((BOX_W - 3 if line["x"] == BOX_X + 1.5 else BOX_COL_W) * dot)
        out.append(f"^FO{round(line['x'] * dot)},{round((line['base'] - line['size'] * 0.3528 * 0.8) * dot)}^A0N,{size},{size}^FB{wide},1,0,L^FD{_zpl_text(line['text'])}^FS")
    out += [f"^FO{side},{round(38.9 * dot)}^A0N,{round(3.6 * dot)},{round(3.6 * dot)}^FB{full},1,0,C^FD"
            f"{_zpl_text('USE BY ' + info['use_by'] if info.get('use_by') else 'NO USE-BY SET')}^FS",
            f"^FO{side},{round((43.8 if _bare(info) else 44.2) * dot)}^A0N,{round((5.3 if _bare(info) else 4.2) * dot)},{round((5.3 if _bare(info) else 4.2) * dot)}^FB{full},1,0,C^FD{_zpl_text(info['code'])}^FS", "^XZ"]
    return out


def labels_zpl(labels: list[dict], dpi: int = 203, flip: bool = False) -> str:
    """The same label in Zebra's own language, sized for the given printer resolution."""
    dot = dpi / 25.4
    width, height = round(LABEL_W_MM * dot), round(LABEL_H_MM * dot)
    side = round(3 * dot)
    magnification = max(2, int(21 * dot / 29))
    full = width - 2 * side
    out = []
    for info in labels:
        if info.get("date_box") and not info.get("custom"):
            out += _boxed_zpl(info, dot, width, height, flip)
            continue
        custom = bool(info.get("custom"))
        bare = _bare(info)
        left = side if custom or bare else round(29 * dot)
        block = width - left - side
        small, big = round((3.0 if bare else 2.6) * dot), round((4.2 if bare else 3.6) * dot)
        facts = _facts(info)
        out += ["^XA", "^POI" if flip else "^PON", f"^PW{width}", f"^LL{height}", "^LH0,0", "^CI28",
                *([] if custom or bare else [f"^FO{side},{side}^BQN,2,{magnification}^FDMA,{_zpl_text(info.get('link') or info['code'])}^FS",
                                     f"^FO{side},{round(25 * dot)}^A0N,{round(2.3 * dot)},{round(2.3 * dot)}^FB{round(23 * dot)},2,0,L^FD{_zpl_text(info.get('condition') or '')}^FS"]),
                f"^FO{left},{side}^A0N,{big},{big}^FB{block},2,0,L^FD{_zpl_text(info['item'])}^FS",
                f"^FO{left},{round(11.4 * dot) if bare else side + 2 * big + round(1.2 * dot)}^A0N,{small},{small}^FB{block},2,0,L^FD{_zpl_text(info.get('detail') or '')}^FS"]
        lines = ([(info.get("condition") or "", True)] if bare and info.get("condition") else []) + _side(info)
        for n, (line, bold) in enumerate(lines):
            size = round(((3.4 if bold else 3.0) if bare else (3.0 if bold else 2.6)) * dot)
            out.append(f"^FO{left},{round(((17.6 if bare else 18.6) + n * (3.7 if bare else 3.2)) * dot)}^A0N,{size},{size}^FB{block},1,0,L^FD{_zpl_text(line)}^FS")
        for n, line in enumerate(facts):
            out.append(f"^FO{side},{round(((31.4 if bare else 29.8) + n * 2.9) * dot)}^A0N,{small},{small}^FB{full},1,0,L^FD{_zpl_text(line)}^FS")
        if not custom or info.get("use_by"):
            out += [f"^FO{side},{round(37.8 * dot)}^GB{full},{round(5.6 * dot)},{max(1, round(0.35 * dot))}^FS",
                    f"^FO{side},{round(38.9 * dot)}^A0N,{round(3.6 * dot)},{round(3.6 * dot)}^FB{full},1,0,C^FD"
                    f"{_zpl_text('USE BY ' + info['use_by'] if info.get('use_by') else 'NO USE-BY SET')}^FS"]
        out += [f"^FO{side},{round((43.4 if bare else 43.6) * dot)}^A0N,{round((5.3 if bare else 4.2) * dot)},{round((5.3 if bare else 4.2) * dot)}^FB{full},1,0,C^FD{_zpl_text(info['code'])}^FS",
                "^XZ"]
    return "\n".join(out) + "\n"
