import {mkdirSync} from 'node:fs';
import {chromium, type FullConfig} from '@playwright/test';

// Signs in once per role through the real development sign-in form and saves the session for the tests.
export default async function globalSetup(config: FullConfig) {
  const baseURL = config.projects[0].use.baseURL as string;
  const password = process.env.E2E_PASSWORD;
  if (!password) throw new Error('Run the tests with e2e/run.sh (it sets E2E_PASSWORD for the demo accounts).');
  mkdirSync('state', {recursive: true});
  const browser = await chromium.launch();
  for (const [role, username] of [['admin', 'demo.admin'], ['contributor', 'demo.contributor'], ['viewer', 'demo.viewer']]) {
    const page = await browser.newPage({baseURL});
    await page.goto('/');
    await page.getByLabel('Username').fill(username);
    await page.getByLabel('Password').fill(password);
    await page.getByRole('button', {name: 'Sign In'}).click();
    await page.getByRole('heading', {name: 'Dashboard'}).waitFor();
    await page.context().storageState({path: `state/${role}.json`});
    await page.close();
  }
  await browser.close();
}
