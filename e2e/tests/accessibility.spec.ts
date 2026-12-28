import AxeBuilder from '@axe-core/playwright';
import {expect, test} from '@playwright/test';

// Every page passes the WCAG 2.1 AA checks (colour contrast, labels, names), and no visible text is below 14px.
const PAGES = ['dashboard', 'deal-tracker', 'contacts', 'activity-log', 'calendar', 'emails', 'data-transfer', 'access', 'deleted'];

for (const key of PAGES) {
  test(`#${key} meets the accessibility and text-size rules`, async ({page}) => {
    await page.goto('/#' + key);
    await page.waitForLoadState('networkidle');
    await expect(page.locator('h1').first()).toBeVisible();
    const results = await new AxeBuilder({page}).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).exclude('.environment').analyze();
    expect(results.violations.map(v => `${v.id}: ${v.nodes.slice(0, 3).map(n => n.target.join(' ')).join(', ')}`)).toEqual([]);
    const tiny = await page.evaluate(() => [...document.querySelectorAll('main *, header *')].filter(el => {
      const text = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent!.trim());
      const box = (el as HTMLElement).getBoundingClientRect();
      return text && box.width > 0 && !el.closest('.brand') && parseFloat(getComputedStyle(el).fontSize) < 14;
    }).map(el => `${el.tagName.toLowerCase()}.${el.className}: "${el.textContent!.trim().slice(0, 30)}"`));
    expect(tiny, 'text smaller than 14px').toEqual([]);
  });
}
