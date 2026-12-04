"""Read an uploaded Excel file into plain grids of values, one per worksheet, with what Excel knows about
the cells that the values alone do not show.

Kept free of Frappe so it can be tested on its own.

Each sheet is returned as a dict:
  name                    sheet name
  rows                    [[value, ...], ...] zero-based; empty rows at the end and empty columns on the
                          right are dropped
  hidden                  True for a sheet hidden in Excel (it is returned, so the import can show it)
  merged                  number of merged ranges
  merges                  [(first row, first column, last row, last column)] zero-based, inclusive
  hidden_rows             zero-based rows hidden in Excel
  row_states              {row: "hidden" | "filtered" | "collapsed"} for each hidden row: hidden by hand,
                          hidden by a filter, or inside a collapsed group
  hidden_columns          zero-based columns hidden in Excel
  formulas                {cell: formula} of every formula cell, e.g. {"F2": "=SUM(C2:E2)"}
  formulas_without_value  cells whose formula has no result saved in the file (their value reads as empty)
  truncated               True when the sheet has more rows or columns than the reading limit; the rows
                          past the limit are not in "rows"
  row_limit, column_limit the limits used

Merged cells: text (and dates) in a merged range is read on every cell the range covers, so a style,
color or size label merged over several rows or columns is read on each. A number is read only on the
range's first cell, so a quantity merged over two rows is counted once.

Large sheets are read as a stream (openpyxl read-only mode), whatever size the file says its sheets are.
"""

import datetime
import io

# The most rows and columns read from one sheet. A sheet with data past them is marked "truncated";
# the import must not treat such a sheet as read in full. Both can be passed to read_workbook.
MAX_ROWS = 200_000
MAX_COLS = 500


class ExcelReadError(Exception):
	pass


def column_letter(index):
	"""0 -> A, 25 -> Z, 26 -> AA."""
	text = ""
	index += 1
	while index:
		index, rem = divmod(index - 1, 26)
		text = chr(65 + rem) + text
	return text


def cell_ref(row, col):
	"""Excel reference of a zero-based row and column, e.g. (0, 0) -> A1."""
	return f"{column_letter(col)}{row + 1}"


def clean_value(value):
	if value is None:
		return None
	if isinstance(value, datetime.datetime):
		return value.date().isoformat() if value.time() == datetime.time() else value.isoformat(sep=" ")
	if isinstance(value, datetime.date):
		return value.isoformat()
	if isinstance(value, datetime.time):
		return value.isoformat()
	if isinstance(value, float) and value.is_integer():
		return int(value)
	if isinstance(value, str):
		value = value.replace("\xa0", " ").strip()
		return value or None
	return value


def read_workbook(content, file_name, max_rows=None, max_cols=None):
	"""Every worksheet of the file, visible or hidden, as described at the top of this module."""
	max_rows = max_rows or MAX_ROWS
	max_cols = max_cols or MAX_COLS
	name = (file_name or "").lower()
	if name.endswith(".xlsx") or name.endswith(".xlsm"):
		return read_xlsx(content, max_rows, max_cols)
	if name.endswith(".xls"):
		return read_xls(content, max_rows, max_cols)
	raise ExcelReadError("Only .xlsx and .xls files can be imported.")


# ---------------------------------------------------------------------------------------------- .xlsx


def read_xlsx(content, max_rows=MAX_ROWS, max_cols=MAX_COLS):
	try:
		from openpyxl import load_workbook
	except ImportError:
		raise ExcelReadError("The openpyxl library is not installed.")
	try:
		wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
	except Exception as e:
		raise ExcelReadError(f"The file could not be opened as an .xlsx workbook: {e}")

	sheets = []
	try:
		for ws in wb.worksheets:
			if not hasattr(ws, "_worksheet_path"):
				continue  # a chart sheet: no cells
			try:
				sheets.append(read_xlsx_sheet(wb, ws, max_rows, max_cols))
			except ExcelReadError:
				raise
			except Exception as e:
				raise ExcelReadError(f"Sheet {ws.title} could not be read: {e}")
	finally:
		wb.close()
	return sheets


def sheet_parser_class():
	"""openpyxl's own sheet parser, also keeping each formula and whether its result is saved.
	With data_only the parser reads the saved result and drops the formula; this keeps both."""
	from openpyxl.worksheet._reader import FORMULA_TAG, WorkSheetParser

	class SheetParser(WorkSheetParser):
		def __init__(self, *args, **kwargs):
			super().__init__(*args, **kwargs)
			self.formulas = {}
			self.formulas_without_value = []

		def parse_cell(self, element):
			cell = super().parse_cell(element)
			formula = element.find(FORMULA_TAG)
			if formula is not None:
				ref = element.get("r") or cell_ref(cell["row"] - 1, cell["column"] - 1)
				text = formula.text
				if text is None:
					# Part of a shared or array formula: its text is on the range's first cell.
					text = f"(shared formula {formula.get('si')})" if formula.get("t") == "shared" else "(formula)"
				self.formulas[ref] = "=" + text if not text.startswith("(") else text
				if cell["value"] is None or cell["value"] == "":
					self.formulas_without_value.append(ref)
			return cell

	return SheetParser


def read_xlsx_sheet(wb, ws, max_rows, max_cols):
	parser_class = sheet_parser_class()
	values = {}
	last_row = 0
	truncated = False
	with ws._get_source() as source:
		parser = parser_class(
			source,
			ws._shared_strings,
			data_only=True,
			epoch=wb.epoch,
			date_formats=wb._date_formats,
			timedelta_formats=wb._timedelta_formats,
		)
		# Every row in the file is read, whatever size the file's <dimension> says the sheet is.
		for index, cells in parser.parse():
			row = {}
			for cell in cells:
				value = clean_value(cell["value"])
				if value is None:
					continue
				if cell["column"] > max_cols or index > max_rows:
					truncated = True
					continue
				row[cell["column"] - 1] = value
			if row:
				values[index - 1] = row
				last_row = max(last_row, index)

	rows = []
	for r in range(min(last_row, max_rows)):
		row = values.get(r)
		if not row:
			rows.append([])
			continue
		line = [None] * (max(row) + 1)
		for c, value in row.items():
			line[c] = value
		rows.append(line)

	merges = []
	for rng in getattr(getattr(parser, "merged_cells", None), "mergeCell", None) or []:
		bounds = range_bounds(rng.ref)
		if bounds:
			merges.append(bounds)
	fill_merges(rows, merges, max_rows, max_cols)

	filter_rows = None
	auto_filter = getattr(parser, "auto_filter", None)
	if auto_filter is not None and getattr(auto_filter, "ref", None):
		bounds = range_bounds(auto_filter.ref)
		if bounds:
			filter_rows = (bounds[0], bounds[2])
	row_states = {}
	for key, attrs in parser.row_dimensions.items():
		if str(attrs.get("hidden", "")).lower() not in ("1", "true"):
			continue
		r = int(key) - 1
		if filter_rows and filter_rows[0] < r <= filter_rows[1]:
			row_states[r] = "filtered"
		elif int(float(attrs.get("outlineLevel") or 0)) > 0:
			row_states[r] = "collapsed"
		else:
			row_states[r] = "hidden"
	hidden_columns = set()
	for attrs in parser.column_dimensions.values():
		if str(attrs.get("hidden", "")).lower() not in ("1", "true"):
			continue
		first = int(attrs.get("min") or 0)
		last = int(attrs.get("max") or first)
		# A hidden range can run to the last column of the sheet; only the columns read matter.
		for c in range(first - 1, min(last, max_cols)):
			hidden_columns.add(c)

	return finish_sheet(
		ws.title,
		rows,
		hidden=ws.sheet_state != "visible",
		merges=merges,
		row_states=row_states,
		hidden_columns=hidden_columns,
		formulas=parser.formulas,
		formulas_without_value=parser.formulas_without_value,
		truncated=truncated,
		max_rows=max_rows,
		max_cols=max_cols,
	)


def range_bounds(ref):
	"""'C2:E4' -> (1, 2, 3, 4); 'C2' -> (1, 2, 1, 2). None when the reference can't be read."""
	from openpyxl.utils.cell import range_boundaries

	try:
		min_col, min_row, max_col, max_row = range_boundaries(str(ref))
	except Exception:
		return None
	if None in (min_col, min_row, max_col, max_row):
		return None
	return (min_row - 1, min_col - 1, max_row - 1, max_col - 1)


# ---------------------------------------------------------------------------------------------- .xls


def read_xls(content, max_rows=MAX_ROWS, max_cols=MAX_COLS):
	try:
		import xlrd
	except ImportError:
		raise ExcelReadError("The xlrd library is not installed, so .xls files can't be read. Save the file as .xlsx.")
	try:
		book = xlrd.open_workbook(file_contents=content, formatting_info=True)
	except NotImplementedError:
		book = xlrd.open_workbook(file_contents=content)
	except Exception as e:
		raise ExcelReadError(f"The file could not be opened as an .xls workbook: {e}")

	sheets = []
	for sh in book.sheets():
		n_rows = min(sh.nrows, max_rows)
		n_cols = min(sh.ncols, max_cols)
		truncated = False
		rows = []
		for r in range(sh.nrows):
			line = []
			for c in range(sh.ncols):
				cell = sh.cell(r, c)
				value = cell.value
				if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
					value = None
				elif cell.ctype == xlrd.XL_CELL_DATE:
					try:
						value = xlrd.xldate_as_datetime(value, book.datemode)
					except Exception:
						pass
				elif cell.ctype == xlrd.XL_CELL_ERROR:
					value = xlrd.error_text_from_code.get(value, "#ERROR")
				value = clean_value(value)
				if value is not None and (r >= n_rows or c >= n_cols):
					truncated = True
					continue
				if c < n_cols:
					line.append(value)
			if r < n_rows:
				rows.append(line)

		merges = [(rlo, clo, rhi - 1, chi - 1) for rlo, rhi, clo, chi in (getattr(sh, "merged_cells", None) or [])]
		fill_merges(rows, merges, max_rows, max_cols)
		row_states = {}
		for r, info in (getattr(sh, "rowinfo_map", None) or {}).items():
			if getattr(info, "hidden", 0):
				row_states[r] = "collapsed" if getattr(info, "outline_level", 0) else "hidden"
		hidden_columns = {c for c, info in (getattr(sh, "colinfo_map", None) or {}).items() if getattr(info, "hidden", 0)}
		sheets.append(
			finish_sheet(
				sh.name,
				rows,
				hidden=bool(getattr(sh, "visibility", 0)),
				merges=merges,
				row_states=row_states,
				hidden_columns=hidden_columns,
				formulas={},  # .xls always keeps the result of a formula; xlrd does not give the formula
				formulas_without_value=[],
				truncated=truncated,
				max_rows=max_rows,
				max_cols=max_cols,
			)
		)
	return sheets


# ---------------------------------------------------------------------------------------------- both


def fill_merges(rows, merges, max_rows, max_cols):
	"""Text in a merged range goes on every cell of the range; a number stays on its first cell only."""
	for r0, c0, r1, c1 in merges:
		if r0 >= len(rows) or c0 >= max_cols:
			continue
		top = rows[r0][c0] if c0 < len(rows[r0]) else None
		if top is None or isinstance(top, (int, float)) and not isinstance(top, bool):
			continue
		while len(rows) < min(r1 + 1, max_rows):
			rows.append([])  # the range runs past the last filled row
		for r in range(r0, min(r1 + 1, len(rows), max_rows)):
			row = rows[r]
			last = min(c1, max_cols - 1)
			if len(row) <= last:
				row.extend([None] * (last + 1 - len(row)))
			for c in range(c0, last + 1):
				row[c] = top


def finish_sheet(name, rows, hidden, merges, row_states, hidden_columns, formulas, formulas_without_value, truncated, max_rows, max_cols):
	rows = trim(rows)
	width = max((len(r) for r in rows), default=0)
	row_states = {r: state for r, state in row_states.items() if r < len(rows)}
	return {
		"name": name,
		"rows": rows,
		"hidden": hidden,
		"merged": len(merges),
		"merges": merges,
		"hidden_rows": sorted(row_states),
		"row_states": row_states,
		"hidden_columns": sorted(c for c in hidden_columns if c < width),
		"formulas": formulas,
		"formulas_without_value": formulas_without_value,
		"truncated": truncated,
		"row_limit": max_rows,
		"column_limit": max_cols,
	}


def trim(rows):
	"""Drop empty rows at the end and empty columns on the right; every row gets the same width."""
	while rows and all(v is None for v in rows[-1]):
		rows.pop()
	width = 0
	for row in rows:
		for c in range(len(row) - 1, -1, -1):
			if row[c] is not None:
				width = max(width, c + 1)
				break
	return [row[:width] + [None] * (width - len(row)) if len(row) < width else row[:width] for row in rows]
