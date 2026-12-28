import {expect, test, type Page} from '@playwright/test';

// Site sweep: every page and every in-app link, as each role, with no errors, failed requests or dead ends.
const PAGES: Record<string, string[]> = {
  admin: ['dashboard', 'deal-tracker', 'contacts', 'activity-log', 'calendar', 'emails', 'data-transfer', 'access', 'deleted'],
  contributor: ['dashboard', 'deal-tracker', 'contacts', 'activity-log', 'calendar', 'emails', 'data-transfer'],
  viewer: ['dashboard', 'deal-tracker', 'contacts', 'activity-log', 'calendar'],
};
const HIDDEN: Record<string, string[]> = {contributor: ['Manage Access'], viewer: ['Email Staging', 'Data Transfer', 'Manage Access']};

function watch(page: Page) {
  const problems: string[] = [];
  page.on('pageerror', e => problems.push('page error: ' + e.message));
  page.on('console', m => { if (m.type() === 'error') problems.push('console: ' + m.text()); });
  page.on('response', r => { if (r.status() >= 400) problems.push(`${r.status()} ${r.request().method()} ${new URL(r.url()).pathname}`); });
  return problems;
}

async function settle(page: Page) {
  await page.waitForLoadState('networkidle');
  await expect(page.locator('h1').first()).toBeVisible();
  await expect(page.getByRole('heading', {name: 'Page Unavailable'})).toHaveCount(0);
}

for (const role of Object.keys(PAGES)) {
  test.describe(`sweep as ${role}`, () => {
    test.use({storageState: `state/${role}.json`});

    test('every menu page loads cleanly and the menu matches the role', async ({page}) => {
      const problems = watch(page);
      await page.goto('/#dashboard');
      await settle(page);
      const menu = (await page.locator('nav[aria-label="Main"] a').allInnerTexts()).map(t => t.trim());
      for (const hidden of HIDDEN[role] ?? []) expect(menu, `${role} menu`).not.toContain(hidden);
      for (const key of PAGES[role]) {
        await page.goto('/#' + key);
        await settle(page);
        await expect(page.getByRole('alert').filter({hasText: /\S/}), `#${key} shows an error`).toHaveCount(0);
      }
      expect(problems, `${role}: errors while visiting pages`).toEqual([]);
    });

    test('every in-app link leads somewhere real', async ({page}) => {
      test.setTimeout(240_000);
      const problems = watch(page);
      const seen = new Set<string>();
      const queue: string[] = PAGES[role].map(k => '#' + k);
      // One example of each kind of link (organization, contact, filtered list...), found by following the pages.
      const kind = (href: string) => href.replace(/[0-9a-f]{8}-[0-9a-f-]{27}/gi, ':id').replace(/=[^&]*/g, '=');
      const kinds = new Set<string>();
      while (queue.length) {
        const href = queue.shift()!;
        if (seen.has(href)) continue;
        seen.add(href);
        await page.goto('/' + href);
        await settle(page);
        for (const link of await page.locator('a[href^="#"]').evaluateAll(as => as.map(a => a.getAttribute('href')!))) {
          if (link === '#' || link.startsWith('#join=') || kinds.has(kind(link))) continue;
          kinds.add(kind(link));
          queue.push(link);
        }
      }
      const external = await page.locator('a[href^="http"]').evaluateAll(as => as.map(a => (a as HTMLAnchorElement).href));
      test.info().annotations.push({type: 'visited', description: `${seen.size} links`}, {type: 'external', description: external.join(' ')});
      expect(problems, `${role}: errors while following links`).toEqual([]);
    });
  });
}

// Buttons that change or remove data are left to the workflow tests; everything else is clicked on every page.
const RISKY = /delete|remove|revoke|sign out|disable|enable|unlink|link|archive|accept|reject|discard|dismiss|merge|import|upload|move|save|send|invite|restore|apply|confirm|connect|review|mark/i;

for (const role of Object.keys(PAGES)) {
  test(`every safe button works as ${role}`, async ({browser}) => {
    test.setTimeout(600_000);
    const context = await browser.newContext({storageState: `state/${role}.json`});
    const page = await context.newPage();
    const problems = watch(page);
    await page.goto('/#deal-tracker');
    await settle(page);
    const org = await page.locator('a[href^="#organization/"]').first().getAttribute('href');
    const clicked: string[] = [];
    for (const href of [...PAGES[role].map(k => '#' + k), ...(org ? [org.split('?')[0]] : [])]) {
      await page.goto('/' + href);
      await settle(page);
      const count = await page.locator('main button:visible').count();
      for (let i = 0; i < Math.min(count, 60); i++) {
        if (page.url().split('#')[1] !== href.slice(1)) { await page.goto('/' + href); await settle(page); }
        const button = page.locator('main button:visible').nth(i);
        if (!(await button.count()) || await button.isDisabled()) continue;
        const name = ((await button.getAttribute('aria-label')) || (await button.innerText())).trim().replace(/\s+/g, ' ');
        if (!name || (RISKY.test(name) && !name.startsWith('+'))) continue;
        const before = problems.length;
        await button.click({timeout: 3000}).catch(e => problems.push(`${href} "${name}": could not click (${String(e).split('\n')[0]})`));
        await page.waitForLoadState('networkidle');
        const open = page.locator('dialog[open]');
        if (await open.count()) {
          await expect(open.getByRole('alert').filter({hasText: /\S/}), `${href} "${name}" dialog shows an error`).toHaveCount(0);
          await page.keyboard.press('Escape');
          if (await open.count()) await open.getByRole('button', {name: /cancel|close/i}).first().click().catch(() => {});
        }
        if (problems.length > before) problems.splice(before, 0, `while clicking ${href} "${name}":`);
        clicked.push(`${href} ${name}`);
      }
    }
    test.info().annotations.push({type: 'clicked', description: clicked.join(' | ')});
    console.log(`${role}: clicked ${clicked.length} buttons`);
    expect(problems, `${role}: errors while clicking`).toEqual([]);
    await context.close();
  });
}
