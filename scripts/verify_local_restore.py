"""Dump development data and restore into a newly created disposable database."""
import json
from pathlib import Path
import secrets
import subprocess

root = Path(__file__).resolve().parent.parent
env = dict(line.split('=', 1) for line in (root / '.env').read_text().splitlines() if line and not line.startswith('#'))
if env.get('APP_ENV') != 'development':
    raise SystemExit('This rehearsal is only for local development.')
user, source = env['POSTGRES_USER'], env['POSTGRES_DB']
target = 'crm_restore_' + secrets.token_hex(6)
prefix = ['docker', 'compose', 'exec', '-T', 'db']


def run(args, data=None):
    result = subprocess.run(prefix + args, input=data, capture_output=True, cwd=root)
    if result.returncode:
        raise RuntimeError('PostgreSQL restore rehearsal command failed; inspect local database logs.')
    return result.stdout


tables = {
    'organizations': 'crm_organization', 'contacts': 'crm_contact',
    'next_actions': 'crm_nextaction', 'activities': 'crm_activity',
    'stage_history': 'crm_stagehistory', 'audit_events': 'crm_auditevent',
    'import_batches': 'crm_importbatch', 'source_references': 'crm_externalreference',
    'email_intake': 'crm_emailintake', 'users': 'identity_user',
    'report_attachments': 'crm_reportattachment', 'report_deliveries': 'crm_reportdelivery',
    'report_participants': 'crm_activity_participants', 'internal_attendees': 'crm_activity_internal_attendees',
    'imported_records': 'crm_importedrecord',
}
query = 'SELECT ' + ', '.join('(SELECT count(*) FROM ' + table + ')' for table in tables.values()) + ';'
before = run(['psql', '-U', user, '-d', source, '-At', '-c', query]).strip()
attachment_query = "SELECT COALESCE(string_agg(id::text || ':' || md5(content), ',' ORDER BY id), '') FROM crm_reportattachment;"
attachment_before = run(['psql', '-U', user, '-d', source, '-At', '-c', attachment_query]).strip()
dump = run(['pg_dump', '-U', user, '-d', source, '--format=custom', '--no-owner', '--no-privileges'])
run(['createdb', '-U', user, target])
try:
    run(['pg_restore', '-U', user, '-d', target, '--no-owner', '--no-privileges'], dump)
    after = run(['psql', '-U', user, '-d', target, '-At', '-c', query]).strip()
    if before != after:
        raise RuntimeError('Restored counts do not match the source.')
    if attachment_before != run(['psql', '-U', user, '-d', target, '-At', '-c', attachment_query]).strip():
        raise RuntimeError('Restored attachment bytes do not match the source.')
    # Verify restored schema constraints/relationships are present and enforced.
    invalid = subprocess.run(prefix + ['psql', '-U', user, '-d', target, '-v', 'ON_ERROR_STOP=1', '-c', "BEGIN; UPDATE crm_organization SET owner_id=-99999; COMMIT;"], capture_output=True, cwd=root)
    if invalid.returncode == 0:
        raise RuntimeError('Restored foreign-key check did not reject an invalid owner.')
    result = {'status': 'passed', 'counts': dict(zip(tables.keys(), map(int, after.decode().split('|')))), 'foreign_key_check': 'passed', 'attachment_bytes_check': 'passed'}
    output = root / 'output' / 'local-restore.json'
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2))
    print(json.dumps(result))
finally:
    # Only the uniquely named database created by this run is removed.
    run(['dropdb', '-U', user, target])
