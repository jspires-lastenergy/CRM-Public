import {expect, test, type Page} from '@playwright/test';

// The main workflows on the isolated copy (fictional demo data from seed_demo). Each test makes its own records.
const unique = (label: string) => `${label} ${Date.now()}`;
const dialog = (page: Page) => page.locator('dialog[open]');
// The CRM's dropdowns are buttons that open a list of options.
async function choose(scope: Page | ReturnType<typeof dialog>, page: Page, label: string, option: string) {
  await scope.getByRole('combobox', {name: label}).click();
  await page.getByRole('option', {name: option, exact: true}).click();
}
const save = (page: Page) => dialog(page).locator('.form-actions button.primary');

async function newOrganization(page: Page, name: string) {
  await page.goto('/#deal-tracker');
  await page.getByRole('button', {name: '+ New Organization'}).click();
  await dialog(page).getByLabel('Counterparty').fill(name);
  await dialog(page).getByLabel('Record Type').fill('Offtake');
  await dialog(page).getByLabel('Status').fill('Active');
  await save(page).click();
  // If the form stays open, report its message rather than a bare timeout.
  const heading = page.getByRole('heading', {level: 1, name});
  await heading.or(dialog(page).getByRole('alert')).first().waitFor();
  expect(await dialog(page).getByRole('alert').allInnerTexts()).toEqual([]);
  await expect(heading).toBeVisible();
}

test('Deal Tracker shows the Commercial Workbook columns in order', async ({page}) => {
  await page.goto('/#deal-tracker');
  await expect(page.locator('.deal-tracker-table tbody tr').first()).toBeVisible();
  const headers = (await page.locator('.deal-tracker-table thead th').allInnerTexts()).map(h => h.replace(/[↑↓]/g, '').trim());
  expect(headers).toEqual(['ID', 'Counterparty', 'Project / Site', 'Record Type', 'Segment', 'Market', 'Tier', 'Lead', 'Support', 'Stage', 'Status', 'Instrument',
    'First Touch', 'Last Interaction', 'Days Since', 'Stale', 'Outreach Level', 'Sent', 'Reply', 'Meeting', 'NDA', 'Site Screen', 'Next Step', 'Reply Due',
    'Overdue', 'Email Format (confidence)', 'Company Context', 'Notes & Key Blocker']);
  await page.goto('/#contacts');
  await expect(page.locator('.contacts-table thead th').first()).toHaveText('Account ID');
  await page.goto('/#activity-log');
  await expect(page.locator('.activity-log-table tbody tr').first()).toBeVisible();
  const log = await page.locator('.activity-log-table thead th').allInnerTexts();
  expect(log.slice(0, 10)).toEqual(['Date', 'Account ID', 'Counterparty', 'Owner', 'Contact', 'Channel', 'Milestone', 'Ms #', 'Summary / Outcome', 'Next Step Agreed']);
});

test('a logged meeting moves the outreach columns, and the activity can be edited', async ({page}) => {
  const name = unique('E2E Offtake');
  await newOrganization(page, name);
  const id = (await page.locator('.heading-meta .muted').first().innerText()).trim();
  expect(id).toMatch(/^ORG-\d+$/);

  await page.getByRole('button', {name: '+ Log Activity'}).click();
  await choose(dialog(page), page, 'Channel', 'Meeting');
  await dialog(page).getByLabel('Milestone (Optional)').fill('Meeting');
  // A meeting needs an external attendee; add one from the form.
  await dialog(page).getByRole('button', {name: '+ Add Contact'}).click();
  await dialog(page).getByLabel('New Contact Name').fill(unique('Sam Attendee'));
  await dialog(page).getByLabel('Summary / Outcome').fill('Walked through the site screen.');
  await save(page).click();
  await expect(dialog(page)).toHaveCount(0);

  // The organization's Outreach section and its Deal Tracker row follow the workbook's formulas.
  const outreach = page.locator('section', {has: page.getByRole('heading', {name: 'Outreach'})});
  await expect(outreach.locator('dd').nth(4)).toHaveText('3');
  await page.goto('/#deal-tracker?q=' + encodeURIComponent(name));
  const row = page.locator('.deal-tracker-table tbody tr', {hasText: name});
  const cells = row.locator('td');
  await expect(cells.nth(0)).toHaveText(id);
  await expect(cells.nth(16)).toHaveText('3');                      // Outreach Level
  for (const i of [17, 18, 19]) await expect(cells.nth(i)).toContainText('✓');  // Sent, Reply, Meeting
  await expect(cells.nth(20)).not.toContainText('✓');                // NDA

  await page.goto('/#activity-log?q=' + encodeURIComponent(name));
  const entry = page.locator('.activity-log-table tbody tr', {hasText: name});
  await expect(entry.locator('td').nth(6)).toHaveText('Meeting');
  await expect(entry.locator('td').nth(7)).toHaveText('3');
  await entry.getByRole('button', {name: 'View'}).click();
  await page.getByRole('button', {name: 'Edit'}).click();
  await dialog(page).getByLabel('Summary / Outcome').fill('Walked through the site screen; NDA next.');
  await save(page).click();
  await expect(page.locator('.activity-log-table')).toContainText('NDA next.');
});

test('outreach to a new company is logged by creating it from the Organization box', async ({page}) => {
  const name = unique('E2E Quick Org');
  await page.goto('/#activity-log');
  await page.getByRole('button', {name: '+ Log Activity'}).click();
  await dialog(page).getByRole('combobox', {name: 'Organization'}).fill(name);
  await page.getByRole('option', {name: `+ Create Organization “${name}”`}).click();
  await choose(dialog(page), page, 'Channel', 'Email');
  await dialog(page).getByLabel('Summary / Outcome').fill('First cold email.');
  await save(page).click();
  await expect(dialog(page)).toHaveCount(0);
  await page.goto('/#deal-tracker?q=' + encodeURIComponent(name));
  await expect(page.locator('.deal-tracker-table tbody tr', {hasText: name})).toBeVisible();
  // A bare domain is accepted as the website.
  await page.getByRole('link', {name}).click();
  await page.getByRole('button', {name: 'Edit'}).first().click();
  await dialog(page).getByText('More Details').click();
  await dialog(page).getByLabel('Website').fill('intelliflex.io');
  await save(page).click();
  await expect(dialog(page)).toHaveCount(0);
  await expect(page.getByRole('link', {name: 'intelliflex.io', exact: true})).toHaveAttribute('href', 'https://intelliflex.io');
});

test('a contact added on an organization appears on Contacts with the account lead as Owner', async ({page}) => {
  const org = unique('E2E Contacts');
  await newOrganization(page, org);
  await page.getByRole('button', {name: '+ New Contact'}).click();
  const person = unique('Pat Example');
  await dialog(page).getByLabel('Name', {exact: true}).fill(person);
  await dialog(page).getByLabel('Function').fill('Procurement');
  await save(page).click();
  await expect(dialog(page)).toHaveCount(0);
  await page.goto('/#contacts?q=' + encodeURIComponent(person));
  const row = page.locator('.contacts-table tbody tr', {hasText: person});
  await expect(row).toContainText(org);
  await expect(row.locator('td').nth(3)).toHaveText('Robin Ellis');  // Owner = the account's Lead (the creating admin)
  await expect(row).toContainText('Procurement');
});

test('an email accepted from Email Staging is logged with its milestone and its owner', async ({page}) => {
  const org = unique('E2E Email');
  await newOrganization(page, org);
  await page.goto('/#emails');
  const subject = unique('Pilot reply');
  const copied = `ada.lane.${Date.now()}@prospect.example`;
  const eml = [`From: Ada <ada@customer.example>`, `To: crm@example.invalid`, `Cc: "Lane, Ada" <${copied}>`, `Date: ${new Date().toUTCString()}`, `Subject: ${subject}`,
    `Message-ID: <${Date.now()}@customer.example>`, `Content-Type: text/plain; charset=utf-8`, ``, `Happy to meet next week.`].join('\r\n');
  await page.getByLabel('Saved Email (.eml or .msg)').setInputFiles({name: 'reply.eml', mimeType: 'message/rfc822', buffer: Buffer.from(eml)});
  await page.getByRole('button', {name: 'Review Message'}).click();
  await expect(page.getByRole('heading', {level: 1, name: subject})).toBeVisible();
  await expect(page.getByText('Owner in the Activity Log: Robin Ellis')).toBeVisible();
  // The same fields, in the same words, as Log Activity.
  await page.getByRole('combobox', {name: 'Organization'}).fill(org);
  await page.getByRole('option', {name: new RegExp(org)}).click();
  await choose(page, page, 'Channel', 'Email');
  await page.getByLabel('Milestone (Optional)').fill('Reply');
  // Someone on the email who is not yet in the CRM is added as the contact in one click, name and address filled in.
  await page.getByRole('button', {name: `+ Add Ada Lane (${copied})`}).click();
  await expect(page.getByLabel('New Contact Name')).toHaveValue('Ada Lane');
  await expect(page.getByLabel('Email', {exact: true})).toHaveValue(copied);
  const person = unique('Ada Lane');
  await page.getByLabel('New Contact Name').fill(person);
  await expect(page.getByLabel('Summary / Outcome')).toHaveValue('Happy to meet next week.');
  await page.getByRole('button', {name: 'Accept into CRM'}).click();
  await expect(page.getByText('Message accepted.')).toBeVisible();
  await page.goto('/#contacts?q=' + encodeURIComponent(person));
  await expect(page.locator('.contacts-table tbody tr', {hasText: person})).toContainText(org);
  await page.goto('/#deal-tracker?q=' + encodeURIComponent(org));
  const cells = page.locator('.deal-tracker-table tbody tr', {hasText: org}).locator('td');
  await expect(cells.nth(16)).toHaveText('2');  // Outreach Level: Reply
  await page.goto('/#activity-log?q=' + encodeURIComponent(org));
  // The Activity Log can take a few seconds to load on the CI machine.
  const logged = page.locator('.activity-log-table tbody tr', {hasText: org});
  await expect(logged).toBeVisible({timeout: 15_000});
  await expect(logged.locator('td').nth(3)).toHaveText('Robin Ellis');
});

test('a dismissed email can be restored, and an administrator can delete it for good', async ({page}) => {
  const subject = unique('Dismiss me');
  const eml = [`From: Ada <ada@customer.example>`, `To: crm@example.invalid`, `Date: ${new Date().toUTCString()}`, `Subject: ${subject}`,
    `Message-ID: <${Date.now()}.dismiss@customer.example>`, `Content-Type: text/plain; charset=utf-8`, ``, `Not for the CRM.`].join('\r\n');
  await page.goto('/#emails');
  await page.getByLabel('Saved Email (.eml or .msg)').setInputFiles({name: 'dismiss.eml', mimeType: 'message/rfc822', buffer: Buffer.from(eml)});
  await page.getByRole('button', {name: 'Review Message'}).click();
  await page.getByRole('button', {name: 'Dismiss'}).click();
  await expect(page.getByText(/^Dismissed by Robin Ellis/)).toBeVisible();
  await page.getByRole('button', {name: 'Restore to Email Staging'}).click();
  await expect(page.getByRole('button', {name: 'Accept into CRM'})).toBeVisible();
  await page.getByRole('button', {name: 'Dismiss'}).click();
  await page.getByRole('button', {name: 'Delete Permanently'}).click();
  await dialog(page).getByRole('button', {name: 'Delete Permanently'}).click();
  await expect(page).toHaveURL(/#emails$/);
  await expect(page.getByRole('link', {name: subject})).toHaveCount(0);
});

test('pictures in an email are kept and move onto the activity when it is accepted', async ({page}) => {
  const org = unique('E2E Photos');
  await newOrganization(page, org);
  const subject = unique('Site photos');
  const png = Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), Buffer.alloc(2000)]).toString('base64');
  const eml = [`From: Ada <ada@customer.example>`, `To: crm@example.invalid`, `Date: ${new Date().toUTCString()}`, `Subject: ${subject}`,
    `Message-ID: <${Date.now()}.photos@customer.example>`, `MIME-Version: 1.0`, `Content-Type: multipart/mixed; boundary="b1"`, ``,
    `--b1`, `Content-Type: text/plain; charset=utf-8`, ``, `Photos from the site walk.`,
    `--b1`, `Content-Type: image/png`, `Content-Disposition: attachment; filename="site-walk.png"`, `Content-Transfer-Encoding: base64`, ``, png, `--b1--`, ``].join('\r\n');
  await page.goto('/#emails');
  await page.getByLabel('Saved Email (.eml or .msg)').setInputFiles({name: 'photos.eml', mimeType: 'message/rfc822', buffer: Buffer.from(eml)});
  await page.getByRole('button', {name: 'Review Message'}).click();
  await expect(page.getByRole('img', {name: 'site-walk.png'})).toBeVisible();
  await page.getByRole('combobox', {name: 'Organization'}).fill(org);
  await page.getByRole('option', {name: new RegExp('^' + org)}).click();
  await choose(page, page, 'Channel', 'Email');
  await page.getByRole('button', {name: 'Accept into CRM'}).click();
  await expect(page.getByText('Message accepted.')).toBeVisible();
  await page.getByRole('link', {name: 'View Organization'}).click();
  await expect(page.getByRole('link', {name: 'site-walk.png'})).toBeVisible();
});

test('Dashboard has the workbook tables and the Offtake stage filter', async ({page}) => {
  await page.goto('/#dashboard');
  // One view: every lead side by side, so there is no Personal / Team switch.
  await expect(page.getByRole('button', {name: 'Team'})).toHaveCount(0);
  await expect(page.locator('#pipeline-heading')).toHaveText('Offtake Deals by Stage and Lead');
  // Headline numbers and the two charts sit above the tables, scoped by the one Period picker.
  await expect(page.locator('.stat-label')).toHaveText(['Touches', 'Counterparties Reached', 'Two-Way Dialogue', 'Meetings Held', 'Overdue Follow-Ups']);
  await expect(page.getByRole('img', {name: /^Week of /})).toHaveCount(8);
  await expect(page.locator('.funnel-label')).toHaveText(['Reached Out', 'Got a Reply', 'Had a Meeting', 'NDA', 'Site Screen']);
  await expect(page.getByRole('heading', {name: 'Who Has Done What'})).toBeVisible();
  await expect(page.locator('.dashboard-owner-table tfoot')).toContainText('Team');
  await choose(page, page, 'Record Type for Stage Table', 'All Types');
  await expect(page.locator('#pipeline-heading')).toHaveText('Organizations by Stage and Lead');
});

test('Data Transfer downloads the workbook export', async ({page}) => {
  await page.goto('/#data-transfer');
  const download = page.waitForEvent('download');
  await page.getByRole('link', {name: 'Download Excel'}).click();
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/\.xlsx$/);
  const {statSync} = await import('node:fs');
  expect(statSync(await file.path()).size).toBeGreaterThan(5000);  // A real workbook, not an error page.
});

test('Data Transfer imports a sheet in three steps: choose, check, import', async ({page}) => {
  const name = unique('E2E Import');
  await page.goto('/#data-transfer');
  const steps = page.getByRole('list', {name: 'Import Steps'});
  await expect(steps.locator('[aria-current=step]')).toHaveText(/Choose File/);
  // Choosing the file reads it straight away; columns are matched by name. A new website, since organizations also match by domain.
  await page.getByLabel('Choose File to Import').setInputFiles({name: 'organizations.csv', mimeType: 'text/csv', buffer: Buffer.from(`Organization Name,Website,Record Type\n${name},https://${Date.now()}.import.example.invalid,Offtake\n`)});
  await expect(page.getByRole('combobox', {name: 'Import As'})).toContainText('Deal Tracker');
  await expect(steps.locator('[aria-current=step]')).toHaveText(/Check/);
  await page.getByRole('button', {name: 'Check File'}).click();
  // The check says what will happen before anything is saved.
  const results = page.locator('.import-results');
  await expect(results.locator('tbody tr').first()).toContainText('Deal Tracker');
  await expect(results.locator('tbody td').first()).toHaveText('1');
  await expect(steps.locator('[aria-current=step]')).toHaveText(/Import/);
  await page.getByRole('button', {name: 'Import 1 Record'}).click();
  await expect(page.getByText('Import complete.')).toBeVisible();
  await page.goto('/#deal-tracker');
  await page.getByLabel('Search', {exact: true}).fill(name);
  await expect(page.getByRole('link', {name})).toBeVisible();
});

test('administrators see Workbook Names on Manage Access', async ({page}) => {
  await page.goto('/#access');
  await expect(page.getByRole('heading', {name: 'Workbook Names'})).toBeVisible();
});

test('an added user is listed once, as invited, until they sign in', async ({page}) => {
  const email = `invited.${Date.now()}@example.invalid`;
  await page.goto('/#access');
  await page.getByRole('button', {name: '+ Add User'}).click();
  await dialog(page).getByLabel('Company Email').fill(email);
  await save(page).click();
  // No separate list of approved emails: the person appears in the one user table.
  await expect(page.getByRole('heading', {name: 'Approved Emails'})).toHaveCount(0);
  const row = page.locator('tbody tr', {hasText: email});
  await expect(row).toHaveCount(1);
  await expect(row).toContainText('Invited, Not Signed In Yet');
  await row.getByRole('button', {name: 'Remove approval for ' + email}).click();
  await expect(row).toHaveCount(0);
});

test.describe('viewer', () => {
  test.use({storageState: 'state/viewer.json'});
  test('can read but not change records', async ({page}) => {
    await page.goto('/#deal-tracker');
    await expect(page.locator('.deal-tracker-table tbody tr').first()).toBeVisible();
    await expect(page.getByRole('button', {name: '+ New Organization'})).toHaveCount(0);
    await page.goto('/#activity-log');
    await expect(page.getByRole('button', {name: '+ Log Activity'})).toHaveCount(0);
  });
});

test('reduced motion turns off hover animation', async ({page}) => {
  await page.emulateMedia({reducedMotion: 'reduce'});
  await page.goto('/#deal-tracker');
  const duration = await page.getByRole('button', {name: '+ New Organization'}).evaluate(el => getComputedStyle(el).transitionDuration);
  expect(duration.split(',').every(d => parseFloat(d) === 0)).toBeTruthy();
});
