from .feature_services import require_object
import csv
import hashlib
import io
from uuid import uuid4
from pathlib import Path
from zipfile import ZipFile, BadZipFile
from xml.etree.ElementTree import ParseError
from defusedxml.common import DefusedXmlException
from django.db import transaction, IntegrityError
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView
from identity.models import User
from identity.permissions import capabilities
from .models import Organization, ImportBatch, ExternalReference, StageHistory, Contact, Activity, ImportedRecord
from .feature_services import create_lock
from .services import audit

from .import_tables import MAX_ROWS, MAX_BYTES, MAX_COLUMNS, read_table


class ImportPermission(BasePermission):
    def has_permission(self, request, view):
        return 'organization.write' in capabilities(request.user)


def parse_file(upload, worksheet="", header_row=1, formula_mode='reject'):
    if '\x00' in upload.name:
        raise ValidationError('Invalid filename.')
    data = upload.read(MAX_BYTES + 1)
    if not data or len(data) > MAX_BYTES:
        raise ValidationError('Upload a CSV, TSV or XLSX file no larger than 10 MB.')
    try:
        headers, rows = read_table(data, Path(upload.name).suffix.lower(), worksheet, header_row, formula_mode)
    except (UnicodeError, csv.Error, BadZipFile, ValueError, KeyError, OSError, ParseError, DefusedXmlException, EOFError, RuntimeError) as error:
        raise ValidationError('Could not read this file. Use UTF-8 CSV or a valid XLSX workbook.') from error
    return data, headers, rows


def preview(batch, mapping, default_owner, separate=()):
    from .legacy_imports import plan_import
    return plan_import(batch, mapping, default_owner, separate)


def separate_rows(value):
    """Rows the reviewer marked as a different organization from the suggested near match."""
    if value in (None, ''):
        return []
    if not isinstance(value, list) or any(type(v) is not int for v in value):
        raise ValidationError({'separate': 'Use a list of row numbers.'})
    return sorted(set(value))


def summary(batch):
    if batch.entity == 'commercial_workbook':
        from .workbook_import import summary as workbook_summary
        return workbook_summary(batch)
    return {'id': str(batch.pk), 'source': batch.source, 'entity': batch.entity, 'filename': batch.filename, 'headers': batch.headers, 'sample': batch.rows[:5], 'row_count': len(batch.rows), 'mapping': batch.mapping, 'plan': batch.plan, 'status': batch.status, 'result_count': batch.result_count, 'created_at': batch.created_at}


class ImportInspect(APIView):
    permission_classes = [ImportPermission]

    def post(self, request):
        require_object(request)
        upload = request.FILES.get('file')
        if not upload:
            raise ValidationError({'file': 'Choose a file.'})
        source = serializers.CharField(max_length=100).run_validation(request.data.get('source', ''))
        entity = serializers.ChoiceField(choices=['organizations', 'contacts', 'activities']).run_validation(request.data.get('entity', 'organizations'))
        worksheet = serializers.CharField(max_length=100, allow_blank=True).run_validation(request.data.get('worksheet', ''))
        header_row = serializers.IntegerField(min_value=1, max_value=100).run_validation(request.data.get('header_row', 1))
        formula_mode = serializers.ChoiceField(choices=['reject', 'cached']).run_validation(request.data.get('formula_mode', 'reject'))
        data, headers, rows = parse_file(upload, worksheet, header_row, formula_mode)
        fingerprint = hashlib.sha256(data + (worksheet.encode() if worksheet else b'') + (f':{header_row}:{formula_mode}'.encode() if header_row != 1 or formula_mode != 'reject' else b'')).hexdigest()
        existing = ImportBatch.objects.filter(source=source, fingerprint=fingerprint, entity=entity).first()
        if existing:
            if existing.created_by_id != request.user.pk:
                return Response({'detail': 'This source file has already been uploaded by another employee.'}, status=409)
            return Response(summary(existing))
        try:
            from .legacy_imports import suggest_mapping
            batch = ImportBatch.objects.create(created_by=request.user, source=source, entity=entity, filename=Path(upload.name).name[:200], fingerprint=fingerprint, headers=headers, rows=rows, mapping={'columns': suggest_mapping(entity, headers), 'default_owner': request.user.pk})
        except IntegrityError:
            return Response({'detail': 'This source file was just uploaded. Reload imports.'}, status=409)
        return Response(summary(batch), status=201)


class ImportDetail(APIView):
    permission_classes = [ImportPermission]

    def get(self, request, pk):
        return Response(summary(get_object_or_404(ImportBatch, pk=pk, created_by=request.user)))


class ImportPreview(APIView):
    permission_classes = [ImportPermission]

    @transaction.atomic
    def post(self, request, pk):
        require_object(request)
        batch = get_object_or_404(ImportBatch.objects.select_for_update(), pk=pk, created_by=request.user)
        if batch.entity == 'commercial_workbook':
            raise ValidationError('Use the Commercial Workbook preview/commit workflow for this file.')
        if batch.status == 'committed':
            return Response({'detail': 'This import has already been committed.'}, status=409)
        mapping = request.data.get('mapping')
        separate = separate_rows(request.data.get('separate'))
        plan = preview(batch, mapping, request.data.get('default_owner'), separate)
        batch.mapping = {'columns': mapping, 'default_owner': request.data.get('default_owner'), 'separate': separate}
        batch.plan = plan
        batch.status = 'previewed'
        batch.save()
        return Response(summary(batch))


class ImportCommit(APIView):
    permission_classes = [ImportPermission]

    @transaction.atomic
    def post(self, request, pk):
        require_object(request)
        batch = get_object_or_404(ImportBatch.objects.select_for_update(), pk=pk, created_by=request.user)
        if batch.entity == 'commercial_workbook':
            raise ValidationError('Use the Commercial Workbook preview/commit workflow for this file.')
        if batch.status == 'committed':
            return Response(summary(batch))
        if batch.status != 'previewed':
            raise ValidationError('Preview the import first.')
        create_lock()
        org_ids = sorted({row.get('values', {}).get('organization') for row in batch.plan if row.get('values', {}).get('organization')})
        if org_ids:
            list(Organization.objects.filter(pk__in=org_ids).order_by('pk').select_for_update())
        current = preview(batch, batch.mapping['columns'], batch.mapping['default_owner'], batch.mapping.get('separate', []))
        if current != batch.plan:
            return Response({'detail': 'Records or owners changed since the preview. Preview again before committing.'}, status=409)
        if any(row['action'] == 'error' for row in current):
            raise ValidationError('Correct all errors in the source file and upload it again before committing.')
        from .merge import apply
        for row in current:
            if row['action'] == 'update':
                model = Organization if batch.entity == 'organizations' else Contact
                record = model.objects.select_for_update().get(pk=row['match']['id'])
                fields = apply(record, row['values'], request.user)
                organization = record if batch.entity == 'organizations' else record.organization
                if 'stage_id' in fields:
                    StageHistory.objects.create(organization=organization, stage_id=row['values']['stage_id'], actor=request.user)
                audit(request.user, organization, batch.entity + '.import_updated', fields)
                batch.result_count += 1
                continue
            if row['action'] != 'create':
                continue
            values = dict(row['values'])
            if batch.entity == 'organizations':
                owner_id = values.pop('owner')
                values['lead_id'] = values.pop('lead', None)
                organization = Organization.objects.create(**{k: v for k, v in values.items() if k != 'stage'}, stage_id=values.get('stage', 'unclassified'), owner_id=owner_id, created_by=request.user, updated_by=request.user)
                record = organization
                ExternalReference.objects.create(organization=organization, source=batch.source, external_id=row['source_id'] or str(batch.pk) + ':' + str(row['row']), batch=batch, row_number=row['row'])
                StageHistory.objects.create(organization=organization, stage_id=organization.stage_id, actor=request.user)
            elif batch.entity == 'contacts':
                organization = Organization.objects.get(pk=values.pop('organization'))
                record = Contact.objects.create(organization=organization, created_by=request.user, updated_by=request.user, **values)
            else:
                organization = Organization.objects.get(pk=values.pop('organization'))
                participants = values.pop('participants', [])
                contact_id = values.pop('contact', None)
                values.pop('request_id', None)
                record = Activity.objects.create(organization=organization, contact_id=contact_id, author=request.user, request_id=uuid4(), **values)
                record.participants.set(participants)
            ImportedRecord.objects.create(entity=batch.entity, record_id=record.pk, source=batch.source, external_id=row['source_id'] or str(batch.pk) + ':' + str(row['row']), batch=batch, row_number=row['row'])
            audit(request.user, organization, batch.entity + '.imported', ['source', 'legacy_fields'])
            batch.result_count += 1
        batch.status = 'committed'
        batch.committed_at = timezone.now()
        batch.save()
        return Response(summary(batch))
