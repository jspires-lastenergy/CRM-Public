"""The Excel export follows the team's Commercial Workbook workbook: tabs, styling, formulas and dropdowns."""
import io
import uuid
from datetime import date, timedelta
from django.test import TestCase
from django.utils import timezone
from openpyxl import load_workbook
from rest_framework.test import APIClient
from identity.models import User
from .legacy_export import SPARE_ROWS, TEMPLATE
from .models import Activity, Contact, Opportunity, Organization, WorkbookNameLink


class LegacyExportTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('legacy-writer', first_name='Jordan', last_name='A.', approved=True, role='contributor')
        WorkbookNameLink.objects.create(name='Jordan Avery', user=self.user, created_by=self.user)
        self.client = APIClient(); self.client.force_login(self.user)
        self.org = Organization.objects.create(name='Acme Power', owner=self.user, created_by=self.user, updated_by=self.user, lead=self.user, stage_id='qualified',
                                               record_type='Offtake', segment='Technology', follow_up_date=date(2026, 12, 1), legacy_fields={'Status': 'Active'})
        Opportunity.objects.create(organization=self.org, title='Site', stage_id='qualified', external_id=self.org.tracker_id, source='Commercial Master',
                                   legacy_fields={'Stage': 'S4'}, created_by=self.user, updated_by=self.user)
        self.contact = Contact.objects.create(organization=self.org, name='Dana Price', email='dana@example.invalid', email_basis='Verified',
                                              email_confidence='high', created_by=self.user, updated_by=self.user)
        Activity.objects.create(organization=self.org, author=self.user, performed_by=self.user, contact=self.contact, activity_type='conference',
                                occurred_at=timezone.now() - timedelta(days=2), notes='Met at the summit.', milestone='Meeting', request_id=uuid.uuid4())

    def export(self):
        response = self.client.get('/api/export/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('Commercial Workbook (', response['Content-Disposition'])
        return load_workbook(io.BytesIO(response.content))

    def test_same_tabs_styles_and_header_blocks_as_the_workbook(self):
        book, template = self.export(), load_workbook(TEMPLATE)
        self.assertEqual(book.sheetnames, ['Dashboard', 'Activity Log', 'Deal Tracker', 'Contacts', 'Lists'])
        self.assertEqual(book.active.title, 'Dashboard')
        self.assertTrue(book.calculation.fullCalcOnLoad)
        self.assertEqual(book.defined_names['AsOfDate'].attr_text, 'Dashboard!$F$4')
        for name, header in [('Activity Log', 7), ('Deal Tracker', 8), ('Contacts', 8)]:
            ws, original = book[name], template[name]
            self.assertEqual([c.value for c in ws[header]], [c.value for c in original[header]])
            self.assertEqual(ws[f'C{header}'].fill.fgColor.rgb, 'FF1F2942')
            self.assertEqual((ws.freeze_panes, ws.sheet_view.zoomScale, ws.sheet_view.showGridLines), (original.freeze_panes, original.sheet_view.zoomScale, False))
            self.assertEqual({k: d.width for k, d in ws.column_dimensions.items()}, {k: d.width for k, d in original.column_dimensions.items()})
            first = header + 2
            # Every data row is styled like the workbook's first data row.
            look = lambda c: (c.font.name, c.font.sz, c.font.b, c.font.color.rgb if c.font.color else None, c.fill.fill_type, c.fill.fgColor.rgb,
                              c.border.bottom.style, c.alignment.horizontal, c.alignment.wrap_text, c.number_format)
            for column in range(3, ws.max_column + 1):
                self.assertEqual(look(ws.cell(first + 1, column)), look(original.cell(first, column)), (name, column))
        self.assertEqual([[c.value for c in r] for r in book['Lists'].iter_rows()], [[c.value for c in r] for r in template['Lists'].iter_rows()])
        self.assertEqual(book['Deal Tracker']['L8'].comment.text.split('\n')[0], 'S0-S9 are pipeline stages; see the Lists sheet.')

    def test_values_use_the_workbook_conventions(self):
        book = self.export()
        deal, contacts, log = book['Deal Tracker'], book['Contacts'], book['Activity Log']
        self.assertEqual([deal[f'{c}10'].value for c in ['C', 'D', 'F', 'G', 'J', 'L', 'M']],
                         [self.org.tracker_id, 'Acme Power', 'Offtake', 'Technology', 'Jordan Avery', 'S4', 'Active'])
        self.assertEqual(deal['Z10'].value.date(), date(2026, 12, 1))
        self.assertEqual([contacts[f'{c}10'].value for c in ['C', 'G', 'K', 'L', 'M']], [self.org.tracker_id, 'Dana Price', 'dana@example.invalid', 'Verified', 'High'])
        self.assertEqual([log[f'{c}9'].value for c in ['D', 'F', 'G', 'H', 'I', 'K']], [self.org.tracker_id, 'Jordan Avery', 'dana@example.invalid', 'Conference', 'Meeting', 'Met at the summit.'])
        self.assertEqual(log['C9'].number_format, '[$-409]d\\-mmm\\-yy;@')
        # A CRM stage that no longer matches the imported S-code is shown by the CRM stage's code.
        self.org.stage_id = 'engaged'; self.org.save()
        self.assertEqual(self.export()['Deal Tracker']['L10'].value, 'S1')

    def test_formulas_dropdowns_and_formats_cover_every_row(self):
        book = self.export()
        deal, contacts, log, dash = book['Deal Tracker'], book['Contacts'], book['Activity Log'], book['Dashboard']
        deal_end, contacts_end, log_end = 10 + SPARE_ROWS, 10 + SPARE_ROWS, 9 + SPARE_ROWS
        self.assertEqual(deal['T11'].value, '=IF(S11>=1,1,0)')
        self.assertEqual(deal[f'T{deal_end}'].value, f'=IF(S{deal_end}>=1,1,0)')
        self.assertIsNone(deal[f'T{deal_end + 1}'].value)
        self.assertIn(f"'Activity Log'!$D$9:$D${log_end}", deal['O10'].value)
        self.assertIn(f"'Deal Tracker'!$C$10:$C${deal_end}", contacts['D10'].value)
        self.assertIn(f"'Deal Tracker'!$D$10:$D${deal_end}", log['E9'].value)
        self.assertIn(f"'Deal Tracker'!$J$10:$J${deal_end}", dash['E9'].value)
        self.assertIn(f"'Activity Log'!$F$9:$F${log_end}", dash['E26'].value)
        self.assertEqual(log.auto_filter.ref, f'C7:L{log_end}')
        self.assertEqual(sorted(str(r.sqref) for r in contacts.conditional_formatting), [f'L10:L{contacts_end}', f'M10:M{contacts_end}'])
        self.assertEqual(str(next(iter(deal.conditional_formatting)).sqref), f'R10:R{deal_end} AA10:AA{deal_end}')
        dropdowns = {str(v.sqref): v.formula1 for v in deal.data_validations.dataValidation}
        self.assertEqual(dropdowns[f'L10:L{deal_end}'], 'Lists!$C$18:$C$29')
        self.assertEqual({str(v.sqref): v.formula1 for v in log.data_validations.dataValidation}[f'H9:H{log_end}'], 'Lists!$O$10:$O$17')

    def test_export_reimports_without_changes(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        upload = self.client.post('/api/workbook-imports/inspect/', {'source': 'Commercial Master', 'file': SimpleUploadedFile('export.xlsx', self.client.get('/api/export/').content)}, format='multipart')
        self.assertEqual(upload.status_code, 201, upload.data)
        self.assertEqual(upload.data['source_counts'], {'Deal Tracker': 1, 'Contacts': 1, 'Activity Log': 1})
