"""Fix the visible defects a finished sheet must never ship with.

Three deterministic repairs, each checked against live Excel:

* columns too narrow for their numbers ("########") or labels (clipped);
* charts covering cells or other floating objects;
* chart axes that show the Windows currency (e.g. "RF") for a "$" format.

Columns are only ever widened, and a chart is only moved when it collides.
"""

from __future__ import annotations

import re

from skills.excel_shared import get_active_workbook

MAX_ROWS = 2000
MAX_COLUMNS = 60
MAX_WIDTH = 50
# Longer text is a sentence or a title that is meant to spill to the right.
MAX_LABEL = 40
GAP = 18.0

_XL_GENERAL = 1
_XL_LEFT = -4131
_BARE_DOLLAR = re.compile(r'(\[[^\]]*\])|"\$"|\\\$|\$')


def us_dollar_format(number_format: str) -> str:
    """Pin "$" to US dollars; charts otherwise draw the local currency."""
    return _BARE_DOLLAR.sub(lambda m: m.group(1) or "[$$-409]", number_format)


def _grid(sheet):
    used = sheet.used_range
    rows = min(used.shape[0], MAX_ROWS)
    cols = min(used.shape[1], MAX_COLUMNS)
    values = sheet.range((used.row, used.column), (used.row + rows - 1, used.column + cols - 1)).options(ndim=2).value
    return used.row, used.column, values


def _filled(value) -> bool:
    return value not in (None, "")


def _runs(numbers):
    """[1,2,3,7,8] -> [(1,3), (7,8)]"""
    runs = []
    for number in numbers:
        if runs and number == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], number)
        else:
            runs.append((number, number))
    return runs


def _needs_fit(sheet, row, col, line, index) -> bool:
    value = line[index]
    if not _filled(value):
        return False
    if not isinstance(value, str):
        return True
    if len(value) > MAX_LABEL:
        return False
    if (index + 1 < len(line) and _filled(line[index + 1])) or (index and _filled(line[index - 1])):
        return True
    return sheet.range((row, col)).api.HorizontalAlignment not in (_XL_GENERAL, _XL_LEFT)


def _widen_columns(sheet) -> list[str]:
    first_row, first_col, values = _grid(sheet)
    widened = []
    for index in range(len(values[0])):
        col = first_col + index
        candidates = [first_row + r for r, line in enumerate(values)
                      if _needs_fit(sheet, first_row + r, col, line, index)]
        if not candidates:
            continue
        column = sheet.range((1, col))
        before = column.column_width
        if not before:  # hidden on purpose
            continue
        needed = before
        for start, end in _runs(candidates):
            block = sheet.range((start, col), (end, col))
            if block.api.WrapText is True:
                continue
            block.api.Columns.AutoFit()
            needed = max(needed, column.column_width + 1)
        needed = max(before, min(needed, MAX_WIDTH))
        column.column_width = needed
        if needed > before:
            widened.append(column.address.split("$")[1])
    return widened


def _box(item):
    left, top = float(item.Left), float(item.Top)
    return (left, top, left + float(item.Width), top + float(item.Height))


def _hits(a, b) -> bool:
    return a[0] < b[2] - 0.5 and a[2] > b[0] + 0.5 and a[1] < b[3] - 0.5 and a[3] > b[1] + 0.5


def cell_boxes(sheet) -> list[tuple]:
    """Screen rectangles of the filled cells, one per run in each row."""
    first_row, first_col, values = _grid(sheet)
    boxes = []
    for r, line in enumerate(values):
        for start, end in _runs([c for c, value in enumerate(line) if _filled(value)]):
            rng = sheet.range((first_row + r, first_col + start), (first_row + r, first_col + end))
            boxes.append(_box(rng.api))
    return boxes


def free_position(size, wanted, obstacles) -> tuple[float, float]:
    """The wanted spot if clear, else beside the content, sliding down past collisions."""
    width, height = size

    def clash(left, top):
        box = (left, top, left + width, top + height)
        return next((o for o in obstacles if _hits(box, o)), None)

    if clash(*wanted) is None:
        return wanted
    left, top = max(o[2] for o in obstacles) + GAP, wanted[1]
    # Prefer the nearest clear column of space to the right of what it hits.
    for edge in sorted({o[2] + GAP for o in obstacles}):
        if edge >= wanted[0] and clash(edge, top) is None:
            return edge, top
    while (hit := clash(left, top)) is not None:
        top = hit[3] + GAP
    return left, top


def _place_charts(sheet) -> list[str]:
    shapes = sheet.api.Shapes
    items = [shapes.Item(i) for i in range(1, int(shapes.Count) + 1)]
    items = [s for s in items if s.Visible and not str(s.Name).lower().startswith("comment ")]
    charts = [s for s in items if s.HasChart]
    if not charts:
        return []
    obstacles = cell_boxes(sheet) + [_box(s) for s in items if not s.HasChart]
    moved = []
    for chart in sorted(charts, key=lambda s: (s.Top, s.Left)):
        box = _box(chart)
        size = (box[2] - box[0], box[3] - box[1])
        left, top = free_position(size, (box[0], box[1]), obstacles)
        if (left, top) != (box[0], box[1]):
            chart.Left, chart.Top = left, top
            moved.append(str(chart.Name))
        obstacles.append((left, top, left + size[0], top + size[1]))
    return moved


def _fix_axis_currency(sheet) -> list[str]:
    fixed = []
    charts = sheet.api.ChartObjects()
    for index in range(1, int(charts.Count) + 1):
        item = charts.Item(index)
        for axis_type in (1, 2):
            try:
                labels = item.Chart.Axes(axis_type).TickLabels
                current = str(labels.NumberFormat)
                wanted = us_dollar_format(current)
                if wanted != current:
                    labels.NumberFormat = wanted
                    fixed.append(str(item.Name))
            except Exception:
                continue  # pie charts have no axes
    return fixed


def _hash_cells(sheet) -> list[str]:
    """Numbers that still display as ######## after widening."""
    first_row, first_col, values = _grid(sheet)
    found = []
    for r, line in enumerate(values):
        for c, value in enumerate(line):
            if not _filled(value) or isinstance(value, (str, bool)):
                continue
            cell = sheet.range((first_row + r, first_col + c))
            text = str(cell.api.Text)
            if text and set(text) == {"#"}:
                found.append(cell.address.replace("$", ""))
                break  # one example per row is enough
        if len(found) >= 10:
            break
    return found


def run(sheet_names: list[str] | None = None) -> dict:
    wb = get_active_workbook()
    reports, problems = [], []
    for sheet in wb.sheets:
        if sheet_names and sheet.name not in sheet_names:
            continue
        try:
            if not sheet.api.Visible == -1 or sheet.api.ProtectContents:
                continue
            report = {"sheet": sheet.name, "widened": _widen_columns(sheet),
                      "charts_moved": _place_charts(sheet), "axes_fixed": _fix_axis_currency(sheet)}
            hashes = _hash_cells(sheet)
            if hashes:
                problems.append(f"{sheet.name}: cells still show ######## ({', '.join(hashes)})")
            reports.append(report)
        except Exception as exc:
            problems.append(f"{sheet.name}: layout could not be checked ({exc})")
    wb.save()
    return {
        "status": "layout_polished" if not problems else "layout_problems_remain",
        "verified": not problems,
        "sheets": reports,
        "problems": problems,
        "verification_note": "Re-read the sheets: no ######## cells remain." if not problems
        else "; ".join(problems),
    }
