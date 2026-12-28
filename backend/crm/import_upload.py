"""One upload box: recognise the Commercial Workbook or a single table, its sheet, header row and record type.

Every guess is shown on the review screen and can be changed before anything is saved.
"""
import csv
import hashlib
import io
from pathlib import Path
from zipfile import BadZipFile
from xml.etree.ElementTree import ParseError
from defusedxml.common import DefusedXmlException
from django.db import IntegrityError
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView
from .feature_services import require_object
from .importing import ImportPermission, summary
from .import_tables import MAX_BYTES, MAX_SCAN_ROWS, workbook_bytes, read_table
from .legacy_imports import FIELDS, suggest_mapping
from .models import ImportBatch
from .workbook_import import TABLES, create_workbook_batch

HEADER_SCAN = 20
READ_ERRORS = (UnicodeError, csv.Error, BadZipFile, ValueError, KeyError, OSError, ParseError, DefusedXmlException, EOFError, RuntimeError)


def find_header_row(rows):
    """The first row with the most distinct, non-numeric text cells; title rows above a table have fewer."""
    best, best_row = 0, 1
    for number, row in enumerate(rows[:HEADER_SCAN], 1):
        texts = [str(v).strip() for v in row if isinstance(v, str) and v.strip()]
        texts = [t for t in texts if not t.replace('.', '').replace(',', '').replace('-', '').isdigit()]
        if len(texts) > best and len(set(texts)) == len(texts):
            best, best_row = len(texts), number
    return best_row


def detect_entity(headers):
    activity, contact = suggest_mapping('activities', headers), suggest_mapping('contacts', headers)
    if {'organization', 'occurred_at', 'activity_type'} <= set(activity):
        return 'activities'
    if {'organization', 'name'} <= set(contact) and {'email', 'job_title', 'phone'} & set(contact):
        return 'contacts'
    return 'organizations'


def remembered_mapping(entity, headers):
    """Reuse the mapping confirmed for the last committed upload with exactly these columns."""
    prior = ImportBatch.objects.filter(entity=entity, status='committed', headers=headers).order_by('-committed_at').values_list('mapping', flat=True).first()
    columns = (prior or {}).get('columns') or {}
    if columns and set(columns) <= set(FIELDS[entity]) and all(c in headers for value in columns.values() for c in value):
        return columns
    return None


def scan(data, suffix, worksheet):
    """Return (sheets with data, chosen sheet, first rows of the chosen sheet)."""
    if suffix in {'.csv', '.tsv'}:
        text = data.decode('utf-8-sig')
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=',;\t')
        except csv.Error:
            dialect = csv.excel
        rows = []
        for row in csv.reader(io.StringIO(text), dialect):
            rows.append(row)
            if len(rows) >= HEADER_SCAN:
                break
        return [], '', rows
    if suffix != '.xlsx':
        raise ValidationError('Use CSV, TSV or XLSX. Older XLS files are not supported.')
    workbook_bytes(data)
    from openpyxl import load_workbook
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    try:
        names = book.sheetnames
        if all(name in names for name in TABLES) and not worksheet:
            return names, None, []
        sheets = [n for n in names if book[n].max_row is None or (1 < book[n].max_row <= MAX_SCAN_ROWS)] or names
        if worksheet and worksheet not in names:
            raise ValidationError('Worksheet not found. Available: ' + ', '.join(names))
        chosen = worksheet or (sheets[0] if len(sheets) == 1 else '')
        rows = [list(r) for r in book[chosen].iter_rows(max_row=HEADER_SCAN, values_only=True)] if chosen else []
        return sheets, chosen, rows
    finally:
        book.close()


class ImportUpload(APIView):
    permission_classes = [ImportPermission]

    def post(self, request):
        require_object(request)
        upload = request.FILES.get('file')
        if not upload or '\x00' in upload.name:
            raise ValidationError({'file': 'Choose a file.'})
        source = serializers.CharField(max_length=100, allow_blank=True).run_validation(request.data.get('source', '')).strip()
        entity = serializers.ChoiceField(choices=list(FIELDS), allow_blank=True).run_validation(request.data.get('entity', ''))
        worksheet = serializers.CharField(max_length=100, allow_blank=True).run_validation(request.data.get('worksheet', ''))
        data = upload.read(MAX_BYTES + 1)
        if not data or len(data) > MAX_BYTES:
            raise ValidationError('Upload a CSV, TSV or XLSX file no larger than 10 MB.')
        filename = Path(upload.name).name[:200]
        suffix = Path(filename).suffix.lower()
        try:
            sheets, chosen, preview_rows = scan(data, suffix, worksheet)
        except ValidationError:
            raise
        except READ_ERRORS:
            raise ValidationError('Could not read this file. Use UTF-8 CSV or a valid XLSX workbook.') from None
        if chosen is None:
            batch, created = create_workbook_batch(request.user, source or 'Commercial Workbook', filename, data)
            return Response({**summary(batch), 'format': 'commercial_workbook'}, status=201 if created else 200)
        if suffix == '.xlsx' and not chosen:
            return Response({'format': 'choose_sheet', 'filename': filename, 'sheets': sheets})
        header_row = find_header_row(preview_rows)
        try:
            headers, rows = read_table(data, suffix, chosen, header_row, 'cached')
        except ValidationError:
            raise
        except READ_ERRORS:
            raise ValidationError('Could not read this file. Use UTF-8 CSV or a valid XLSX workbook.') from None
        detected = detect_entity(headers)
        entity = entity or detected
        source = source or Path(filename).stem[:100] or 'Upload'
        fingerprint = hashlib.sha256(data + f':{chosen}:{header_row}:cached'.encode()).hexdigest()
        extra = {'format': 'table', 'sheets': sheets, 'worksheet': chosen, 'header_row': header_row, 'detected_entity': detected}
        existing = ImportBatch.objects.filter(source=source, fingerprint=fingerprint, entity=entity).first()
        if existing:
            if existing.created_by_id != request.user.pk:
                return Response({'detail': 'This file has already been uploaded by another employee.'}, status=409)
            return Response({**summary(existing), **extra})
        remembered = remembered_mapping(entity, headers)
        try:
            batch = ImportBatch.objects.create(created_by=request.user, source=source, entity=entity, filename=filename, fingerprint=fingerprint, headers=headers, rows=rows,
                                               mapping={'columns': remembered or suggest_mapping(entity, headers), 'default_owner': request.user.pk})
        except IntegrityError:
            return Response({'detail': 'This file was just uploaded. Reload Data Transfer.'}, status=409)
        return Response({**summary(batch), **extra, 'remembered': bool(remembered)}, status=201)
