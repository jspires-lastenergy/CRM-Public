// Renders backend/identity/assets/crm-overview.html to the PNG attached to welcome emails (600px wide, 2x for sharp text).
import {chromium} from '@playwright/test';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {resolve} from 'node:path';
const html = resolve(fileURLToPath(import.meta.url), '../../backend/identity/assets/crm-overview.html');
const browser = await chromium.launch();
const page = await browser.newPage({viewport: {width: 600, height: 400}, deviceScaleFactor: 2});
await page.goto(pathToFileURL(html).href);
await page.evaluate(() => document.fonts.ready);
await page.screenshot({path: html.replace(/\.html$/, '.png'), fullPage: true});
await browser.close();
