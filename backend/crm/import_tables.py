"""Bounded value extraction; never evaluate formulas or follow external links."""
import csv
import io
from datetime import date, datetime
from zipfile import ZipFile
from rest_framework.exceptions import ValidationError

MAX_ROWS = 10000
MAX_COLUMNS = 250
MAX_BYTES = 10 * 1024 * 1024
MAX_EXPANDED_BYTES = 64 * 1024 * 1024
MAX_SCAN_ROWS = 20000
MAX_CELLS = 1000000


def workbook_bytes(data):
    with ZipFile(io.BytesIO(data)) as archive:
        if len(archive.infolist()) > 300 or sum(i.file_size for i in archive.infolist()) > MAX_EXPANDED_BYTES:
            raise ValidationError('Workbook exceeds the 64 MB expanded-size limit.')


def cell_text(value):
    if value is None:
        return ''
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value).strip()


def measured(sheet):
    """Some writers (including streaming exports) omit the worksheet size; measure it so the scan limits still apply."""
    if sheet.max_row is None or sheet.max_column is None:
        sheet.calculate_dimension(force=True)
    return sheet


def normalize_table(rows, header_row):
    headers = [cell_text(v) for v in rows[0]] if rows else []
    populated = [i for i, h in enumerate(headers) if h]
    if not populated:
        raise ValidationError('Choose a header row containing column names.')
    first, last = min(populated), max(populated) + 1
    headers = headers[first:last]
    if len(headers) > MAX_COLUMNS or not all(headers) or len(set(headers)) != len(headers) or any(len(h) > 200 or '\x00' in h for h in headers):
        raise ValidationError('Use at most 250 uniquely named columns. Blank columns inside the table need headers.')
    values = []
    for number, row in enumerate(rows[1:], header_row + 1):
        row = [cell_text(v) for v in row]
        if not any(row):
            continue
        if any(row[:first]) or any(row[last:]):
            raise ValidationError(f'Row {number} has data outside the named columns. Give those columns headers.')
        row = row[first:last]
        if any(len(v) > 10000 or '\x00' in v for v in row):
            raise ValidationError(f'Row {number} contains a null character or a cell longer than 10,000 characters.')
        values.append(row + [''] * (len(headers) - len(row)))
        if len(values) > MAX_ROWS or len(values) * len(headers) > MAX_CELLS:
            raise ValidationError('Use at most 10,000 data rows and 1,000,000 populated-table cells per worksheet.')
    if not values:
        raise ValidationError('This table has no data rows.')
    return headers, values


def read_table(data, suffix, worksheet='', header_row=1, formula_mode='reject'):
    if not 1 <= header_row <= 100:
        raise ValidationError('Choose a header row from 1 to 100.')
    if suffix in {'.csv', '.tsv'}:
        text = data.decode('utf-8-sig')
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=',;\t')
        except csv.Error:
            dialect = csv.excel
        rows = []
        for number, row in enumerate(csv.reader(io.StringIO(text), dialect), 1):
            if number > MAX_SCAN_ROWS:
                raise ValidationError('The source exceeds the 20,000-row scan limit; remove excess blank/template rows.')
            if len(row) > MAX_COLUMNS:
                raise ValidationError('Use at most 250 columns.')
            if number >= header_row:
                rows.append(row)
        return normalize_table(rows, header_row)
    if suffix != '.xlsx':
        raise ValidationError('Use CSV, TSV or XLSX. Older XLS files are not supported.')
    workbook_bytes(data)
    from openpyxl import load_workbook
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=formula_mode == 'cached', keep_links=False)
    try:
        if not worksheet and len(workbook.sheetnames) != 1:
            raise ValidationError('Enter a worksheet name for a multi-sheet workbook.')
        if worksheet and worksheet not in workbook.sheetnames:
            raise ValidationError('Worksheet not found. Available: ' + ', '.join(workbook.sheetnames))
        sheet = measured(workbook[worksheet] if worksheet else workbook.active)
        if not sheet.max_row or not sheet.max_column or sheet.max_row > MAX_SCAN_ROWS or sheet.max_column > MAX_COLUMNS:
            raise ValidationError('The worksheet exceeds the 20,000-row scan or 250-column limit; remove excess formatting.')
        if (sheet.max_row - header_row + 1) * sheet.max_column > MAX_CELLS:
            raise ValidationError('The selected worksheet exceeds the 1,000,000-cell scan limit.')
        rows = []
        for row in sheet.iter_rows(min_row=header_row):
            if formula_mode != 'cached' and any(c.data_type == 'f' for c in row):
                raise ValidationError('Formula cells found. Select saved formula values to import the last Excel-calculated results.')
            rows.append([c.value for c in row])
        return normalize_table(rows, header_row)
    finally:
        workbook.close()
