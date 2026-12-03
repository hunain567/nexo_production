"""Read an uploaded Excel file into plain grids of values, one per worksheet.

Kept free of Frappe so it can be tested on its own. Merged cells are filled with the value of their
top-left cell, so a style or color merged over several rows is read on every row it covers.
"""

import datetime
import io

MAX_ROWS = 5000
MAX_COLS = 200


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
	if isinstance(value, float) and value.is_integer():
		return int(value)
	if isinstance(value, str):
		value = value.replace("\xa0", " ").strip()
		return value or None
	return value


def read_workbook(content, file_name):
	"""Return [{"name": sheet name, "rows": [[value, ...], ...], "merged": n, "truncated": bool}]."""
	name = (file_name or "").lower()
	if name.endswith(".xlsx") or name.endswith(".xlsm"):
		return read_xlsx(content)
	if name.endswith(".xls"):
		return read_xls(content)
	raise ExcelReadError("Only .xlsx and .xls files can be imported.")


def read_xlsx(content):
	try:
		from openpyxl import load_workbook
	except ImportError:
		raise ExcelReadError("The openpyxl library is not installed.")
	try:
		wb = load_workbook(io.BytesIO(content), data_only=True)
	except Exception as e:
		raise ExcelReadError(f"The file could not be opened as an .xlsx workbook: {e}")

	sheets = []
	for ws in wb.worksheets:
		if ws.sheet_state != "visible":
			continue
		max_row = min(ws.max_row or 0, MAX_ROWS)
		max_col = min(ws.max_column or 0, MAX_COLS)
		rows = [[None] * max_col for _ in range(max_row)]
		for r, values in enumerate(ws.iter_rows(min_row=1, max_row=max_row, max_col=max_col, values_only=True)):
			for c, value in enumerate(values):
				rows[r][c] = clean_value(value)

		merged = 0
		for rng in ws.merged_cells.ranges:
			merged += 1
			top = rows[rng.min_row - 1][rng.min_col - 1] if rng.min_row <= max_row and rng.min_col <= max_col else None
			for r in range(rng.min_row - 1, min(rng.max_row, max_row)):
				for c in range(rng.min_col - 1, min(rng.max_col, max_col)):
					rows[r][c] = top
		sheets.append(
			{
				"name": ws.title,
				"rows": trim(rows),
				"merged": merged,
				"truncated": (ws.max_row or 0) > MAX_ROWS or (ws.max_column or 0) > MAX_COLS,
			}
		)
	return sheets


def read_xls(content):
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
		if getattr(sh, "visibility", 0):
			continue
		max_row = min(sh.nrows, MAX_ROWS)
		max_col = min(sh.ncols, MAX_COLS)
		rows = [[None] * max_col for _ in range(max_row)]
		for r in range(max_row):
			for c in range(max_col):
				cell = sh.cell(r, c)
				value = cell.value
				if cell.ctype == xlrd.XL_CELL_EMPTY or cell.ctype == xlrd.XL_CELL_BLANK:
					value = None
				elif cell.ctype == xlrd.XL_CELL_DATE:
					try:
						value = xlrd.xldate_as_datetime(value, book.datemode)
					except Exception:
						pass
				elif cell.ctype == xlrd.XL_CELL_ERROR:
					value = None
				rows[r][c] = clean_value(value)

		merged = 0
		for rlo, rhi, clo, chi in getattr(sh, "merged_cells", []) or []:
			merged += 1
			top = rows[rlo][clo] if rlo < max_row and clo < max_col else None
			for r in range(rlo, min(rhi, max_row)):
				for c in range(clo, min(chi, max_col)):
					rows[r][c] = top
		sheets.append(
			{"name": sh.name, "rows": trim(rows), "merged": merged, "truncated": sh.nrows > MAX_ROWS or sh.ncols > MAX_COLS}
		)
	return sheets


def trim(rows):
	"""Drop empty rows at the end and empty columns on the right."""
	while rows and all(v is None for v in rows[-1]):
		rows.pop()
	width = 0
	for row in rows:
		for c in range(len(row) - 1, -1, -1):
			if row[c] is not None:
				width = max(width, c + 1)
				break
	return [row[:width] for row in rows]
