"""Printable session report: one completed simulation, told in three pages.

Page one is the story (result, price, liquidity), page two the traders and the
detectors, page three the measurements and how to read them. Typeface and colours
are the web app's.
"""

from datetime import date, datetime
from io import BytesIO
from math import ceil, floor, isfinite, log10
from pathlib import Path
from statistics import median
from typing import Any, Callable
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    Indenter,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

# The web app's fonts, cut to the three weights used here (SIL Open Font License, see OFL.txt beside them).
DISPLAY, SANS, BOLD = "FunnelDisplay-SemiBold", "FunnelSans-Regular", "FunnelSans-SemiBold"
for _font in (DISPLAY, SANS, BOLD):
    pdfmetrics.registerFont(TTFont(_font, str(Path(__file__).parent / "assets" / "fonts" / f"{_font}.ttf")))
pdfmetrics.registerFontFamily(SANS, normal=SANS, bold=BOLD, italic=SANS, boldItalic=BOLD)

# The web app's colours: a dark header, then white paper.
INK = colors.HexColor("#111114")
INK_LINE = colors.HexColor("#2a2a31")
INK_WASH = colors.HexColor("#3a2214")
FG_ON_INK = colors.HexColor("#f2f0eb")
FG_2_ON_INK = colors.HexColor("#a3a19b")
TEXT = colors.HexColor("#1b1b1f")
MUTED = colors.HexColor("#6b6963")
RULE = colors.HexColor("#e4e1da")
FILL = colors.HexColor("#ece9e2")
WASH = colors.HexColor("#ffe9de")
ACCENT = colors.HexColor("#ff7a3d")
ACCENT_DEEP = colors.HexColor("#c2410c")
CAUTION = colors.HexColor("#c9a227")
CANDLE_UP = FG_ON_INK
CANDLE_DOWN = ACCENT
LEVEL_COLOR = {"caution": CAUTION, "warning": ACCENT, "critical": ACCENT_DEEP}

PAGE_W, PAGE_H = A4
MARGIN = 16 * mm
CONTENT_W = PAGE_W - 2 * MARGIN
PLOT_W = CONTENT_W - 13 * mm  # every chart shares this width, so a moment lines up down the page
MAX_CANDLES = 90
MAX_STRESS_ROWS = 10


def _style(name: str, font: str, size: float, leading: float, color: Any, **extra: Any) -> ParagraphStyle:
    return ParagraphStyle(name=name, fontName=font, fontSize=size, leading=leading, textColor=color, **extra)


TABLE_CELL = _style("TableCell", SANS, 8.5, 11.5, MUTED)
STYLES = {
    "title": _style("Title", DISPLAY, 27, 32, FG_ON_INK),
    "subtitle": _style("Subtitle", SANS, 9.5, 14, FG_2_ON_INK),
    "lede": _style("Lede", SANS, 10.5, 16, colors.HexColor("#d9d6cf"), rightIndent=24 * mm),
    "section": _style("Section", DISPLAY, 15, 19, TEXT, spaceBefore=20, spaceAfter=3),
    "intro": _style("Intro", SANS, 9, 13, MUTED, spaceAfter=8, rightIndent=30 * mm),
    "body": _style("Body", SANS, 9, 13.5, TEXT, spaceAfter=5, rightIndent=30 * mm),
    "small": _style("Small", SANS, 7.5, 10.5, MUTED, spaceBefore=5),
    "term": _style("Term", SANS, 8.5, 12, MUTED),
    "label": _style("Label", SANS, 7.5, 10, MUTED),
    "value": _style("Value", DISPLAY, 16, 21, TEXT),
}

AGENT_NAMES = {  # keyed by the agent type with separators removed
    "marketmaker": "Market makers", "hft": "High-frequency traders", "institutional": "Institutions",
    "retail": "Retail traders", "informed": "Informed traders", "noise": "Noise traders",
    "liquiditytrader": "Liquidity traders", "momentum": "Momentum traders",
    "meanreversion": "Mean-reversion traders", "sentiment": "Sentiment traders", "spoofing": "Spoofers",
}
METRIC_INFO = {
    "spread_mean": ("Average spread", "${:.4f}", "Average gap between the best buy and best sell price."),
    "spread_max": ("Widest spread", "${:.4f}", "The largest gap seen at any second."),
    "trade_rate_per_second_mean": ("Trades per second", "{:.2f}", "How often buyers and sellers were matched."),
    "cancel_to_trade_ratio": ("Cancels per trade", "{:.1f}", "Orders withdrawn for every trade. High is normal: bots keep re-quoting."),
    "depth_imbalance_mean": ("Average imbalance", "{:+.3f}", "Tilt of the book. Positive leaned to buyers, negative to sellers."),
    "signed_volume_abs_mean": ("Average net flow", "{:,.0f}", "Typical one-way aggressive trading over 10 seconds, in shares."),
    "volatility_mean": ("Volatility", "{:.1%}", "How much the price moved over the whole session, annualized."),
    "impact_bps_mean": ("Price move per second", "{:.2f} bps", "Average absolute price change from one second to the next."),
    "slippage_bps_mean": ("Average slippage", "{:.2f} bps", "How far fills landed from the price when the order was sent."),
}
GLOSSARY = [
    ("Bid and ask", "The best price someone will pay (bid) and the best price someone will sell at (ask)."),
    ("Spread", "Ask minus bid: the cost of trading immediately. 1 basis point (bp) is 0.01% of the price."),
    ("Depth", "Shares waiting in the book across the 10 best prices on each side. More depth means big orders move the price less."),
    ("Liquidity shock", "A moment when the spread reaches 2.5 times normal or depth falls to 40% of normal, for at least 3 seconds."),
    ("Stress score", "The model's probability, 0 to 1, that a liquidity shock starts within the next 60 seconds."),
    ("Warning levels", "Safe below 0.20, caution to 0.40, warning to 0.60, critical above."),
    ("Large level", "One visible price level far bigger than the rest of the book."),
    ("Imbalance", "Buy depth minus sell depth over the total: \u22121 is all sellers, +1 all buyers."),
    ("Aggressor", "The side that crossed the spread to trade at once. It pays the spread; the resting side earns it."),
    ("Profit and loss", "In dollars after fees, with open positions valued at the final price."),
    ("Fair value", "The hidden price the simulation is built around. Informed traders see it early, everyone else 30 seconds late."),
    ("Match rate", "Orders that traded at least once, as a share of all orders sent."),
]


# ── Formatting ─────────────────────────────────────────────────────────────


def _float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if isfinite(number) else default


def _signed(value: float, spec: str) -> str:
    """Format a number with a true minus, and no sign on anything that rounds to zero."""
    text = format(value, spec)
    if not any(digit in text for digit in "123456789"):
        text = text.lstrip("+-")
    return text.replace("-", "\u2212")


def _price(value: float) -> str:
    """Prices move in half cents; four-figure prices do not need the third decimal."""
    return f"{value:.3f}" if abs(value) < 1000 else f"{value:,.2f}"


def _axis(levels: list[float]) -> list[str]:
    """Price labels with as many decimals as the step between them needs, and at least two."""
    step = levels[1] - levels[0] if len(levels) > 1 else 1
    return [f"{level:,.{max(2, ceil(-log10(step) - 1e-6))}f}" for level in levels]


def _money(value: float) -> str:
    text = _signed(value, "+,.0f")
    return f"{text[0]}${text[1:]}" if text[0] in "+\u2212" else f"${text}"


def _label(value: Any) -> str:
    return str(value).replace("_", " ").capitalize()


def _count(number: int, noun: str) -> str:
    return f"{number:,} {noun}{'' if number == 1 else 's'}"


def _clock(seconds: Any, short: bool = False) -> str:
    """Session clock: the simulated session opens at 09:30:00."""
    total = 9 * 3600 + 30 * 60 + int(_float(seconds))
    clock = f"{total // 3600:02d}:{total % 3600 // 60:02d}"
    return clock if short else f"{clock}:{total % 60:02d}"


def _duration(seconds: Any) -> str:
    minutes, rest = divmod(int(_float(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    parts = [(hours, "h"), (minutes, "min"), (0 if hours else rest, "s")]
    return " ".join(f"{amount} {unit}" for amount, unit in parts if amount) or "0 s"


def _generated(value: Any) -> str:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return str(value or "")
    return f"{moment.day} {moment:%b %Y, %H:%M} {moment.tzname() or ''}".strip()


def _wrap_table_cell(value: Any) -> Any:
    if isinstance(value, str) and len(value) > 40:
        return Paragraph(escape(value), TABLE_CELL)
    return value


# ── Tables ─────────────────────────────────────────────────────────────────


def _table(rows: list[list[Any]], widths: list[float], right: tuple[int, ...] = ()) -> Table:
    """Quiet ruled table: muted header, hairlines between rows, the listed columns right-aligned."""
    table = Table([[_wrap_table_cell(v) for v in row] for row in rows], colWidths=widths, hAlign="LEFT")
    commands: list[tuple] = [
        ("FONT", (0, 0), (-1, -1), SANS, 9),
        ("FONT", (0, 0), (-1, 0), SANS, 7.5),
        ("TEXTCOLOR", (0, 0), (-1, -1), TEXT),
        ("TEXTCOLOR", (0, 0), (-1, 0), MUTED),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 4.2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LINEABOVE", (0, 1), (-1, -1), 0.5, RULE),
    ]
    commands += [("ALIGN", (column, 0), (column, -1), "RIGHT") for column in right]
    table.setStyle(TableStyle(commands))
    return table


def _figures(items: list[tuple[str, str, str, bool]]) -> Table:
    """One row of key figures: label, value, note. The last flag tints the value orange."""
    alert = ParagraphStyle(name="Alert", parent=STYLES["value"], textColor=ACCENT_DEEP)
    cells = [[Paragraph(escape(label), STYLES["label"]), Paragraph(escape(value), alert if hot else STYLES["value"]),
              Paragraph(escape(note), STYLES["label"])] for label, value, note, hot in items]
    table = Table([cells], colWidths=[CONTENT_W / len(items)] * len(items), hAlign="LEFT")
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
        ("LEFTPADDING", (0, 0), (0, 0), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 2),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("LINEBEFORE", (1, 0), (-1, -1), 0.5, RULE),
    ]))
    return table


def _pair(left: list[Any], right: list[Any]) -> Table:
    """Two equal columns."""
    table = Table([[left, right]], colWidths=[CONTENT_W / 2] * 2, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("LEFTPADDING", (1, 0), (1, 0), 5 * mm),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (0, 0), 5 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    return table


def _level(level: str) -> Drawing:
    """Warning level with its colour as a dot."""
    drawing = Drawing(24 * mm, 8)
    drawing.add(Circle(3, 4, 2.6, fillColor=LEVEL_COLOR.get(level, MUTED), strokeColor=None))
    _text(drawing, 10, 1, _label(level), TEXT, size=9)
    return drawing


def _pnl_bar(value: float, peak: float) -> Drawing:
    """Diverging bar: gains right of centre in ink, losses left in orange."""
    width, height = 52 * mm, 7
    drawing = Drawing(width, height)
    centre = width / 2
    length = abs(value) / peak * centre if peak else 0
    if length > 0.4:
        drawing.add(Rect(centre if value >= 0 else centre - length, 1, length, height - 2, fillColor=TEXT if value >= 0 else ACCENT, strokeColor=None))
    drawing.add(Line(centre, -4, centre, height + 4, strokeColor=RULE, strokeWidth=0.5))
    return drawing


# ── Charts ─────────────────────────────────────────────────────────────────


def _text(drawing: Drawing, x: float, y: float, text: str, color: Any = MUTED, anchor: str = "start", font: str = SANS, size: float = 7) -> None:
    drawing.add(String(x, y, text, fontName=font, fontSize=size, fillColor=color, textAnchor=anchor))


def _ticks(low: float, high: float, count: int = 5) -> list[float]:
    """Round axis values (steps of 1, 2 or 5) that fall inside the range."""
    if high <= low:
        return [low]
    rough = (high - low) / count
    scale = 10 ** floor(log10(rough))
    step = next(m * scale for m in (1, 2, 5, 10) if m * scale >= rough * 0.999)
    return [i * step for i in range(ceil(low / step - 1e-9), floor(high / step + 1e-9) + 1)]


def _time_axis(drawing: Drawing, x: Callable[[float], float], y: float, t0: float, t1: float, color: Any) -> None:
    opening = 9 * 3600 + 30 * 60
    step = next((s for s in (15, 30, 60, 120, 300, 600, 900, 1800, 3600) if (t1 - t0) / s <= 7), 7200)
    for clock in range(ceil((opening + t0) / step) * step, int(opening + t1) + 1, step):
        at = x(clock - opening)
        anchor = "start" if at < 12 else "end" if at > PLOT_W - 12 else "middle"
        _text(drawing, at, y, _clock(clock - opening, short=step >= 60), color, anchor)


def _span(path: list[dict[str, Any]]) -> tuple[float, float]:
    """Time range shared by every chart. Each record closes the second before it, hence the minus one."""
    return _float(path[0].get("timestamp")) - 1, _float(path[-1].get("timestamp"))


def _until(warning: dict[str, Any]) -> float:
    return _float(warning.get("until"), _float(warning.get("timestamp")))


def _peak(warning: dict[str, Any]) -> float:
    return _float(warning.get("peak_score"), _float(warning.get("stress_score")))


def _stress_windows(warnings: list[dict[str, Any]]) -> list[tuple[float, float]]:
    """Spans when the detector sat at warning or critical."""
    return [(_float(w.get("timestamp")) - 1, _until(w)) for w in warnings
            if w.get("detector") == "liquidity_stress" and w.get("warning_level") in ("warning", "critical")]


def _shade(drawing: Drawing, windows: list[tuple[float, float]], x: Callable[[float], float], y: float, height: float, color: Any) -> None:
    for start, end in windows:
        left, right = max(0.0, x(start)), min(PLOT_W, x(end))
        if right > 0 and left < PLOT_W:
            drawing.add(Rect(left, y, max(1.2, right - left), height, fillColor=color, strokeColor=None))


def _price_chart(path: list[dict[str, Any]], windows: list[tuple[float, float]] | None = None) -> Drawing:
    """Candles on the dark header, shaded while the stress detector was at warning or above."""
    height, bottom = 60 * mm, 14
    plot_h = height - bottom - 4
    drawing = Drawing(CONTENT_W, height)
    points = [(_float(p.get("timestamp")), float(p["price"])) for p in path if isinstance(p.get("price"), (int, float))]
    if len(points) < 2:
        _text(drawing, 0, height / 2, "No price path was recorded.", FG_2_ON_INK, size=9)
        return drawing

    t0, t1 = _span(path)
    interval = max(5, ceil((t1 - t0) / MAX_CANDLES / 5) * 5)
    candles: list[dict[str, float]] = []
    for timestamp, price in points:
        bucket = timestamp // interval * interval  # the same grouping as the site
        if candles and candles[-1]["time"] == bucket:
            candles[-1].update(high=max(candles[-1]["high"], price), low=min(candles[-1]["low"], price), close=price)
        else:
            candles.append({"time": bucket, "open": price, "high": price, "low": price, "close": price})

    # The bodies set the scale. A lone print through an empty book is cut at the edge and written out instead.
    body_low = min(min(c["open"], c["close"]) for c in candles)
    body_high = max(max(c["open"], c["close"]) for c in candles)
    room = max(body_high - body_low, 0.04) * 0.5
    lowest, highest = min(candles, key=lambda c: c["low"]), max(candles, key=lambda c: c["high"])
    low, high = max(lowest["low"], body_low - room), min(highest["high"], body_high + room)
    pad = max((high - low) * 0.08, 0.005)
    low, high = low - pad, high + pad

    def x(t: float) -> float:
        return (t - t0) / (t1 - t0) * PLOT_W

    def y(value: float) -> float:
        return bottom + (min(high, max(low, value)) - low) / (high - low) * plot_h

    _shade(drawing, windows or [], x, bottom, plot_h, INK_WASH)
    last = points[-1][1]
    levels = _ticks(low, high)
    for level, label in zip(levels, _axis(levels)):
        drawing.add(Line(0, y(level), PLOT_W, y(level), strokeColor=INK_LINE, strokeWidth=0.5))
        if abs(y(level) - y(last)) > 9:
            _text(drawing, PLOT_W + 6, y(level) - 2.4, label, FG_2_ON_INK)
    drawing.add(Line(0, y(last), PLOT_W, y(last), strokeColor=FG_2_ON_INK, strokeWidth=0.4, strokeDashArray=[1, 2]))

    body = min(7.0, PLOT_W * interval / (t1 - t0) * 0.62)
    for candle in candles:
        at = min(PLOT_W - body / 2, max(body / 2, x(candle["time"] + interval / 2)))
        color = CANDLE_UP if candle["close"] >= candle["open"] else CANDLE_DOWN
        base, top = y(min(candle["open"], candle["close"])), y(max(candle["open"], candle["close"]))
        drawing.add(Line(at, y(candle["low"]), at, y(candle["high"]), strokeColor=color, strokeWidth=0.6))
        drawing.add(Rect(at - body / 2, base, body, max(0.7, top - base), fillColor=color, strokeColor=None))
    for candle, value, edge, clipped in ((highest, highest["high"], bottom + plot_h - 7, highest["high"] > high),
                                         (lowest, lowest["low"], bottom + 3, lowest["low"] < low)):
        if clipped:
            at = x(candle["time"] + interval / 2)
            _text(drawing, at + (6 if at < PLOT_W * 0.7 else -6), edge, f"touched {_price(value)}", FG_ON_INK, "start" if at < PLOT_W * 0.7 else "end")

    drawing.add(Rect(PLOT_W + 2, y(last) - 6, CONTENT_W - PLOT_W - 2, 12, rx=2, ry=2, fillColor=FG_ON_INK, strokeColor=None))
    _text(drawing, PLOT_W + 6, y(last) - 2.4, _price(last), INK, font=BOLD)
    _time_axis(drawing, x, 2, t0, t1, FG_2_ON_INK)
    return drawing


def _series_chart(path: list[dict[str, Any]], value: Callable[[dict[str, Any]], float], windows: list[tuple[float, float]], *,
                  title: str, spec: str, worst: Callable[..., float], color: Any, fill: bool = False) -> Drawing:
    """A line over session time. The header says what was usual and how bad the worst second was."""
    height, bottom = 36 * mm, 13
    plot_h = height - bottom - 20
    drawing = Drawing(CONTENT_W, height)
    _text(drawing, 0, height - 9, title, TEXT, font=BOLD, size=9)
    series = [(_float(p.get("timestamp")), value(p)) for p in path]
    if len(series) < 2:
        _text(drawing, 0, height / 2, "Not enough data was recorded.", size=8)
        return drawing
    when, extreme = worst(series, key=lambda point: point[1])
    usual = median(v for _, v in series)
    _text(drawing, CONTENT_W, height - 9, f"usually {usual:{spec}}, {'peak' if worst is max else 'low'} {extreme:{spec}} at {_clock(when)}", anchor="end", size=7.5)

    size = ceil(len(series) / 480)  # one point per printed point, keeping each group's worst so spikes survive
    series = [worst(series[i:i + size], key=lambda point: point[1]) for i in range(0, len(series), size)]
    t0, t1 = _span(path)
    top = max(v for _, v in series) * 1.06 or 1.0

    def x(t: float) -> float:
        return (t - t0) / (t1 - t0) * PLOT_W

    def y(v: float) -> float:
        return bottom + v / top * plot_h

    coords = [c for t, v in series for c in (x(t), y(v))]
    if fill:
        drawing.add(Polygon([coords[0], bottom, *coords, coords[-2], bottom], fillColor=FILL, strokeColor=None))
    _shade(drawing, windows, x, bottom, plot_h, WASH)
    for level in _ticks(0, top, 3):
        drawing.add(Line(0, y(level), PLOT_W, y(level), strokeColor=RULE, strokeWidth=0.5))
        _text(drawing, PLOT_W + 6, y(level) - 2.4, f"{level:,.0f}" if top >= 5 else f"{level:.1f}")
    drawing.add(PolyLine(coords, strokeColor=color, strokeWidth=0.9, strokeLineJoin=1))
    _time_axis(drawing, x, 2, t0, t1, MUTED)
    return drawing


# ── Page furniture ─────────────────────────────────────────────────────────


def _make_canvas(subtitle: str) -> type:
    """Canvas that defers footers until the end, so every page can say "x of y"."""

    class NumberedCanvas(Canvas):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._saved: list[dict] = []

        def showPage(self) -> None:  # noqa: N802 (reportlab API)
            self._saved.append(dict(self.__dict__))
            self._startPage()

        def save(self) -> None:
            for state in self._saved:
                self.__dict__.update(state)
                self.setFont(DISPLAY, 8)
                self.setFillColor(TEXT)
                self.drawString(MARGIN, 9 * mm, "SENTINEL")
                self.setFont(SANS, 7.5)
                self.setFillColor(MUTED)
                self.drawString(MARGIN + 48, 9 * mm, subtitle)
                self.drawRightString(PAGE_W - MARGIN, 9 * mm, f"{self._pageNumber} of {len(self._saved)}")
                super().showPage()
            super().save()

    return NumberedCanvas


def _header(title: str, subtitle: str, lede: str, generated: str, chart: Drawing, caption: str) -> Table:
    """The dark, full-width top of page one."""
    size = min(27.0, 27 * CONTENT_W / pdfmetrics.stringWidth(title, DISPLAY, 27) * 0.99)  # always one line
    title_style = ParagraphStyle(name="TitleFit", parent=STYLES["title"], fontSize=size)
    wordmark = _style("Wordmark", DISPLAY, 11, 14, FG_ON_INK)
    right = _style("Right", SANS, 8, 14, FG_2_ON_INK, alignment=2)
    masthead = Table([[Paragraph("SENTINEL", wordmark), Paragraph(escape(generated), right)]], colWidths=[CONTENT_W / 2] * 2)
    labels = Table([[Paragraph("Price", _style("ChartTitle", BOLD, 9, 12, FG_ON_INK)), Paragraph(escape(caption), _style("Caption", SANS, 7.5, 12, FG_2_ON_INK, alignment=2))]],
                   colWidths=[CONTENT_W * 0.3, CONTENT_W * 0.7])
    for inner, drop in ((masthead, 3), (labels, 1.5)):  # the smaller right-hand text drops onto the same baseline
        inner.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                                   ("TOPPADDING", (1, 0), (1, 0), drop), ("BOTTOMPADDING", (0, 0), (-1, -1), 0), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    rows = [masthead, Paragraph(escape(title), title_style), Paragraph(escape(subtitle), STYLES["subtitle"]),
            Paragraph(lede, STYLES["lede"]), labels, chart]
    table = Table([[row] for row in rows], colWidths=[PAGE_W])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), INK),
        ("LEFTPADDING", (0, 0), (-1, -1), MARGIN),
        ("RIGHTPADDING", (0, 0), (-1, -1), MARGIN),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (0, 0), 12 * mm),
        ("TOPPADDING", (0, 1), (0, 1), 12 * mm),
        ("TOPPADDING", (0, 2), (0, 2), 3),
        ("TOPPADDING", (0, 3), (0, 3), 12),
        ("TOPPADDING", (0, 4), (0, 4), 18),
        ("TOPPADDING", (0, 5), (0, 5), 4),
        ("BOTTOMPADDING", (0, 5), (0, 5), 14),
    ]))
    return table


def _section(title: str, intro: str = "") -> list[Any]:
    return [Paragraph(escape(title), STYLES["section"])] + ([Paragraph(escape(intro), STYLES["intro"])] if intro else [])


# ── Report ─────────────────────────────────────────────────────────────────


def _on_nse_clock(report: dict[str, Any]) -> dict[str, Any]:
    """Restate a replayed day in session seconds: each step was one real minute from 09:15."""
    at = lambda value: _float(value) * 60 - 15 * 60  # the session clock counts from 09:30
    config = report["run_config"]
    warnings = [
        {**w, "timestamp": at(w.get("timestamp")), "until": at(w.get("until", w.get("timestamp"))) + 59,
         "peak_time": at(w.get("peak_time", w.get("timestamp")))}
        for w in report.get("warning_timeline") or []
    ]
    return {
        **report,
        "run_config": {**config, "elapsed_seconds": _float(config.get("elapsed_seconds")) * 60},
        "price_path": [{**p, "timestamp": at(p.get("timestamp"))} for p in report.get("price_path") or []],
        "warning_timeline": warnings,
    }


def _forecast_sentence(score: dict[str, Any]) -> str:
    due = int(_float(score.get("ranges")))
    if not due:
        return ""
    inside = int(_float(score.get("inside")))
    return (f" The NSE model's {int(_float(score.get('horizon_minutes')))}-minute price range held {inside} of {due} times "
            f"({inside / due:.0%}, aiming for 80%).")


def _since_the_open(path: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop the pre-open, when orders pile up and there is no spread yet."""
    opened = next((i for i, point in enumerate(path) if _float(point.get("spread")) > 0), 0)
    return path[opened:]


def build_simulation_pdf(report: dict[str, Any]) -> bytes:
    replay = report.get("run_config", {}).get("replay")
    if replay:
        report = _on_nse_clock(report)
    # The report typeface has no rupee sign.
    money = (lambda value: _money(value).replace("$", "Rs ")) if replay else _money
    currency = "rupees" if replay else "dollars"
    replayed = f"{replay['symbol']}, {(day := date.fromisoformat(replay['date'])).day} {day:%B %Y}" if replay else ""
    config = report.get("run_config", {})
    path = report.get("price_path", []) or []
    flow = report.get("order_flow", {})
    summary = flow.get("summary", {})
    metrics = report.get("validation_metrics", {})
    agent_metrics = report.get("agent_metrics", {})
    warnings = report.get("warning_timeline", []) or []
    trades = flow.get("trades", []) or []

    scenario = _label(config.get("scenario", "unknown"))
    seed = config.get("seed")
    seed_text = f"seed {seed}" if seed is not None else "random seed"
    elapsed = _duration(config.get("elapsed_seconds", 0))

    # Headline numbers.
    first = _float(path[0].get("price")) if path else _float(config.get("initial_price"))
    last = _float(path[-1].get("price"), first) if path else first
    change = (last - first) / first * 100 if first else 0.0

    def spread_bps(point: dict[str, Any]) -> float:
        price = _float(point.get("price"))
        return _float(point.get("spread")) / price * 1e4 if price else 0.0

    def depth(point: dict[str, Any]) -> float:
        return _float(point.get("depth"))

    usual_spread = median([s for s in map(spread_bps, path) if s > 0] or [0.0])  # 0 means no quote, not a tight one
    widest = max(map(spread_bps, path), default=0.0)
    depths = [depth(point) for point in _since_the_open(path)] or [0.0]
    usual_depth = median(depths)
    thinnest = min(depths) / usual_depth if usual_depth else 1.0
    stress = [w for w in warnings if w.get("detector") == "liquidity_stress"]
    large = [w for w in warnings if w.get("detector") == "visible_liquidity"]
    peak = max(stress, key=_peak, default=None)
    peak_level = str(peak.get("warning_level")) if peak else "safe"
    strained = peak_level in ("warning", "critical")
    windows = _stress_windows(warnings)

    if strained:
        verdict = f"Liquidity came under real strain, and the detector reached {peak_level}."
    elif peak:
        verdict = "Mostly orderly, with brief moments of caution."
    else:
        verdict = "A calm session. Liquidity held up throughout."
    book = "the visible book all but emptied" if thinnest < 0.02 else f"the book held {thinnest:.0%} of its usual depth"
    lede = (f"<font name='{BOLD}' color='#f2f0eb'>{escape(verdict)}</font> The price moved {_signed(change, '+.2f')}% over {elapsed} of {'replayed' if replay else 'simulated'} trading. "
            f"The spread was usually {usual_spread:.1f} bps and {widest:.1f} at its widest. At the thinnest moment {book}."
            + _forecast_sentence(report.get("nse_forecast") or {}))

    buffer = BytesIO()
    document = BaseDocTemplate(buffer, pagesize=A4, title=f"Sentinel session report: {scenario}", author="Sentinel", subject="Simulation session report")
    flush = {"leftPadding": 0, "rightPadding": 0, "topPadding": 0, "bottomPadding": 0}
    document.addPageTemplates([
        PageTemplate(id="first", frames=[Frame(0, 15 * mm, PAGE_W, PAGE_H - 15 * mm, **flush)]),
        PageTemplate(id="later", frames=[Frame(0, 15 * mm, PAGE_W, PAGE_H - 31 * mm, **flush)]),
    ])

    volatility = _float(metrics.get("volatility_mean"))
    story: list[Any] = [
        NextPageTemplate("later"),
        _header(replayed or f"{scenario}, {_label(config.get('preset', 'unknown')).lower()} population",
                ", ".join([*(["NSE price replay", f"{scenario.lower()} scenario"] if replay else []), _count(int(_float(config.get("agent_count"))), "bot"), seed_text, f"{str(config.get('latency_mode') or 'unknown').lower()} latency",
                           f"informed traders {'on' if config.get('informed_access') else 'off'}"]),
                lede, f"Session report, {_generated(report.get('generated_at'))}", _price_chart(path, windows),
                "shaded where liquidity stress reached warning" if windows else ""),
        Indenter(MARGIN, MARGIN),
        Spacer(1, 16),
        _figures([
            ("Price change", f"{_signed(change, '+.2f')}%", f"{_price(first)} to {_price(last)}", False),
            ("Widest spread", f"{widest:.1f} bps", f"usually {usual_spread:.1f}", usual_spread > 0 and widest > 2.5 * usual_spread),
            ("Thinnest book", f"{thinnest:.0%}", "of its usual depth", thinnest < 0.4),
            ("Peak stress", f"{_peak(peak):.2f}" if peak else "None", f"{peak_level} at {_clock(peak.get('peak_time', peak.get('timestamp')))}" if peak else "no warning raised", strained),
            ("Volatility", f"{volatility:.1%}" if volatility else "\u2014", "annualized", False),
            ("Trades", f"{len(trades):,}", f"{_float(summary.get('match_rate')):.0f}% match rate", False),
        ]),
        *_section("How easy it was to trade", "The spread is the cost of trading immediately, so lower is better. Depth is how many shares were waiting, so higher is better."),
        _series_chart(path, spread_bps, windows, title="Spread, basis points", spec=".1f", worst=max, color=ACCENT_DEEP),
        Spacer(1, 6),
        _series_chart(path, depth, windows, title="Visible depth, shares", spec=",.0f", worst=min, color=TEXT, fill=True),
        PageBreak(),
    ]

    # Who made money.
    grouped: dict[str, list[dict[str, Any]]] = {}
    for agent in agent_metrics.values():
        grouped.setdefault(str(agent.get("agent_type", "unknown")), []).append(agent)
    ranked = sorted(((name, len(group), *(sum(_float(a.get(key)) for a in group) for key in ("num_trades", "position", "total_pnl"))) for name, group in grouped.items()), key=lambda row: -row[4])
    biggest = max((abs(row[4]) for row in ranked), default=0)
    traders = _table(
        [["Trader", "Bots", "Trades", "Net position", "", "Profit and loss"]]
        + [[AGENT_NAMES.get(name.lower().replace("_", ""), _label(name)), bots, f"{count:,.0f}", _signed(position, "+,.0f"), _pnl_bar(pnl, biggest), money(pnl)] for name, bots, count, position, pnl in ranked],
        [43 * mm, 12 * mm, 18 * mm, 24 * mm, 57 * mm, 24 * mm], right=(1, 2, 3, 4, 5))
    traders.setStyle(TableStyle([("FONT", (5, 1), (5, -1), BOLD, 9)] + [("TEXTCOLOR", (5, i), (5, i), ACCENT_DEEP) for i, row in enumerate(ranked, start=1) if _money(row[4])[0] == "\u2212"]))
    story += _section("Who made and lost money", f"In {currency} after fees, with open positions valued at the final price.")
    story.append(traders if ranked else Paragraph("No bots were recorded.", STYLES["body"]))

    buy, sell = _float(summary.get("buy_volume")), _float(summary.get("sell_volume"))
    story += _section("From order to trade")
    story += [Spacer(1, 6), _figures([
        ("Orders sent", f"{_float(flow.get('submitted_orders')):,.0f}", f"{_float(config.get('agent_count')):,.0f} bots", False),
        ("Orders cancelled", f"{_float(flow.get('accepted_cancels')):,.0f}", "re-quoting is normal", False),
        ("Bought at market", f"{buy:,.0f}", "shares", False),
        ("Sold at market", f"{sell:,.0f}", "shares", False),
        ("Who pushed harder", ("Buyers" if buy > sell else "Sellers") if buy != sell else "Even", f"{max(buy, sell) / (buy + sell):.0%} of that volume" if buy + sell else "no such trades", False),
    ])]

    # What the detectors saw.
    column = CONTENT_W / 2 - 5 * mm
    shown = sorted(sorted(stress, key=lambda w: -_peak(w))[:MAX_STRESS_ROWS], key=lambda w: _float(w.get("timestamp")))
    heading = _style("Column", BOLD, 9, 13, TEXT, spaceAfter=2)
    left: list[Any] = [Paragraph("Liquidity stress", heading)]
    if shown:
        left.append(_table([["From", "Until", "Level", "Peak score"]] + [
            [_clock(w.get("timestamp")), _clock(_until(w)), _level(str(w.get("warning_level", ""))), f"{_peak(w):.2f}"] for w in shown],
            [column * 0.25, column * 0.25, column * 0.28, column * 0.22], right=(3,)))
        if len(stress) > len(shown):
            left.append(Paragraph(f"The {len(shown)} highest of {len(stress):,}. The JSON download has them all.", STYLES["small"]))
    else:
        left.append(Paragraph("The detector stayed at safe for the whole run.", TABLE_CELL))
    right: list[Any] = [Paragraph("Largest orders in the book", heading)]
    if large:
        top = sorted(large, key=lambda w: -_float(w.get("estimated_size")))[:5]
        right.append(_table([["Time", "Side", "Shares"]] + [[_clock(w.get("timestamp")), _label(w.get("side", "")), f"{_float(w.get('estimated_size')):,.0f}"] for w in top],
                         [column * 0.38, column * 0.32, column * 0.3], right=(2,)))
        if len(large) > len(top):
            right.append(Paragraph(f"The {len(top)} largest of {len(large):,} flagged.", STYLES["small"]))
    else:
        right.append(Paragraph("No outsized price level was flagged.", TABLE_CELL))
    story += _section("What the detectors saw", "Each stress row is one spell. A score near 1 means a shock looks almost certain within a minute.")
    story += [_pair(left, right), PageBreak()]

    # Measurements, terms and method.
    measures: list[list[Any]] = [["Measure", "Value", "What it means"]]
    for key, value in metrics.items():
        name, spec, meaning = METRIC_INFO.get(key, (_label(key), "{:.4f}", ""))
        number = _float(value, float("nan"))
        if replay:
            spec = spec.replace("$", "Rs ")
        measures.append([name, spec.format(number).replace("-", "\u2212") if isfinite(number) else "\u2014", Paragraph(escape(meaning), TABLE_CELL)])
    measured = _table(measures, [43 * mm, 26 * mm, CONTENT_W - 69 * mm], right=(1,))
    measured.setStyle(TableStyle([("LEFTPADDING", (2, 0), (2, -1), 8 * mm), ("FONT", (1, 1), (1, -1), BOLD, 9)]))
    story += _section("Measurements", "Taken from every recorded second. Use them to compare runs with other scenarios or seeds.")
    story.append(measured)
    terms = [[Paragraph(f"<font name='{BOLD}' color='#1b1b1f'>{escape(term)}</font><br/>{escape(meaning.replace('dollars', currency))}", ParagraphStyle(name="TermGap", parent=STYLES["term"], spaceAfter=8))] for term, meaning in GLOSSARY]
    half = ceil(len(terms) / 2)
    story += _section("Terms used in this report")
    story += [Spacer(1, 5), _pair([t for row in terms[:half] for t in row], [t for row in terms[half:] for t in row])]
    story += _section("How far to trust this")
    story.append(Paragraph(
        f"This is one simulated run, resting on {_count(len(path), 'recorded second')} and {_count(len(trades), 'trade')}. {'The price path is the real one; fills and profits' if replay else 'Prices, fills and profits'} come from Sentinel's simulator, "
        "not a real exchange, so nothing here is evidence of real-market profit or a forecast. A short run gives rough numbers: repeat it with other seeds before "
        "drawing conclusions. The same seed and settings reproduce a run exactly, and the JSON download holds the raw record.", STYLES["body"]))

    document.build(story, canvasmaker=_make_canvas(f"{scenario}, {seed_text}"))
    return buffer.getvalue()
