"""Performance guards for the busiest API endpoints, plus an opt-in large-volume timing harness.

The guards run in the normal suite with small data: each endpoint's query count must not grow with the number of rows
(5 records vs 30 records) and stays under a ceiling.

The harness seeds realistic synthetic volume (about 1,200 organizations, 4,000 contacts, 3,000 activities) in the
throwaway test database and prints query counts and wall times per endpoint. It never touches real data or workbooks:

    docker compose run --rm -e APP_ENV=test -e DEV_LOGIN_ENABLED=false -e REPORT_EMAIL_ENABLED=false -e INTAKE_IMAP_ENABLED=false \
      -e PERF_HARNESS=1 backend python manage.py test crm.test_performance.VolumeHarness
"""
import io
import os
import random
import statistics
import time
import uuid
from datetime import date, timedelta
from unittest import skipUnless
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient
from identity.models import User
from .models import (Activity, Contact, ExternalReference, ImportBatch, ImportedRecord, NextAction, Opportunity, Organization,
                     ReportDelivery, StageHistory, WorkbookNameLink, EmailIntake)

STAGES = ['unclassified', 'outreach', 'engaged', 'qualified', 'closed', 'not-interested', 'on-hold']
TYPES = ['email', 'call', 'meeting', 'linkedin', 'text', 'conference', 'note', 'intro', 'site_visit']
MILESTONES = ['', '', 'Sent', 'Reply', 'Meeting', 'NDA', 'Site Screen']
SEGMENTS = ['Technology', 'Utilities', 'Mining', 'Manufacturing', 'Energy']
WORDS = ['Alder', 'Cedar', 'Harbor', 'Northfield', 'Westhaven', 'Granite', 'Summit', 'Prairie', 'Coastal', 'Ironwood', 'Bluewater', 'Redstone']


def seed(organizations, contacts_per_org, activities_per_org, users=8, rng=None, prefix='perf', offset=0, days=700):
    """Synthetic CRM records shaped like an imported Commercial Workbook. Returns (users, organizations)."""
    rng = rng or random.Random(7)
    people = [User.objects.create_user(f'{prefix}{i}', email=f'{prefix}{i}@example.invalid', first_name=f'{prefix.title()}{i}', last_name=f'Tester{i}',
                                       approved=True, role='administrator' if i == 0 else 'contributor') for i in range(users)]
    WorkbookNameLink.objects.create(name=f'{prefix} P. Tester', user=people[1], created_by=people[0])
    now = timezone.now()
    batch = ImportBatch.objects.create(created_by=people[0], source='Commercial Master', entity='commercial_workbook', filename='synthetic.xlsx', fingerprint=uuid.uuid4().hex,
                                       rows={'Deal Tracker': [{'sheet': 'Deal Tracker', 'row': 10, 'raw': {'ID': 'ORG-001', 'Counterparty': 'Synthetic'}}], 'Contacts': [], 'Activity Log': []})
    orgs = []
    for i in range(organizations):
        lead = rng.choice(people + [None])
        orgs.append(Organization(
            name=f'{rng.choice(WORDS)} {rng.choice(WORDS)} Energy {i:04d}', tracker_id=f'ORG-{offset + i + 1:03d}', website=f'https://org{i}.example.invalid',
            stage_id=rng.choice(STAGES), owner=people[0], created_by=people[0], updated_by=people[0], lead=lead,
            legacy_lead='' if lead else rng.choice(['', 'Legacy Person', 'Other']), record_type=rng.choice(['Offtake', 'Partnership', 'Supply', '']),
            segment=rng.choice(SEGMENTS), market=rng.choice(['US', 'UK', 'Canada', 'Korea']), tier=rng.choice(['Tier 1', 'Tier 2', 'Tier 3']),
            project_site='Site ' + str(i), next_step='Send the follow-up deck', follow_up_date=date.today() + timedelta(days=rng.randint(-60, 60)),
            notes='Synthetic note ' * 5, legacy_fields={'Status': rng.choice(['Active', 'Target', 'Dormant']), 'Company Context': 'Synthetic context', 'Email Format (confidence)': 'first.last (High)'}))
    Organization.objects.bulk_create(orgs, batch_size=500)
    Organization.support.through.objects.bulk_create([Organization.support.through(organization_id=o.pk, user_id=u.pk)
                                                      for o in orgs for u in rng.sample(people, rng.randint(0, 2))], batch_size=1000)
    StageHistory.objects.bulk_create([StageHistory(organization=o, stage_id=o.stage_id, actor=people[0]) for o in orgs], batch_size=1000)
    ExternalReference.objects.bulk_create([ExternalReference(organization=o, source='Commercial Master', external_id=o.tracker_id, batch=batch, row_number=i + 10)
                                           for i, o in enumerate(orgs)], batch_size=1000)
    opps = [Opportunity(organization=o, title=o.project_site, stage_id=o.stage_id, source='Commercial Master', external_id=o.tracker_id, lead=o.lead,
                        record_type=o.record_type, legacy_fields={'Stage': rng.choice(['S0', 'S1', 'S3']), 'Status': 'Active'}, created_by=people[0], updated_by=people[0])
            for o in orgs]
    Opportunity.objects.bulk_create(opps, batch_size=500)
    contacts = [Contact(organization=o, name=f'Contact {i}-{j}', job_title='Director', email=f'c{i}.{j}@org{i}.example.invalid', location=rng.choice(['Austin', 'London', 'Toronto']),
                        email_basis='Verified', email_confidence='high', legacy_fields={'Acct Rank': '1', 'Function': 'Procurement'}, created_by=people[0], updated_by=people[0])
                for i, o in enumerate(orgs) for j in range(contacts_per_org(i))]
    Contact.objects.bulk_create(contacts, batch_size=1000)
    by_org = {}
    for c in contacts:
        by_org.setdefault(c.organization_id, []).append(c)
    activities = []
    for i, o in enumerate(orgs):
        for j in range(activities_per_org(i)):
            people_here = by_org.get(o.pk, [])
            activities.append(Activity(
                organization=o, opportunity=opps[i] if j % 2 else None, author=people[0], performed_by=rng.choice(people + [None]), legacy_actor=rng.choice(['', 'Legacy Person']),
                contact=people_here[0] if people_here and j % 3 else None, activity_type=rng.choice(TYPES), occurred_at=now - timedelta(days=rng.randint(0, days), hours=rng.randint(1, 23)),
                milestone=rng.choice(MILESTONES), notes=f'Synthetic summary {j} for {o.name}', next_steps='Call back', date_only=bool(j % 4 == 0),
                legacy_fields={'Channel': 'Email', 'Contact': people_here[0].email} if people_here and j % 2 else {}, request_id=uuid.uuid4()))
    Activity.objects.bulk_create(activities, batch_size=1000)
    # Some activities follow on from an earlier one at the same organization.
    previous = {}
    follow_on = []
    for a in activities:
        if a.organization_id in previous and rng.random() < 0.3:
            a.related_activity_id = previous[a.organization_id]
            follow_on.append(a)
        previous[a.organization_id] = a.pk
    Activity.objects.bulk_update(follow_on, ['related_activity'], batch_size=1000)
    Activity.participants.through.objects.bulk_create([Activity.participants.through(activity_id=a.pk, contact_id=c.pk) for a in activities
                                                       for c in by_org.get(a.organization_id, [])[:rng.randint(0, 2)]], batch_size=1000)
    Activity.internal_attendees.through.objects.bulk_create([Activity.internal_attendees.through(activity_id=a.pk, user_id=rng.choice(people).pk)
                                                             for a in activities if rng.random() < 0.4], batch_size=1000)
    NextAction.objects.bulk_create([NextAction(organization_id=a.organization_id, activity=a, title='Follow up', assigned_to=rng.choice(people),
                                               due_date=date.today() + timedelta(days=rng.randint(-30, 30)), created_by=people[0], updated_by=people[0], request_id=uuid.uuid4())
                                    for a in activities if rng.random() < 0.2], batch_size=1000)
    ReportDelivery.objects.bulk_create([ReportDelivery(activity=a, recipient=people[1], email=people[1].email, status='sent') for a in activities if rng.random() < 0.1], batch_size=1000)
    EmailIntake.objects.bulk_create([EmailIntake(uploaded_by=people[0], fingerprint=uuid.uuid4().hex, subject='Re: hello', body='Body', occurred_at=a.occurred_at, status='accepted', activity=a)
                                     for a in activities if rng.random() < 0.05], batch_size=1000)
    ImportedRecord.objects.bulk_create([ImportedRecord(entity='contacts', record_id=c.pk, source='Commercial Master', external_id=f'contact:{c.pk}', batch=batch, row_number=n + 10)
                                        for n, c in enumerate(contacts)] +
                                       [ImportedRecord(entity='activities', record_id=a.pk, source='Commercial Master', external_id=f'activity:{a.pk}', batch=batch, row_number=n + 9)
                                        for n, a in enumerate(activities)], batch_size=1000)
    return people, orgs


def synthetic_workbook(rows, contacts_per_row=2, activities_per_row=2, existing=()):
    """A Commercial Workbook (Deal Tracker, Contacts, Activity Log) with fictional rows; existing org names are re-imported as updates."""
    from openpyxl import Workbook
    book = Workbook()
    book.remove(book.active)
    deal = book.create_sheet('Deal Tracker')
    deal.append(['ID', 'Counterparty', 'Project / Site', 'Record Type', 'Segment', 'Market', 'Tier', 'Lead', 'Support', 'Stage', 'Status', 'Next Step', 'Reply Due', 'Notes & Key Blocker'])
    contacts = book.create_sheet('Contacts')
    contacts.append(['Account ID', 'Counterparty', 'Name', 'Title', 'Email', 'Email Basis', 'Confidence', 'Location', 'Notes'])
    log = book.create_sheet('Activity Log')
    log.append(['Date', 'Account ID', 'Counterparty', 'Owner', 'Contact', 'Channel', 'Milestone', 'Summary / Outcome', 'Next Step Agreed'])
    existing = list(existing)
    for i in range(rows):
        key = f'WB-{i + 1:04d}'
        name = existing[i] if i < len(existing) else f'Workbook Counterparty {i:04d}'
        deal.append([key, name, f'Imported site {i}', 'Offtake', 'Technology', 'US', 'Tier 1', 'Perf1 Tester1', 'Perf2 Tester2', ['S0', 'S1', 'S3', 'Lost'][i % 4], 'Active', 'Next', '2026-12-01', 'Imported note'])
        for j in range(contacts_per_row):
            contacts.append([key, name, f'Workbook Person {i}-{j}', 'VP', f'wb{i}.{j}@example.invalid', 'Verified', 'High', 'Austin', ''])
        for j in range(activities_per_row):
            log.append([f'2026-0{1 + j % 9}-1{j % 9} 10:00:00', key, name, 'Perf1 Tester1', f'wb{i}.{j % contacts_per_row}@example.invalid', 'Email', 'Sent', f'Imported summary {i}-{j}', ''])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


class Timing(float):
    """Median wall-clock ms; formats as "wall | app CPU" (CPU time of the Django process, less affected by a busy machine)."""
    def __new__(cls, wall, cpu):
        value = super().__new__(cls, wall)
        value.cpu = cpu
        return value

    def __format__(self, spec):
        return f'{float(self):{spec}} | {self.cpu:{spec}}'


def measure(client, method, url, repeat=1, **kwargs):
    """(status, queries, median timing, response) for one request, repeated."""
    times, cpu, queries, status = [], [], 0, None
    for _ in range(repeat):
        cache.clear()  # Request throttling counts every call; the harness is not a user.
        with CaptureQueriesContext(connection) as captured:
            start, start_cpu = time.perf_counter(), time.process_time()
            response = getattr(client, method)(url, **kwargs)
            elapsed, used = (time.perf_counter() - start) * 1000, (time.process_time() - start_cpu) * 1000
        times.append(elapsed)
        cpu.append(used)
        queries, status = len(captured), response.status_code
    return status, queries, Timing(statistics.median(times), statistics.median(cpu)), response


@skipUnless(os.environ.get('PERF_HARNESS'), 'Large-volume timing harness: set PERF_HARNESS=1 to run.')
class VolumeHarness(TestCase):
    @classmethod
    def setUpTestData(cls):
        start = time.perf_counter()
        rng = random.Random(11)
        # About 1,200 organizations, 4,000 contacts and 3,000 activities.
        cls.people, cls.orgs = seed(1200, lambda i: 3 + (i % 3 == 0) + (i % 10 == 0) * 3, lambda i: 2 + (i % 2) + (i % 5 == 0) * 2, rng=rng)
        cls.seconds = time.perf_counter() - start

    def setUp(self):
        self.client = APIClient()
        self.client.force_login(self.people[0])

    def test_report(self):
        org = self.orgs[17]
        counts = {m.__name__: m.objects.count() for m in (Organization, Contact, Activity, NextAction, Opportunity, ExternalReference, ImportedRecord)}
        lines = [f'Seeded in {self.seconds:.1f}s: ' + ', '.join(f'{k} {v}' for k, v in counts.items()), '',
                 '| Endpoint | Status | Queries | ms (median) | app CPU ms |', '|---|---|---|---|---|']
        checks = [
            ('organizations (Deal Tracker, page 1)', '/api/organizations/', 3),
            ('organizations page_size=200', '/api/organizations/?page_size=200', 3),
            ('organizations sort=-last_interaction', '/api/organizations/?sort=-last_interaction', 3),
            ('organizations sort=outreach_level', '/api/organizations/?sort=outreach_level', 3),
            ('organizations q=energy', '/api/organizations/?q=Harbor', 3),
            ('organizations scope=mine', '/api/organizations/?scope=mine', 3),
            ('organizations stale=true', '/api/organizations/?stale=true', 3),
            ('organizations follow_up=overdue', '/api/organizations/?follow_up=overdue', 3),
            ('organization detail', f'/api/organizations/{org.pk}/', 3),
            ('organization activities', f'/api/organizations/{org.pk}/activities/', 3),
            ('contacts', '/api/contacts/', 3),
            ('contacts q=', '/api/contacts/?q=Contact 1', 3),
            ('contacts by organization', f'/api/contacts/?organization={org.pk}', 3),
            ('activities (Activity Log)', '/api/activities/', 3),
            ('activities page_size=200', '/api/activities/?page_size=200', 3),
            ('activities days=30', '/api/activities/?days=30', 3),
            ('activities q=', '/api/activities/?q=summary 1', 3),
            ('actions', '/api/actions/', 3),
            ('opportunities', '/api/opportunities/', 3),
            ('dashboard', '/api/dashboard/', 3),
            ('dashboard days=all', '/api/dashboard/?days=all', 3),
            ('reports', '/api/reports/', 3),
            ('options', '/api/options/', 3),
            ('search', '/api/search/?q=Harbor', 3),
            ('users', '/api/users/', 3),
            ('stages', '/api/stages/', 3),
            ('export (Excel)', '/api/export/', 3),
            ('export backup', '/api/export/backup/', 3),
        ]
        only = os.environ.get('PERF_ONLY')
        for label, url, repeat in checks:
            if only and only not in label:
                continue
            status, queries, ms, _ = measure(self.client, 'get', url, repeat)
            lines.append(f'| {label} | {status} | {queries} | {ms:.0f} |')
            print(lines[-1], flush=True)
        if not only or 'import' in only:
            data = synthetic_workbook(300, existing=[o.name for o in self.orgs[:150]])
            status, queries, ms, response = measure(self.client, 'post', '/api/workbook-imports/inspect/', data={'source': 'Synthetic', 'file': SimpleUploadedFile('wb.xlsx', data)}, format='multipart')
            lines.append(f'| workbook inspect (300 rows, 600 contacts, 600 activities) | {status} | {queries} | {ms:.0f} |')
            batch = response.json()
            preview = {'mapping': batch['mapping']}
            status, queries, ms, response = measure(self.client, 'post', f'/api/workbook-imports/{batch["id"]}/preview/', data=preview, format='json')
            lines.append(f'| workbook preview | {status} | {queries} | {ms:.0f} |')
            counts = response.json()['counts']
            status, queries, ms, response = measure(self.client, 'post', f'/api/workbook-imports/{batch["id"]}/commit/', data={}, format='json')
            lines.append(f'| workbook commit ({counts}) | {status} | {queries} | {ms:.0f} |')
        print('\n' + '\n'.join(lines) + '\n')

    @skipUnless(os.environ.get('PERF_PROFILE'), 'Set PERF_PROFILE to a URL (e.g. /api/export/) to profile one request.')
    def test_profile(self):
        import cProfile
        import pstats
        profile = cProfile.Profile()
        cache.clear()
        profile.enable()
        response = self.client.get(os.environ['PERF_PROFILE'])
        profile.disable()
        self.assertEqual(response.status_code, 200)
        stream = io.StringIO()
        pstats.Stats(profile, stream=stream).sort_stats('cumulative').print_stats(45)
        stats = io.StringIO()
        pstats.Stats(profile, stream=stats).sort_stats('tottime').print_stats(25)
        print(stream.getvalue(), stats.getvalue())

    @skipUnless(os.environ.get('PERF_SQL'), 'Set PERF_SQL to comma-separated URLs to print each query with its time.')
    def test_sql(self):
        for url in os.environ['PERF_SQL'].split(','):
            status, count, ms, _ = measure(self.client, 'get', url)
            cache.clear()
            with CaptureQueriesContext(connection) as captured:
                self.client.get(url)
            print(f'\n== {url} {status} {count} queries {ms:.0f} ms')
            for q in captured.captured_queries:
                print(f"  {float(q['time']) * 1000:7.1f} ms  {q['sql'][:400]}")

    @skipUnless(os.environ.get('PERF_HEAD_DIR'), 'Set PERF_HEAD_DIR to a folder with earlier legacy_export.py and exporting.py to compare exports cell by cell.')
    def test_exports_match_earlier_code(self):
        import importlib.util
        from openpyxl import load_workbook
        from rest_framework.test import APIRequestFactory, force_authenticate
        from . import exporting, legacy_export

        def earlier(name):
            spec = importlib.util.spec_from_file_location(f'crm.{name}_earlier', os.path.join(os.environ['PERF_HEAD_DIR'], f'{name}.py'))
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            if hasattr(module, 'TEMPLATE'):
                module.TEMPLATE = legacy_export.TEMPLATE
            return module

        def cells(data):
            book = load_workbook(io.BytesIO(data))
            out = {}
            for ws in book:
                for row in ws.iter_rows():
                    for c in row:
                        out[(ws.title, c.coordinate)] = (c.value, c.data_type, c.number_format, repr(c.font), repr(c.fill), repr(c.border), repr(c.alignment), repr(c.protection))
                out[(ws.title, 'rules')] = sorted((str(r.sqref), repr(r.rules)) for r in ws.conditional_formatting)
                out[(ws.title, 'validations')] = [(v.sqref, v.formula1) for v in ws.data_validations.dataValidation]
                out[(ws.title, 'layout')] = (ws.auto_filter.ref, ws.print_area, ws.freeze_panes, {k: d.width for k, d in ws.column_dimensions.items()}, {k: d.height for k, d in ws.row_dimensions.items()})
            return out

        new, old = cells(legacy_export.legacy_workbook()), cells(earlier('legacy_export').legacy_workbook())
        self.assertEqual(new.keys(), old.keys())
        self.assertEqual([k for k in new if new[k] != old[k]][:20], [])
        factory = APIRequestFactory()

        def backup(view):
            request = factory.get('/api/export/backup/')
            force_authenticate(request, user=self.people[0])
            return view.as_view()(request).content
        new, old = cells(backup(exporting.ExportBackup)), cells(backup(earlier('exporting').ExportBackup))
        self.assertEqual(new.keys(), old.keys())
        self.assertEqual([k for k in new if new[k] != old[k] and k != ('Read me', 'B2')][:20], [])  # B2 is the export time.
        print(f'\nExports match earlier code: {len(new)} backup cells and the Commercial Workbook compared.')


def query_count(client, url):
    cache.clear()
    with CaptureQueriesContext(connection) as captured:
        response = client.get(url)
    assert response.status_code == 200, (url, response.status_code)
    return len(captured)


class QueryCountGuards(TestCase):
    """Each endpoint runs the same number of queries for 5 organizations as for 30 (no per-row queries), under a ceiling."""
    # Query ceilings include the two session/user lookups every request makes.
    CEILINGS = {
        '/api/organizations/': 6, '/api/organizations/?sort=-last_interaction': 6, '/api/organizations/?sort=outreach_level&scope=mine': 6,
        '/api/organizations/?q=Energy&follow_up=overdue': 6, '/api/organizations/?stale=true': 6,
        '/api/contacts/': 5, '/api/contacts/?q=Contact': 5,
        '/api/activities/': 14, '/api/activities/?days=30&q=Synthetic': 14,
        '/api/actions/': 5, '/api/dashboard/': 39,  # +3 fixed: headline numbers, eight weeks, first touches; +2 fixed: milestones and stage moves in the period, counterparties reached
        '/api/reports/': 10, '/api/options/': 8, '/api/search/?q=Energy': 5,
        '/api/users/': 4, '/api/stages/': 4, '/api/export/': 16, '/api/export/backup/': 28,
    }

    def setUp(self):
        self.people, self.orgs = seed(5, lambda i: 2, lambda i: 3, users=3, prefix='small', days=20)
        self.client = APIClient()
        self.client.force_login(self.people[0])

    def per_record_urls(self):
        org = self.orgs[0]
        return {f'/api/organizations/{org.pk}/': 5, f'/api/organizations/{org.pk}/activities/': 15, f'/api/contacts/?organization={org.pk}': 5}

    def test_query_counts_do_not_grow_with_rows(self):
        urls = {**self.CEILINGS, **self.per_record_urls()}
        small = {url: query_count(self.client, url) for url in urls}
        # Six times the organizations, with more contacts and activities each: every list now fills a page.
        seed(30, lambda i: 3, lambda i: 4, users=3, prefix='large', offset=100, days=20, rng=random.Random(3))
        large = {url: query_count(self.client, url) for url in urls}
        if os.environ.get('PERF_VERBOSE'):
            print('\n' + '\n'.join(f'{small[u]:4} {large[u]:4} {c:4}  {u}' for u, c in urls.items()))
        for url, ceiling in urls.items():
            with self.subTest(url=url):
                self.assertEqual(small[url], large[url], f'{url} runs more queries as rows are added: {small[url]} → {large[url]}')
                self.assertLessEqual(large[url], ceiling)


class ExportFormulaTests(TestCase):
    def test_row_shifter_matches_openpyxl_translation(self):
        """The export's fast formula copy gives exactly openpyxl's translated formula for every row."""
        from openpyxl import load_workbook
        from openpyxl.formula.translate import Translator
        from .legacy_export import LAYOUT, TEMPLATE, extend, row_shifter
        book = load_workbook(TEMPLATE)
        ends = {name: first + 1234 for name, first in LAYOUT.items()}
        checked = 0
        for name, first in LAYOUT.items():
            for cell in book[name][first]:
                if cell.data_type != 'f':
                    continue
                formula, origin = extend(cell.value, ends), f'{cell.column_letter}{first}'
                shifted, reference = row_shifter(formula, origin), Translator(formula, origin=origin)
                for offset in [0, 1, 2, 9, 10, 89, 90, 99, 100, 990, 1000, 1500]:
                    self.assertEqual(shifted(offset), reference.translate_formula(f'{cell.column_letter}{first + offset}'))
                    checked += 1
        self.assertGreater(checked, 100)
        for formula in ['=A1+B$2+$C3+$D$4+Sheet2!E5:F6+AsOfDate+ROW()', '="literal"&A1:A2', 'plain text', '=SUM(1:3)+SUM(B:C)']:
            shifted, reference = row_shifter(formula, 'B7'), Translator(formula, origin='B7')
            for offset in [0, 1, 5, 120]:
                self.assertEqual(shifted(offset), reference.translate_formula(f'B{7 + offset}'))


class AnnotationEquivalenceTests(TestCase):
    def test_list_subqueries_match_the_aggregate_definitions(self):
        """Deal Tracker list values (subqueries) equal the original aggregate-over-join definitions, including deleted and future records."""
        from django.db.models import Max, Min, Q
        from .tracker import tracker_annotations
        from .views import organization_queryset
        people, orgs = seed(12, lambda i: 2, lambda i: i % 5, users=3, prefix='eq', rng=random.Random(5))
        now = timezone.now()
        future = Activity.objects.filter(organization__in=orgs[:4])[:3]
        Activity.objects.filter(pk__in=[a.pk for a in future]).update(occurred_at=now + timedelta(days=3), milestone='NDA')
        Activity.objects.filter(organization=orgs[5]).update(deleted_at=now, deleted_by=people[0])
        NextAction.objects.filter(organization__in=orgs[:6]).update(status='completed', completed_at=now)
        expected = Organization.objects.annotate(
            last_interaction=Max('activities__occurred_at', filter=Q(activities__occurred_at__lte=now, activities__activity_type__in=Activity.INTERACTIONS, activities__deleted_at__isnull=True)),
            next_due=Min('next_actions__due_date', filter=Q(next_actions__status='open', next_actions__deleted_at__isnull=True)),
            **tracker_annotations()).values_list('pk', 'last_interaction', 'next_due', 'first_touch', 'milestone_level')
        actual = organization_queryset().values_list('pk', 'last_interaction', 'next_due', 'first_touch', 'milestone_level')
        self.assertEqual(sorted(expected, key=lambda r: str(r[0])), sorted(actual, key=lambda r: str(r[0])))
        self.assertTrue(any(r[4] for r in actual) and any(r[2] for r in actual) and any(r[1] is None for r in actual))

    def test_contact_last_touched_matches_the_per_contact_calculation(self):
        import json
        from rest_framework.utils.encoders import JSONEncoder
        from .feature_serializers import ContactSerializer
        people, orgs = seed(6, lambda i: 3, lambda i: 4, users=3, prefix='touch', rng=random.Random(9))
        Activity.objects.filter(organization=orgs[1]).update(deleted_at=timezone.now(), deleted_by=people[0])
        client = APIClient()
        client.force_login(people[0])
        listed = client.get('/api/contacts/?page_size=200').json()['results']
        self.assertEqual(len(listed), Contact.objects.count())
        self.assertEqual([c['name'] for c in listed], list(Contact.objects.values_list('name', flat=True)))  # Name order (Meta.ordering).
        for row in listed:
            expected = ContactSerializer(Contact.objects.get(pk=row['id'])).data['last_touched']
            self.assertEqual(row['last_touched'], json.loads(json.dumps(expected, cls=JSONEncoder)), row['name'])
        self.assertTrue(any(row['last_touched'] for row in listed) and any(row['last_touched'] is None for row in listed))
