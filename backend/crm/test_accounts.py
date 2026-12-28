import io
import uuid
from datetime import timedelta
from django.test import TestCase
from django.utils import timezone
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient
from identity.models import User
from .models import Organization, Opportunity, Activity, Contact, ImportBatch, OpportunityEvent


class AccountTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('account-writer', email='writer@example.invalid', first_name='Writer', approved=True, role='contributor')
        self.other = User.objects.create_user('account-other', email='other@example.invalid', approved=True, role='contributor')
        self.viewer = User.objects.create_user('account-viewer', approved=True, role='viewer')
        self.client = APIClient(); self.client.force_login(self.user)
        self.org = Organization.objects.create(name='Existing Org', owner=self.user, created_by=self.user, updated_by=self.user)

    def opportunity(self, **changes):
        return Opportunity.objects.create(**{'organization': self.org, 'title': 'Project A', 'lead': self.user,
            'created_by': self.user, 'updated_by': self.user, **changes})

    def test_multiple_records_move_without_losing_history_and_stale_edit_is_rejected(self):
        first = self.opportunity(portfolio='key_accounts')
        second = self.opportunity(portfolio='channel_partnerships')
        activity = Activity.objects.create(organization=self.org, opportunity=first, author=self.user, activity_type='call',
            occurred_at=timezone.now(), notes='Original conversation', request_id=uuid.uuid4())
        result = self.client.patch(f'/api/opportunities/{first.pk}/', {'portfolio': 'channel_partnerships', 'stage': 'qualified', 'version': 1}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data['id'], str(first.pk))
        self.assertEqual(self.client.get('/api/opportunities/?portfolio=channel_partnerships').data['count'], 2)
        activity.refresh_from_db(); self.assertEqual(activity.opportunity_id, first.pk)
        self.assertEqual(OpportunityEvent.objects.get().changes['portfolio']['to'], 'channel_partnerships')
        self.assertEqual(self.client.patch(f'/api/opportunities/{first.pk}/', {'title': 'Stale', 'version': 1}, format='json').status_code, 409)
        self.assertEqual(self.client.patch(f'/api/opportunities/{first.pk}/', {'stage': 'S9', 'version': 2}, format='json').status_code, 400)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(f'/api/opportunities/{first.pk}/').status_code, 200)
        self.assertEqual(self.client.patch(f'/api/opportunities/{first.pk}/', {'version': 2}, format='json').status_code, 403)

    def test_personal_scope_support_and_coordinate_validation(self):
        first = self.opportunity(portfolio='key_accounts', latitude=40, longitude=-75)
        shared = Opportunity.objects.create(organization=self.org, title='Supported Project', lead=self.other,
            portfolio='channel_partnerships', latitude=45, longitude=-90, created_by=self.user, updated_by=self.user)
        shared.support.add(self.user)
        Opportunity.objects.create(organization=self.org, title='Other Project', lead=self.other, created_by=self.user, updated_by=self.user)
        self.assertEqual(self.client.get('/api/opportunities/?scope=mine').data['count'], 2)
        self.assertEqual(self.client.patch(f'/api/opportunities/{first.pk}/', {'latitude': 91, 'version': 1}, format='json').status_code, 400)
        self.assertEqual(self.client.patch(f'/api/opportunities/{first.pk}/', {'latitude': None, 'version': 1}, format='json').status_code, 400)

    def test_activity_links_require_same_organization_and_preserve_attendees(self):
        record = self.opportunity()
        payload = {'opportunity': str(record.pk), 'activity_type': 'call', 'occurred_at': timezone.now().isoformat(),
            'internal_attendees': [self.user.pk, self.other.pk], 'notes': 'Team call', 'request_id': str(uuid.uuid4())}
        result = self.client.post(f'/api/organizations/{self.org.pk}/activities/', payload, format='json')
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(result.data['opportunity_title'], 'Project A')
        self.assertEqual(set(result.data['internal_attendees']), {self.user.pk, self.other.pk})
        self.client.force_login(self.other)
        self.assertEqual(self.client.get('/api/activities/?scope=mine').data['count'], 1)
        alien = Organization.objects.create(name='Other Org', owner=self.user, created_by=self.user, updated_by=self.user)
        payload['request_id'] = str(uuid.uuid4())
        self.assertEqual(self.client.post(f'/api/organizations/{alien.pk}/activities/', payload, format='json').status_code, 400)

    def test_contact_basis_is_not_verification_and_editing_address_resets_status(self):
        result = self.client.post('/api/contacts/', {'organization': str(self.org.pk), 'name': 'Person', 'email': 'person@example.invalid',
            'email_basis': 'CRM record', 'email_verification': 'verified', 'phone': '123', 'phone_verification': 'scraped'}, format='json')
        self.assertEqual(result.status_code, 201, result.data)
        edited = self.client.patch('/api/contacts/'+result.data['id']+'/', {'email': 'changed@example.invalid', 'version': 1}, format='json')
        self.assertEqual(edited.status_code, 200, edited.data)
        self.assertEqual((edited.data['email_verification'], edited.data['email_basis'], edited.data['phone_verification']), ('unknown', '', 'scraped'))

    def test_a_bare_domain_is_saved_as_an_https_website(self):
        created = self.client.post('/api/organizations/', {'name': 'Intelliflex', 'website': ' intelliflex.io '}, format='json')
        self.assertEqual((created.status_code, created.data['website']), (201, 'https://intelliflex.io'))
        self.assertEqual(self.client.post('/api/organizations/', {'name': 'Bad', 'website': 'ftp://x.example'}, format='json').status_code, 400)
        quick = self.client.post('/api/organizations/', {'name': 'Brand New Co', 'lead': self.user.pk}, format='json')  # From an Organization box.
        self.assertEqual((quick.status_code, quick.data['lead']), (201, self.user.pk))

    def test_dashboard_counts_organizations_and_shared_activity_once(self):
        self.org.lead, self.org.stage_id = self.user, 'engaged'; self.org.save()
        self.org.support.add(self.other)
        second = Organization.objects.create(name='Second Org', owner=self.user, lead=self.other, stage_id='qualified', record_type='Partnership', created_by=self.user, updated_by=self.user)
        activity = Activity.objects.create(organization=self.org, author=self.user,
            performed_by=self.user, activity_type='call', occurred_at=timezone.now(), notes='One shared call', request_id=uuid.uuid4())
        activity.internal_attendees.add(self.user, self.other)
        Activity.objects.create(organization=second, author=self.user,
            legacy_actor='Historical Employee', activity_type='email', occurred_at=timezone.now(), notes='Imported by writer', request_id=uuid.uuid4())
        personal = self.client.get('/api/dashboard/?scope=mine&stage_record_type=all').data
        self.assertEqual((personal['tracked_records'], personal['calls'], personal['emails']), (1, 1, 0))
        team = self.client.get('/api/dashboard/?scope=team&stage_record_type=all').data
        self.assertEqual((team['stage_entity'], team['tracked_records'], team['organizations'], team['calls'], team['emails']), ('organizations', 2, 2, 1, 1))
        self.assertEqual(sum(s['count'] for s in team['by_stage']), 2)
        self.assertEqual(sum(o['total'] for o in team['owner_rollup']), 2)
        self.assertEqual(sum(row['calls'] for row in team['activity_rollup']), 1)
        self.assertEqual(next(row for row in team['activity_rollup'] if row['id'] is None)['emails'], 1)
        self.assertEqual(team['record_types'], {'Not Set': 1, 'Partnership': 1})
        # Supporting an organization makes it personal too.
        self.client.force_login(self.other)
        self.assertEqual(self.client.get('/api/dashboard/?scope=mine&stage_record_type=all').data['tracked_records'], 2)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get('/api/organizations/?scope=mine').data['count'], personal['organizations'])
        self.assertEqual(self.client.get('/api/dashboard/?scope=invalid').status_code, 400)
    def test_dashboard_numbers_match_the_pages_they_link_to(self):
        from crm.feature_services import period_start
        start, now = period_start(30), timezone.now()
        log = lambda kind, at, **extra: Activity.objects.create(organization=self.org, author=self.user, performed_by=self.user, activity_type=kind,
                                                                 occurred_at=at, notes='Entry', request_id=uuid.uuid4(), **extra)
        log('email', start + timedelta(minutes=1)); log('meeting', now - timedelta(days=2)); log('intro', now - timedelta(hours=1))
        log('note', now - timedelta(hours=1))                            # internal note: not a touch
        log('call', now + timedelta(minutes=30))                         # later today: not yet held
        log('call', start - timedelta(minutes=1))                        # just before the period
        log('meeting', now - timedelta(days=1), deleted_at=now)          # deleted
        Organization.objects.create(name='Blank Type', owner=self.user, created_by=self.user, updated_by=self.user)
        Organization.objects.filter(pk=self.org.pk).update(record_type='Offtake')
        data = self.client.get('/api/dashboard/?days=30').data
        team = next(r for r in data['owner_summary'] if r['name'] == 'Team')
        self.assertEqual((data['trends']['headline']['touches'], data['trends']['headline']['meetings']), (3, 1))
        self.assertEqual((team['touches'], team['meetings'], team['calls']), (3, 1, 0))
        # Counterparties reached without a milestone logged still count as Reached Out, in every period.
        for days in ['7', '30', '90', 'all']:
            period = self.client.get(f'/api/dashboard/?days={days}').data
            self.assertEqual(period['owner_summary'][-1]['reached_out'], period['trends']['headline']['reached'], days)
        self.assertEqual(self.client.get('/api/activities/?days=30&scope=team&activity_type=touches').data['count'], 3)
        self.assertEqual(self.client.get('/api/activities/?days=30&scope=team&activity_type=meeting').data['count'], 1)
        for label, count in data['record_types'].items():
            record_type = 'none' if label == 'Not Set' else label
            self.assertEqual(self.client.get(f'/api/organizations/?record_type={record_type}').data['count'], count, label)

    def test_dashboard_keeps_inactive_leads_and_credits_each_performer_once(self):
        self.org.lead = self.user; self.org.save()
        other_org = Organization.objects.create(name='Other Org', owner=self.user, lead=self.other, created_by=self.user, updated_by=self.user)
        activity = Activity.objects.create(organization=other_org, author=self.user,
            performed_by=self.other, activity_type='meeting', occurred_at=timezone.now(), notes='Shared meeting', request_id=uuid.uuid4())
        activity.internal_attendees.add(self.user, self.other)
        self.other.is_active = False; self.other.save()
        data = self.client.get('/api/dashboard/?scope=team&stage_record_type=all').data
        self.assertEqual(sum(row['total'] for row in data['owner_rollup']), 2)
        self.assertEqual(next(row for row in data['owner_rollup'] if row['id'] == self.other.pk)['total'], 1)
        self.assertEqual(next(row for row in data['activity_rollup'] if row['id'] == self.other.pk)['meetings'], 1)
        personal = self.client.get('/api/dashboard/?scope=mine&stage_record_type=all').data
        self.assertEqual(personal['meetings'], 1)
    def test_dashboard_lists_an_account_and_its_unlinked_workbook_name_once(self):
        self.other.first_name, self.other.last_name = 'Casey', 'Reed'; self.other.save()
        self.org.lead = self.other; self.org.save()
        Organization.objects.create(name='Imported Org', owner=self.user, legacy_lead='Casey Reed', created_by=self.user, updated_by=self.user)
        Activity.objects.create(organization=self.org, author=self.user, performed_by=self.other, activity_type='call', occurred_at=timezone.now(), notes='Linked', request_id=uuid.uuid4())
        Activity.objects.create(organization=self.org, author=self.user, legacy_actor='Casey Reed', activity_type='email', occurred_at=timezone.now(), notes='Imported', request_id=uuid.uuid4())
        data = self.client.get('/api/dashboard/?scope=team&stage_record_type=all').data
        self.assertEqual([(r['id'], r['calls'], r['emails']) for r in data['activity_rollup'] if r['name'] == 'Casey Reed'], [(self.other.pk, 1, 1)])
        self.assertEqual([(r['id'], r['total']) for r in data['owner_rollup'] if r['name'] == 'Casey Reed'], [(self.other.pk, 2)])
    def test_dashboard_counts_organizations_by_stage_and_lead(self):
        self.org.stage_id = 'engaged'; self.org.save()
        data = self.client.get('/api/dashboard/?scope=team&stage_record_type=all').data
        self.assertEqual((data['tracked_records'], data['owner_rollup']), (1, [{'id': None, 'name': 'Unassigned', 'total': 1, 'by_stage': {'engaged': 1}}]))
        self.org.lead = self.user; self.org.save()
        data = self.client.get('/api/dashboard/?scope=team&stage_record_type=all').data
        self.assertEqual(data['owner_rollup'], [{'id': self.user.pk, 'name': 'Writer', 'total': 1, 'by_stage': {'engaged': 1}}])
    def test_organization_holds_deal_fields_filters_and_sorts(self):
        url = f'/api/organizations/{self.org.pk}/'
        response = self.client.patch(url, {'lead': self.user.pk, 'support': [self.other.pk], 'stage': 'engaged', 'record_type': 'Offtake', 'segment': 'Data Center Developers',
                                           'market': 'ERCOT', 'tier': 'Tier 1', 'next_step': 'Send intro deck', 'follow_up_date': '2030-01-02', 'version': 1}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['lead_name'], response.data['support_names'], response.data['stage_name'], response.data['version']), ('Writer', ['account-other'], 'Engaged', 2))
        self.assertEqual(self.client.patch(url, {'support': [self.other.pk], 'version': 2}, format='json').data['version'], 2)
        self.assertEqual(self.client.patch(url, {'latitude': '10.0', 'version': 2}, format='json').status_code, 400)
        Organization.objects.create(name='Alpha Supply', owner=self.user, record_type='Supply', stage_id='qualified', created_by=self.user, updated_by=self.user)
        names = lambda q: [o['name'] for o in self.client.get('/api/organizations/?' + q).data['results']]
        self.assertEqual(names('stage=engaged'), ['Existing Org'])
        self.assertEqual(names('record_type=Supply'), ['Alpha Supply'])
        self.assertEqual(names(f'lead={self.user.pk}'), ['Existing Org'])
        self.assertEqual(names(f'owner={self.user.pk}'), ['Existing Org'])
        self.assertEqual(names('lead=none'), ['Alpha Supply'])
        self.assertEqual(names('q=ercot'), ['Existing Org'])
        self.assertEqual(names('sort=-name'), ['Existing Org', 'Alpha Supply'])
        self.assertEqual(names('sort=stage'), ['Existing Org', 'Alpha Supply'])
        self.assertEqual(names('sort=nonsense'), ['Alpha Supply', 'Existing Org'])
        created = self.client.post('/api/organizations/', {'name': 'New Co', 'lead': self.other.pk, 'record_type': 'Capital'}, format='json')
        self.assertEqual((created.status_code, created.data['owner'], created.data['lead']), (201, self.user.pk, self.other.pk))
    def log(self, **extra):
        body = {'activity_type': 'call', 'occurred_at': timezone.now().isoformat(), 'notes': 'First call', 'request_id': str(uuid.uuid4()), **extra}
        return body, self.client.post(f'/api/organizations/{self.org.pk}/activities/', body, format='json')

    def test_one_log_creates_contact_discussion_stage_and_retries_safely(self):
        body, response = self.log(new_contacts=[{'name': 'Dana Price', 'job_title': 'VP Energy', 'email': 'Dana@Example.invalid'}],
                                  new_opportunity={'title': 'Ohio Plant', 'portfolio': 'key_accounts'}, opportunity_stage='engaged',
                                  follow_ups=[{'title': 'Send outline', 'assigned_to': self.user.pk, 'due_date': str(timezone.localdate())}])
        self.assertEqual(response.status_code, 201, response.data)
        deal = Opportunity.objects.get(title='Ohio Plant')
        self.assertEqual((deal.stage_id, deal.lead, deal.portfolio, response.data['opportunity']), ('engaged', self.user, 'key_accounts', deal.pk))
        self.assertEqual(response.data['participant_names'], ['Dana Price'])
        self.assertEqual(self.client.get(f'/api/actions/?opportunity={deal.pk}').data['count'], 1)
        retry = self.client.post(f'/api/organizations/{self.org.pk}/activities/', body, format='json')
        self.assertEqual(retry.status_code, 200)
        self.assertEqual((Activity.objects.count(), Contact.objects.count(), Opportunity.objects.count()), (1, 1, 1))
        _, moved = self.log(opportunity=str(deal.pk), opportunity_stage='qualified', participants=[response.data['participants'][0]], notes='Second call')
        self.assertEqual(moved.status_code, 201, moved.data)
        deal.refresh_from_db()
        self.assertEqual((deal.stage_id, deal.version), ('qualified', 2))
        self.assertEqual(OpportunityEvent.objects.filter(opportunity=deal).first().changes, {'stage': {'from': 'engaged', 'to': 'qualified'}})

    def test_combined_log_rejections_create_nothing(self):
        Contact.objects.create(organization=self.org, name='Existing', email='taken@example.invalid', created_by=self.user, updated_by=self.user)
        deal = self.opportunity(stage_id='engaged')
        for extra in [{'new_contacts': [{'name': 'Dup', 'email': 'TAKEN@example.invalid'}]},
                      {'new_contacts': [{'name': 'A', 'email': 'a@example.invalid'}, {'name': 'B', 'email': 'A@example.invalid'}]},
                      {'opportunity': str(deal.pk), 'new_opportunity': {'title': 'Both'}},
                      {'opportunity_stage': 'qualified'},
                      {'new_contacts': [{'name': 'X', 'phone': '123'}]}]:
            _, response = self.log(**extra)
            self.assertEqual(response.status_code, 400, extra)
        self.assertEqual((Activity.objects.count(), Contact.objects.count(), Opportunity.objects.count()), (0, 1, 1))
        self.client.force_login(self.viewer)
        self.assertEqual(self.log(new_opportunity={'title': 'Viewer'})[1].status_code, 403)

    def test_correspondence_types_general_items_and_moving_them(self):
        deal = self.opportunity(stage_id='engaged', title='Ohio Plant')
        other_org = Organization.objects.create(name='Elsewhere', owner=self.user, created_by=self.user, updated_by=self.user)
        foreign = Opportunity.objects.create(organization=other_org, title='Foreign', created_by=self.user, updated_by=self.user)
        ids = {}
        for kind in ['text', 'linkedin', 'site_visit']:
            _, response = self.log(activity_type=kind, notes=kind, opportunity=str(deal.pk) if kind != 'linkedin' else None)
            self.assertEqual(response.status_code, 201, response.data)
            ids[kind] = response.data['id']
        self.assertEqual(self.log(activity_type='fax')[1].status_code, 400)
        data = self.client.get('/api/dashboard/?scope=mine').data
        self.assertEqual((data['calls'], data['meetings'], data['emails'], data['messages']), (0, 1, 0, 2))
        self.assertIsNotNone(self.client.get(f'/api/opportunities/{deal.pk}/').data['last_interaction'])
        general = self.client.get(f'/api/organizations/{self.org.pk}/activities/?general=true').data
        self.assertEqual([a['id'] for a in general['results']], [ids['linkedin']])
        moved = self.client.patch(f"/api/activities/{ids['linkedin']}/", {'opportunity': str(deal.pk)}, format='json')
        self.assertEqual((moved.status_code, moved.data['opportunity']), (200, deal.pk))
        self.assertEqual(self.client.get(f'/api/organizations/{self.org.pk}/activities/?general=true').data['count'], 0)
        self.assertEqual(self.client.patch(f"/api/activities/{ids['linkedin']}/", {'opportunity': str(foreign.pk)}, format='json').status_code, 404)
        self.assertEqual(self.client.patch(f"/api/activities/{ids['linkedin']}/", {'direction': 'inbound'}, format='json').status_code, 400)
        self.assertEqual(self.client.patch(f"/api/activities/{ids['linkedin']}/", {'opportunity': None}, format='json').data['opportunity'], None)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.patch(f"/api/activities/{ids['linkedin']}/", {'opportunity': str(deal.pk)}, format='json').status_code, 403)

    def test_global_search_and_correspondence_moves_organization_stage(self):
        self.org.project_site = 'Ohio Plant'; self.org.save()
        Contact.objects.create(organization=self.org, name='Dana Price', email='dana@example.invalid', created_by=self.user, updated_by=self.user)
        self.assertEqual([o['name'] for o in self.client.get('/api/search/?q=ohio').data['organizations']], ['Existing Org'])
        self.assertEqual(self.client.get('/api/search/?q=dana@').data['contacts'][0]['organization'], str(self.org.pk))
        self.assertEqual(self.client.get('/api/search/?q=e').data, {'organizations': [], 'contacts': []})
        body = {'activity_type': 'call', 'occurred_at': timezone.now().isoformat(), 'notes': 'Intro call', 'organization_stage': 'engaged', 'request_id': str(uuid.uuid4()),
                'new_contacts': [{'name': 'Sam Lee'}]}
        response = self.client.post(f'/api/organizations/{self.org.pk}/activities/', body, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.org.refresh_from_db()
        self.assertEqual((self.org.stage_id, self.org.version), ('engaged', 2))
        self.assertEqual(self.org.stage_history.first().previous_stage_id, 'unclassified')
        self.assertEqual(self.client.post(f'/api/organizations/{self.org.pk}/activities/', body, format='json').status_code, 200)
        self.assertEqual(self.client.post(f'/api/organizations/{self.org.pk}/activities/', body | {'organization_stage': 'S9', 'request_id': str(uuid.uuid4())}, format='json').status_code, 400)
        detail = self.client.get(f'/api/organizations/{self.org.pk}/').data
        self.assertIsNotNone(detail['last_interaction'])
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get('/api/search/?q=ohio').status_code, 200)
        self.client.logout()
        self.assertEqual(self.client.get('/api/search/?q=ohio').status_code, 403)

    def test_promote_copies_opportunity_fields_onto_organization(self):
        from .promote import promote
        first = self.opportunity(stage_id='engaged', record_type='Offtake', market='ERCOT', next_step='Call back', notes='Key blocker', legacy_fields={'Tier': 'Tier 1'})
        first.support.add(self.other)
        second = self.opportunity(title='Project B', stage_id='qualified', next_step='Send deck', notes='Key blocker', market='PJM', lead=self.other)
        self.org.notes = 'Existing note'
        support = promote(self.org, [first, second], take_stage=True)
        self.assertEqual((self.org.stage_id, self.org.lead_id, self.org.record_type, self.org.market), ('engaged', self.user.pk, 'Offtake', 'ERCOT'))
        self.assertEqual((self.org.next_step, self.org.notes), ('Call back\n\nSend deck', 'Existing note\n\nKey blocker'))
        self.assertEqual((support, self.org.legacy_fields), ({self.other.pk}, {'Tier': 'Tier 1'}))
        self.org.stage_id = 'closed'
        promote(self.org, [first], take_stage=False)
        self.assertEqual((self.org.stage_id, self.org.next_step), ('closed', 'Call back\n\nSend deck'))
class WorkbookImportTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('workbook-writer', email='writer@example.invalid', first_name='Writer', approved=True, role='contributor')
        self.viewer = User.objects.create_user('workbook-viewer', approved=True, role='viewer')
        self.client = APIClient(); self.client.force_login(self.user)

    def file(self, bad_link=False, extra=False, blank_owner=False, contact='one@example.invalid', channel='Email'):
        from openpyxl import Workbook
        book = Workbook(); book.remove(book.active)
        deal = book.create_sheet('Deal Tracker')
        deal.cell(3, 3, 'Deal Tracker')
        headers = ['ID', 'Counterparty', 'Project / Site', 'Record Type', 'Lead', 'Support', 'Stage', 'Next Step', 'Notes & Key Blocker']
        for i, value in enumerate(headers, 3): deal.cell(8, i, value)
        for row, values in enumerate([
            ['ORG-1', 'Same Company', 'Site A', 'Offtake', 'Writer', '', 'S0', 'Call', 'Context'],
            ['ORG-2', 'Same Company', 'Site B', 'Partnership', 'Historical Owner', '', 'S2', '', 'More context'],
            ['ORG-3', 'Supply Company', '', 'Supply', 'Other', '', 'Hold', '', ''],
            ['ORG-4', 'Capital Company', '', 'Capital', 'Other', '', 'Lost', '', ''],
        ], 10):
            for col, value in enumerate(values, 3): deal.cell(row, col, value)
        contacts = book.create_sheet('Contacts')
        for i, value in enumerate(['Account ID', 'Name', 'Email', 'Email Basis', 'Confidence', 'Title', 'Notes'], 3): contacts.cell(8, i, value)
        for row, values in enumerate([
            ['UNKNOWN' if bad_link else 'ORG-1', 'One', 'one@example.invalid', 'CRM record', 'High', 'Director', 'Original'],
            ['ORG-2', 'Two', 'two@example.invalid', 'Verified', 'High', '', ''],
            ['ORG-3', 'Three', 'not an email', 'Assumed (pattern)', 'Low', '', 'Preserve invalid original'],
        ], 10):
            for col, value in enumerate(values, 3): contacts.cell(row, col, value)
        log = book.create_sheet('Activity Log')
        for i, value in enumerate(['Date', 'Account ID', 'Counterparty', 'Owner', 'Contact', 'Channel', 'Milestone', 'Summary / Outcome'], 3): log.cell(7, i, value)
        for i, value in enumerate([(timezone.now()-timedelta(days=1)).date(), 'ORG-1', 'Same Company', '' if blank_owner else 'Writer', contact, channel, 'Sent', 'Historic call' + (' new file' if extra else '')], 3): log.cell(9, i, value)
        # Empty formula template rows must not become activities.
        log.cell(1500, 5, '=IF(D1500="","","placeholder")')
        buffer = io.BytesIO(); book.save(buffer)
        return SimpleUploadedFile('master.xlsx', buffer.getvalue())

    def inspect(self, **changes):
        result = self.client.post('/api/workbook-imports/inspect/', {'source': 'Commercial Master', 'file': self.file(**changes)}, format='multipart')
        self.assertEqual(result.status_code, 201, result.data)
        return result.data

    def preview(self, batch):
        result = self.client.post(f'/api/workbook-imports/{batch["id"]}/preview/', {'mapping': batch['mapping']}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        return result.data

    def test_exported_workbook_reimports_without_changes(self):
        first = self.preview(self.inspect())
        self.client.post(f'/api/workbook-imports/{first["id"]}/commit/', {}, format='json')
        # Records added in the CRM after the import are part of the export too.
        added = self.client.post('/api/organizations/', {'name': 'Added Later', 'segment': 'Technology'}, format='json').data
        logged = self.client.post(f'/api/organizations/{added["id"]}/activities/', {'activity_type': 'meeting', 'occurred_at': (timezone.now() - timedelta(hours=3)).isoformat(),
                                  'notes': 'Met the team.', 'milestone': 'Meeting', 'request_id': str(uuid.uuid4())}, format='json')
        self.assertEqual(logged.status_code, 201, logged.data)
        from openpyxl import load_workbook
        exported = self.client.get('/api/export/').content
        book = load_workbook(io.BytesIO(exported))
        self.assertEqual(book.sheetnames, ['Dashboard', 'Activity Log', 'Deal Tracker', 'Contacts', 'Lists'])
        headers = [c.value for c in book['Deal Tracker'][8]]
        tracker = {r[3]: dict(zip(headers, r)) for r in book['Deal Tracker'].iter_rows(min_row=10, values_only=True) if r[2]}
        added = tracker['Added Later']
        # Excel calculates Outreach Level and the milestone flags from the Activity Log, as in the team's workbook.
        self.assertEqual((added['Stage'], added['Segment']), ('S0', 'Technology'))
        self.assertTrue(added['Outreach Level'].startswith('=MAX('), added['Outreach Level'])
        self.assertEqual(added['Meeting'], f'=IF(S{list(tracker).index("Added Later") + 10}>=3,1,0)')
        self.assertEqual(tracker['Same Company']['Stage'], 'S0')
        logged = [r for r in book['Activity Log'].iter_rows(min_row=9, values_only=True) if r[3] == added['ID']]
        self.assertEqual([(r[7], r[8], r[10]) for r in logged], [('Meeting', 'Meeting', 'Met the team.')])
        upload = self.client.post('/api/workbook-imports/inspect/', {'source': 'Commercial Master', 'file': SimpleUploadedFile('export.xlsx', exported)}, format='multipart').data
        again = self.preview(upload)
        self.assertEqual(again['error_count'], 0, again)
        for kind in ['organizations', 'contacts', 'activities']:
            self.assertEqual(set(again['counts'][kind]), {'skip'}, (kind, again['counts']))

    def test_whole_workbook_preview_bulk_commit_replay_and_source_values(self):
        batch = self.preview(self.inspect())
        self.assertEqual(batch['source_counts'], {'Deal Tracker': 4, 'Contacts': 3, 'Activity Log': 1})
        self.assertEqual(batch['portfolios'], {'key_accounts': 1, 'channel_partnerships': 1, 'unclassified': 2})
        self.assertEqual(batch['error_count'], 0)
        result = self.client.post(f'/api/workbook-imports/{batch["id"]}/commit/', {}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual((Organization.objects.count(), Opportunity.objects.count(), Contact.objects.count(), Activity.objects.count()), (3, 4, 3, 1))
        self.assertEqual(Opportunity.objects.get(external_id='ORG-2').stage_id, 'qualified')
        self.assertIsNone(Opportunity.objects.get(external_id='ORG-2').lead_id)
        self.assertEqual(Opportunity.objects.get(external_id='ORG-2').legacy_fields['Stage'], 'S2')
        self.assertEqual(Contact.objects.get(name='One').email_verification, 'unknown')
        self.assertEqual(Contact.objects.get(name='Two').email_verification, 'verified')
        self.assertEqual(Contact.objects.get(name='Three').email, '')
        self.assertEqual(Contact.objects.get(name='Three').legacy_fields['Email'], 'not an email')
        self.assertEqual(Activity.objects.get().opportunity.external_id, 'ORG-1')
        self.assertEqual(Activity.objects.get().performed_by_id, self.user.pk)
        # Organizations carry the Deal Tracker fields; two rows for one company are combined.
        same = Organization.objects.get(name='Same Company')
        self.assertEqual((same.record_type, same.stage_id, same.lead_id, same.next_step, same.project_site), ('Offtake', 'unclassified', self.user.pk, 'Call', 'Site A\n\nSite B'))
        self.assertEqual(same.notes, 'Context\n\nMore context')
        self.assertEqual(Organization.objects.get(name='Supply Company').stage_id, 'on-hold')
        self.assertEqual(self.client.post(f'/api/workbook-imports/{batch["id"]}/commit/', {}, format='json').status_code, 200)
        self.assertEqual(Opportunity.objects.count(), 4)
        self.assertEqual(User.objects.count(), 2)  # Source owners never become login accounts.
        exported = self.client.get('/api/export/backup/')
        self.assertEqual(exported.status_code, 200)
        from openpyxl import load_workbook
        from .import_tables import measured
        book = load_workbook(io.BytesIO(exported.content), read_only=True)
        self.assertEqual(measured(book['Opportunities']).max_row, 5)
        self.assertGreater(measured(book['Import rows']).max_row, 20)

    def test_reimport_updates_existing_records_from_current_crm_values(self):
        first = self.preview(self.inspect())
        self.client.post(f'/api/workbook-imports/{first["id"]}/commit/', {}, format='json')
        # Changes made in the CRM after the first import.
        Organization.objects.filter(name='Same Company').update(record_type='')
        Organization.objects.filter(name='Capital Company').update(stage_id='engaged', market='PJM')
        Contact.objects.filter(name='One').update(job_title='')
        batch = self.preview(self.inspect(extra=True))
        organizations = {r['name']: r for r in self.client.get(f'/api/workbook-imports/{batch["id"]}/?kind=organizations').data['records']}
        self.assertEqual({name: r['action'] for name, r in organizations.items()}, {'Same Company': 'update', 'Supply Company': 'skip', 'Capital Company': 'update'})
        self.assertEqual(organizations['Same Company']['changes']['record_type'], {'label': 'Record Type', 'from': '', 'to': 'Offtake'})
        self.assertEqual(organizations['Capital Company']['changes'], {'stage': {'label': 'Stage', 'from': 'Engaged', 'to': 'Not Interested'}})
        contacts = {r['name']: r['action'] for r in self.client.get(f'/api/workbook-imports/{batch["id"]}/?kind=contacts').data['records']}
        self.assertEqual(contacts, {'One': 'update', 'Two': 'skip', 'Three': 'skip'})
        self.assertEqual(batch['counts']['activities'], {'create': 1})
        result = self.client.post(f'/api/workbook-imports/{batch["id"]}/commit/', {}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        capital = Organization.objects.get(name='Capital Company')
        self.assertEqual((capital.stage_id, capital.market, capital.version), ('not-interested', 'PJM', 2))
        self.assertEqual(Organization.objects.get(name='Same Company').record_type, 'Offtake')
        self.assertEqual(Contact.objects.get(name='One').job_title, 'Director')
        self.assertEqual((Organization.objects.count(), Contact.objects.count(), Activity.objects.count()), (3, 3, 2))
        from .models import StageHistory, AuditEvent
        self.assertTrue(StageHistory.objects.filter(organization=capital, stage_id='not-interested').exists())
        self.assertTrue(AuditEvent.objects.filter(organization=capital, action='organizations.import_updated').exists())

    def test_bad_link_blocks_entire_commit_and_other_users_cannot_read_source(self):
        batch = self.preview(self.inspect(bad_link=True))
        self.assertEqual(batch['error_count'], 1)
        self.assertEqual(self.client.post(f'/api/workbook-imports/{batch["id"]}/commit/', {}, format='json').status_code, 400)
        self.assertEqual(Organization.objects.count(), 0)
        other = User.objects.create_user('other-importer', email='importer@example.invalid', approved=True, role='contributor')
        self.client.force_login(other)
        self.assertEqual(self.client.get(f'/api/workbook-imports/{batch["id"]}/').status_code, 404)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(f'/api/workbook-imports/{batch["id"]}/').status_code, 403)

    def test_changed_database_requires_new_preview_and_bad_mapping_is_rejected(self):
        batch = self.preview(self.inspect())
        Organization.objects.create(name='Same Company', owner=self.user, created_by=self.user, updated_by=self.user)
        self.assertEqual(self.client.post(f'/api/workbook-imports/{batch["id"]}/commit/', {}, format='json').status_code, 409)
        self.assertEqual(Opportunity.objects.count(), 0)
        mapping = batch['mapping']; mapping['stage_mapping']['S0'] = ['not a stage']
        self.assertEqual(self.client.post(f'/api/workbook-imports/{batch["id"]}/preview/', {'mapping': mapping}, format='json').status_code, 400)

    def test_later_upload_preserves_existing_discussions_and_contacts(self):
        first = self.preview(self.inspect())
        self.assertEqual(self.client.post(f'/api/workbook-imports/{first["id"]}/commit/', {}, format='json').status_code, 200)
        original = Opportunity.objects.get(external_id='ORG-1')
        original.portfolio = 'channel_partnerships'; original.save()
        later = self.preview(self.inspect(extra=True))
        self.assertEqual(later['counts']['opportunities'], {'skip': 4})
        self.assertEqual(self.client.post(f'/api/workbook-imports/{later["id"]}/commit/', {}, format='json').status_code, 200)
        original.refresh_from_db()
        self.assertEqual(original.portfolio, 'channel_partnerships')
        self.assertEqual((Opportunity.objects.count(), Contact.objects.count(), Activity.objects.count()), (4, 3, 2))

    def test_missing_historical_owner_is_not_credited_to_importer(self):
        batch = self.preview(self.inspect(blank_owner=True))
        self.assertEqual(self.client.post(f'/api/workbook-imports/{batch["id"]}/commit/', {}, format='json').status_code, 200)
        activity = Activity.objects.get()
        self.assertIsNone(activity.performed_by_id)
        self.assertEqual(activity.legacy_actor, 'Unassigned (Imported)')
        self.assertEqual(self.client.get('/api/dashboard/?scope=mine').data['emails'], 0)
        self.assertEqual(self.client.get('/api/dashboard/?scope=team').data['emails'], 1)


class UploadDetectionTests(TestCase):
    """One upload box: the file decides the import path; every guess is reviewable."""
    def setUp(self):
        self.user = User.objects.create_user('upload-writer', email='writer@example.invalid', first_name='Writer', last_name='Person', approved=True, role='contributor')
        self.client = APIClient(); self.client.force_login(self.user)

    def upload(self, name, data, **fields):
        return self.client.post('/api/imports/upload/', {'file': SimpleUploadedFile(name, data), **fields}, format='multipart')

    def test_commercial_workbook_is_recognised_by_its_sheets(self):
        result = self.upload('master.xlsx', WorkbookImportTests.file(self).read())
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(result.data['format'], 'commercial_workbook')
        self.assertEqual(result.data['source'], 'Commercial Workbook')
        self.assertEqual(result.data['source_counts']['Deal Tracker'], 4)

    def test_mismatched_sheet_is_detected_matched_and_keeps_extra_columns(self):
        text = 'Q4 outreach list\n\nCompany Name,Company Website URL,Sector,Lead,Status,Reply Due,Random Column\nAcme Power,acme.example,Utilities,Writer Person,Engaged,11/30/2026,keep me\nBeta Grid,,Data centers,Someone Else,,not a date,\n'
        result = self.upload('Q4 list.csv', text.encode())
        self.assertEqual(result.status_code, 201, result.data)
        data = result.data
        self.assertEqual((data['format'], data['entity'], data['detected_entity'], data['header_row'], data['source']), ('table', 'organizations', 'organizations', 3, 'Q4 list'))
        columns = data['mapping']['columns']
        self.assertEqual(columns, {'name': ['Company Name'], 'website': ['Company Website URL'], 'segment': ['Sector'], 'lead': ['Lead'], 'stage': ['Status'], 'follow_up_date': ['Reply Due']})
        preview = self.client.post(f"/api/imports/{data['id']}/preview/", {'mapping': columns, 'default_owner': self.user.pk}, format='json')
        self.assertEqual([r['action'] for r in preview.data['plan']], ['create', 'create'], preview.data['plan'])
        commit = self.client.post(f"/api/imports/{data['id']}/commit/", {}, format='json')
        self.assertEqual(commit.data['result_count'], 2, commit.data)
        acme, beta = Organization.objects.get(name='Acme Power'), Organization.objects.get(name='Beta Grid')
        self.assertEqual((acme.lead, acme.segment, str(acme.follow_up_date), acme.stage_id), (self.user, 'Utilities', '2026-11-30', 'engaged'))
        self.assertEqual((acme.legacy_fields, acme.website), ({'Random Column': 'keep me'}, 'https://acme.example'))
        self.assertEqual((beta.lead, beta.legacy_lead, beta.follow_up_date), (None, 'Someone Else', None))
        self.assertEqual(beta.legacy_fields['Reply Due'], 'not a date')
        # The next file with the same columns reuses the mapping confirmed above.
        again = self.upload('Q4 list v2.csv', text.replace('Acme Power', 'Gamma Power').encode())
        self.assertTrue(again.data['remembered'])
        self.assertEqual(again.data['mapping']['columns'], columns)

    def test_contacts_and_correspondence_are_detected_and_can_be_overridden(self):
        contacts = self.upload('people.csv', b'Full Name,Company,Work Email,Title\nAda,Acme,ada@example.invalid,CEO\n')
        self.assertEqual(contacts.data['entity'], 'contacts', contacts.data)
        self.assertEqual(contacts.data['mapping']['columns']['email'], ['Work Email'])
        log = self.upload('log.csv', b'Date,Company,Type,Notes\n2026-11-01T10:00:00Z,Acme,Call,Intro\n')
        self.assertEqual(log.data['entity'], 'activities')
        forced = self.upload('log.csv', b'Date,Company,Type,Notes\n2026-11-01T10:00:00Z,Acme,Call,Intro\n', entity='organizations')
        self.assertEqual((forced.data['entity'], forced.data['detected_entity']), ('organizations', 'activities'))

    def test_existing_records_are_updated_not_added_again(self):
        acme = Organization.objects.create(name='Acme Power', segment='Utilities', notes='Met at conference.', legacy_fields={'Region': 'South'},
                                           owner=self.user, created_by=self.user, updated_by=self.user)
        from .models import Contact
        Contact.objects.create(organization=acme, name='Ada', email='ada@example.invalid', created_by=self.user, updated_by=self.user)
        text = 'Company,Website,Sector,Notes,Tier,Owner Region\nAcme Power Inc.,acme.example,Data centers,,,North\nNew Co,,,,1,\n'
        data = self.upload('targets.csv', text.encode()).data
        columns = data['mapping']['columns']
        preview = self.client.post(f"/api/imports/{data['id']}/preview/", {'mapping': columns, 'default_owner': self.user.pk}, format='json').data
        acme_row, new_row = preview['plan']
        self.assertEqual((acme_row['action'], acme_row['match']['name'], acme_row['match']['possible'], acme_row['match']['reason']), ('update', 'Acme Power', True, 'Similar name'))
        self.assertEqual({k: (v['from'], v['to']) for k, v in acme_row['changes'].items()},
                         {'website': ('', 'https://acme.example'), 'segment': ('Utilities', 'Data centers'), 'legacy_fields': ('', 'Owner Region')})
        self.assertEqual(new_row['action'], 'create')
        # The reviewer can say a near match is a different company.
        separate = self.client.post(f"/api/imports/{data['id']}/preview/", {'mapping': columns, 'default_owner': self.user.pk, 'separate': [2]}, format='json').data
        self.assertEqual([r['action'] for r in separate['plan']], ['create', 'create'])
        self.client.post(f"/api/imports/{data['id']}/preview/", {'mapping': columns, 'default_owner': self.user.pk}, format='json')
        commit = self.client.post(f"/api/imports/{data['id']}/commit/", {}, format='json')
        self.assertEqual(commit.data['result_count'], 2, commit.data)
        acme.refresh_from_db()
        self.assertEqual((acme.website, acme.segment, acme.notes, acme.legacy_fields), ('https://acme.example', 'Data centers', 'Met at conference.', {'Region': 'South', 'Owner Region': 'North'}))
        self.assertEqual(Organization.objects.count(), 2)
        # The same rows again change nothing.
        again = self.upload('targets again.csv', text.encode()).data
        plan = self.client.post(f"/api/imports/{again['id']}/preview/", {'mapping': again['mapping']['columns'], 'default_owner': self.user.pk}, format='json').data['plan']
        self.assertEqual([(r['action'], r['messages']) for r in plan], [('skip', ['Already up to date.'])] * 2)
        # Contacts match by email at the organization and gain the missing title.
        people = self.upload('people.csv', b'Full Name,Company,Email,Title\nAda L,Acme Power,ADA@example.invalid,CEO\n').data
        plan = self.client.post(f"/api/imports/{people['id']}/preview/", {'mapping': people['mapping']['columns'], 'default_owner': self.user.pk}, format='json').data['plan']
        self.assertEqual((plan[0]['action'], sorted(plan[0]['changes'])), ('update', ['job_title', 'name']))

    def test_multi_sheet_workbook_asks_which_sheet(self):
        from openpyxl import Workbook
        book = Workbook(); book.active.title = 'Targets'; book.active.append(['Name']); book.active.append(['Acme'])
        other = book.create_sheet('People'); other.append(['Name', 'Email']); other.append(['Ada', 'ada@example.invalid'])
        book.create_sheet('Empty')
        buffer = io.BytesIO(); book.save(buffer)
        first = self.upload('book.xlsx', buffer.getvalue())
        self.assertEqual((first.data['format'], first.data['sheets']), ('choose_sheet', ['Targets', 'People']))
        chosen = self.upload('book.xlsx', buffer.getvalue(), worksheet='Targets')
        self.assertEqual((chosen.status_code, chosen.data['worksheet'], chosen.data['row_count']), (201, 'Targets', 1))


class ImportTableTests(TestCase):
    def test_title_rows_and_offset_columns_do_not_discard_table_data(self):
        from .import_tables import read_table
        headers, rows = read_table(b'Workbook title\n\n,,Name,Notes\n,,Example,Original context\n', '.csv', header_row=3)
        self.assertEqual(headers, ['Name', 'Notes'])
        self.assertEqual(rows, [['Example', 'Original context']])

    def test_formulas_require_explicit_cached_mode_and_dates_are_iso_values(self):
        from openpyxl import Workbook
        from zipfile import ZipFile, ZIP_DEFLATED
        from datetime import datetime
        from rest_framework.exceptions import ValidationError
        from .import_tables import read_table
        book = Workbook(); sheet = book.active
        for col, label in enumerate(['Name', 'Score', 'Date'], 3): sheet.cell(3, col, label)
        sheet.cell(4, 3, 'Example'); sheet.cell(4, 4, '=1+1'); sheet.cell(4, 5, datetime(2026, 11, 18))
        buffer = io.BytesIO(); book.save(buffer)
        with self.assertRaises(ValidationError): read_table(buffer.getvalue(), '.xlsx', header_row=3)
        # Simulate Excel's saved formula cache without executing any formula.
        output = io.BytesIO()
        with ZipFile(buffer) as source, ZipFile(output, 'w', ZIP_DEFLATED) as target:
            for item in source.infolist():
                value = source.read(item.filename)
                if item.filename == 'xl/worksheets/sheet1.xml':
                    from xml.etree import ElementTree as ET
                    tree = ET.fromstring(value)
                    ns = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
                    cell = next(c for c in tree.iter(ns+'c') if c.attrib['r'] == 'D4')
                    cached = cell.find(ns+'v')
                    if cached is None: cached = ET.SubElement(cell, ns+'v')
                    cached.text = '2'
                    value = ET.tostring(tree)
                target.writestr(item, value)
        headers, rows = read_table(output.getvalue(), '.xlsx', header_row=3, formula_mode='cached')
        self.assertEqual(rows[0], ['Example', '2', '2026-11-18T00:00:00'])



class DeletionTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user('del-admin', email='del-admin@example.invalid', approved=True, role='administrator')
        self.writer = User.objects.create_user('del-writer', email='del-writer@example.invalid', approved=True, role='contributor')
        self.other = User.objects.create_user('del-other', email='del-other@example.invalid', approved=True, role='contributor')
        self.viewer = User.objects.create_user('del-viewer', email='del-viewer@example.invalid', approved=True, role='viewer')
        self.client = APIClient(); self.client.force_login(self.writer)
        made = {'created_by': self.writer, 'updated_by': self.writer}
        self.org = Organization.objects.create(name='Delete Me Co', owner=self.writer, **made)
        self.contact = Contact.objects.create(organization=self.org, name='Dana', email='dana@example.invalid', **made)
        self.deal = Opportunity.objects.create(organization=self.org, title='Plant', stage_id='engaged', lead=self.writer, **made)
        self.call = Activity.objects.create(organization=self.org, opportunity=self.deal, author=self.writer, activity_type='call', occurred_at=timezone.now(), notes='Deal call', request_id=uuid.uuid4())
        self.note = Activity.objects.create(organization=self.org, author=self.writer, activity_type='note', occurred_at=timezone.now(), notes='Company note', request_id=uuid.uuid4())
        from .models import NextAction
        NextAction.objects.create(organization=self.org, activity=self.call, assigned_to=self.writer, title='Follow up', due_date=timezone.localdate(), request_id=uuid.uuid4(), **made)

    def delete(self, kind, pk):
        return self.client.post('/api/deletions/', {'kind': kind, 'id': str(pk)}, format='json')

    def visible(self):
        return (self.client.get('/api/organizations/').data['count'], self.client.get('/api/contacts/').data['count'], self.client.get('/api/opportunities/').data['count'],
                self.client.get('/api/activities/').data['count'], self.client.get('/api/actions/?status=all').data['count'])

    def test_organization_delete_cascades_hides_everywhere_and_restores_together(self):
        preview = self.client.get(f'/api/deletions/preview/?kind=organization&id={self.org.pk}').data
        self.assertEqual((preview['counts'], preview['allowed']), ({'contacts': 1, 'opportunities': 1, 'activities': 2, 'next_steps': 1}, True))
        for user in [self.other, self.viewer]:
            self.client.force_login(user)
            self.assertEqual(self.delete('organization', self.org.pk).status_code, 403)
        self.client.force_login(self.writer)
        self.assertEqual(self.visible(), (1, 1, 1, 2, 1))
        self.assertEqual(self.delete('organization', self.org.pk).status_code, 201)
        self.assertEqual(self.visible(), (0, 0, 0, 0, 0))
        self.assertEqual(self.client.get(f'/api/organizations/{self.org.pk}/').status_code, 404)
        self.assertEqual(self.client.get('/api/search/?q=delete').data['organizations'], [])
        self.assertEqual(self.client.get('/api/dashboard/?scope=team').data['tracked_records'], 0)
        self.assertEqual(self.client.get('/api/deletions/').status_code, 403)
        self.client.force_login(self.admin)
        [batch] = self.client.get('/api/deletions/').data
        self.assertEqual((batch['kind'], batch['label'], batch['deleted_by']), ('organization', 'Delete Me Co', 'del-writer'))
        self.client.force_login(self.writer)
        self.assertEqual(self.client.post(f"/api/deletions/{batch['id']}/restore/").status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(f"/api/deletions/{batch['id']}/restore/").status_code, 200)
        self.assertEqual(self.visible(), (1, 1, 1, 2, 1))
        self.assertEqual(self.client.get('/api/deletions/').data, [])

    def test_child_deletes_respect_parents_interactions_and_emails(self):
        self.assertIsNotNone(self.client.get(f'/api/opportunities/{self.deal.pk}/').data['last_interaction'])
        self.assertEqual(self.delete('activity', self.call.pk).status_code, 201)
        self.assertIsNone(self.client.get(f'/api/opportunities/{self.deal.pk}/').data['last_interaction'])
        self.assertEqual(self.client.get(f'/api/actions/?opportunity={self.deal.pk}').data['count'], 0)
        self.assertEqual(self.delete('contact', self.contact.pk).status_code, 201)
        replacement = self.client.post('/api/contacts/', {'organization': str(self.org.pk), 'name': 'New Dana', 'email': 'DANA@example.invalid'}, format='json')
        self.assertEqual(replacement.status_code, 201, replacement.data)
        self.assertEqual(self.delete('opportunity', self.deal.pk).status_code, 201)
        self.client.force_login(self.admin)
        self.assertEqual(self.delete('organization', self.org.pk).status_code, 201)
        batches = {b['kind']: b['id'] for b in self.client.get('/api/deletions/').data}
        blocked = self.client.post(f"/api/deletions/{batches['activity']}/restore/")
        self.assertEqual((blocked.status_code, blocked.data['detail']), (409, 'Restore the organization "Delete Me Co" first.'))
        self.assertEqual(self.client.post(f"/api/deletions/{batches['organization']}/restore/").status_code, 200)
        self.assertEqual(self.client.post(f"/api/deletions/{batches['activity']}/restore/").status_code, 409)
        self.assertEqual(self.client.post(f"/api/deletions/{batches['opportunity']}/restore/").status_code, 200)
        self.assertEqual(self.client.post(f"/api/deletions/{batches['activity']}/restore/").status_code, 200)
        self.assertEqual(self.client.get(f'/api/actions/?opportunity={self.deal.pk}').data['count'], 1)
        clash = self.client.post(f"/api/deletions/{batches['contact']}/restore/")
        self.assertEqual(clash.status_code, 409)


class WorkbookContactNameTests(WorkbookImportTests):
    def test_activity_contact_written_as_a_name_links_to_the_contact(self):
        # The Activity Log may name the contact rather than give their email, as the workbook's own lookup allows.
        batch = self.preview(self.inspect(contact='One'))
        self.client.post(f'/api/workbook-imports/{batch["id"]}/commit/', {}, format='json')
        self.assertEqual(Activity.objects.get().contact.name, 'One')

    def channel_round_trip(self, channel, kind):
        from openpyxl import load_workbook
        batch = self.preview(self.inspect(channel=channel))
        self.client.post(f'/api/workbook-imports/{batch["id"]}/commit/', {}, format='json')
        activity = Activity.objects.get()
        self.assertEqual(activity.activity_type, kind)
        # Like the workbook's First Touch, any logged channel is a touch.
        self.assertIsNotNone(self.client.get(f'/api/organizations/{activity.organization_id}/').data['first_touch'])
        book = load_workbook(io.BytesIO(self.client.get('/api/export/').content), read_only=True)
        self.assertEqual(list(book['Activity Log'].iter_rows(min_row=9, values_only=True))[0][7].lower(), channel.lower())

    def test_conference_channel(self):
        self.channel_round_trip('Conference', 'conference')

    def test_intro_channel(self):
        self.channel_round_trip('Intro', 'intro')

    def test_prior_record_channel(self):
        self.channel_round_trip('Prior record', 'prior_record')
