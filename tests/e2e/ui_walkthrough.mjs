/* Drives the real interface in Chromium, from the first founder to an order.
 *
 * Opt-in. Start the platform on an EMPTY throwaway database, then:
 *   UI_URL=http://localhost:8011 UI_KEY=<API_KEY> node tests/e2e/ui_walkthrough.mjs
 * SHOTS=<folder> also saves screenshots. WITH_ERP=1 needs ERPNext configured.
 */
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const { chromium } = createRequire(import.meta.url)('playwright');
const { UI_URL = 'http://localhost:8011', UI_KEY = '', SHOTS, WITH_ERP } = process.env;
const PASSWORD = 'correct horse battery';
const tag = Date.now().toString(36).toUpperCase();
const problems = [];
const browser = await chromium.launch();

async function open() {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await context.newPage();
  page.setDefaultTimeout(8000);
  page.on('pageerror', (e) => problems.push(`script: ${e.message}`));
  page.on('console', (m) => {
    if (m.type() === 'error' && !/status of (401|403|409|422)/.test(m.text())) problems.push(m.text());
  });
  page.on('dialog', (d) => d.accept('Tester'));
  await page.goto(`${UI_URL}/ui/`);
  await page.waitForSelector('#gate:not([hidden])');
  return page;
}
const shot = async (page, name) => SHOTS && page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true });
const go = async (page, hash) => {
  await page.goto(`${UI_URL}/ui/#/${hash}`);
  await settled(page);
};
async function settled(page) {
  await page.waitForLoadState('networkidle');
  await page.waitForFunction(() => !document.querySelector('#view .spinner'));
  assert.equal(await page.locator('text=Could not load this view').count(), 0, page.url());
}
const press = (page, name) => page.getByRole('button', { name, exact: true }).first().click();
/** Fill the open dialog and submit it. */
async function fill(page, values) {
  const dialog = page.locator('dialog[open]');
  for (const [name, value] of Object.entries(values)) {
    const input = dialog.locator(`[name="${name}"]`);
    const kind = await input.evaluate((n) => n.tagName);
    if (kind === 'SELECT') await input.selectOption(value);
    else await input.fill(value);
  }
  await dialog.locator('[type=submit]').click();
  await dialog.waitFor({ state: 'detached' }).catch(async () => {
    throw new Error(`Dialog refused: ${await dialog.locator('.error').textContent()}`);
  });
  await settled(page);
}
async function signIn(page, email) {
  await page.fill('#gate-email', email);
  await page.fill('#gate-password', PASSWORD);
  await press(page, 'Sign in');
  await page.waitForSelector('#shell:not([hidden])');
  await settled(page);
}
const person = (name, role) => ({ full_name: name, email: `${name.toLowerCase()}@example.com`, role, password: PASSWORD });

try {
  // The shared key makes the first founder; everyone else signs in.
  const founder = await open();
  await founder.click('#gate summary');
  await founder.fill('#gate-key', UI_KEY);
  await press(founder, 'Sign in');
  await founder.waitForSelector('#shell:not([hidden])');
  await go(founder, 'admin');
  await press(founder, 'Add person');
  await fill(founder, person('Founder', 'founder'));
  await press(founder, 'Sign in');
  await founder.waitForSelector('#gate:not([hidden])');
  await signIn(founder, 'founder@example.com');
  await go(founder, 'admin');
  for (const [name, role] of [['Second', 'founder'], ['Seller', 'sales'], ['Books', 'accountant']]) {
    await press(founder, 'Add person');
    await fill(founder, person(name, role));
  }
  await shot(founder, 'admin');

  // An accountant is not offered sales or administration.
  const books = await open();
  await signIn(books, 'books@example.com');
  assert.equal(await books.locator('#tabs a[data-view=sales]').isVisible(), false);
  assert.equal(await books.locator('#tabs a[data-view=admin]').isVisible(), false);

  await go(founder, 'sales/products');
  await press(founder, 'Add product');
  await fill(founder, { sku: `UI-${tag}`, name: 'Inspection drone', list_price: '100000.10', floor_price: '80000', tax_rate: '18', hsn_sac: '88062100' });

  // The seller takes a company from account to quotation.
  const seller = await open();
  await signIn(seller, 'seller@example.com');
  await go(seller, 'sales/accounts');
  await press(seller, 'Add account');
  const hostile = '<img src=x onerror=alert(1)>';
  await fill(seller, { name: `Works ${tag}`, city: hostile, notes: hostile, source_url: 'https://example.com/about' });
  assert.match(seller.url(), /accounts\/\d+$/);
  await press(seller, 'Add person');
  await fill(seller, { full_name: `Asha ${hostile}`, email: 'asha@example.com', buying_role: 'decision_maker', source_url: 'https://example.com/team' });
  await seller.getByText(`Asha ${hostile}`).waitFor();
  assert.equal(await seller.locator('#view img').count(), 0, 'text must never become markup');
  await press(seller, 'Add lead');
  await fill(seller, { title: 'Tank inspection', estimated_value: '500000', evidence: 'Asked at a fair',
    confirmed_budget: '450000', budget_evidence: 'Email from their finance team' });
  for (let left = await seller.getByRole('button', { name: 'Rate', exact: true }).count(); left; left -= 1) {
    await press(seller, 'Rate');
    await fill(seller, { rating: '4', basis: 'Site visit' });
    await seller.waitForFunction((n) => [...document.querySelectorAll('#view button')]
      .filter((b) => b.textContent === 'Rate').length === n, left - 1);
  }
  await shot(seller, 'lead');
  for (const stage of ['enriched', 'qualified', 'contacted', 'engaged']) {
    await press(seller, `Mark ${stage}`);
    await seller.locator('#view .pill', { hasText: stage }).first().waitFor().catch(async () => {
      throw new Error(`${stage}: ${await seller.locator('#toast').textContent()}`);
    });
  }
  await press(seller, 'Convert to opportunity');
  await seller.waitForURL(/opportunities\/\d+/);
  await settled(seller);
  await press(seller, 'New proposal or quotation');
  await fill(seller, { kind: 'quotation', payment_terms: '30 days', delivery_estimate: '8 weeks', valid_until: '2030-01-01' });
  await press(seller, 'Add line');
  await fill(seller, { product_id: { index: 1 }, quantity: '3' });
  // 3 x 100000.10 + 18%, to the paisa.
  await seller.getByText('354,000.35').first().waitFor();
  await press(seller, 'Request approval');
  await seller.getByRole('button', { name: 'Issue', exact: true }).waitFor();

  // Someone else approves it from their inbox.
  await go(founder, 'inbox');
  await shot(founder, 'inbox');
  await press(founder, 'Approve');
  await founder.getByText('No approvals are waiting.').waitFor();

  await seller.reload();
  await settled(seller);
  await press(seller, 'Issue');
  await press(seller, 'Customer answered');
  await fill(seller, { answer: 'accepted', evidence: 'Email' });
  const [file] = await Promise.all([seller.waitForEvent('download'), press(seller, 'PDF')]);
  assert.match(file.suggestedFilename(), /\.pdf$/);
  await press(seller, 'Record purchase order');
  await fill(seller, { po_number: `PO-${tag}`, po_date: '2026-12-01', amount: '354000.35', po_evidence: 'po.pdf' });
  await shot(seller, 'opportunity');

  await go(founder, 'sales/orders');
  await press(founder, 'Mark confirmed');
  await fill(founder, {});
  if (WITH_ERP) {
    await press(founder, 'Send to ERPNext');
    await founder.waitForURL(/erp\/Sales/, { timeout: 30000 });
    await settled(founder);
    await press(founder, 'Request approval to submit');
    await founder.getByText('Approval requested').waitFor();
    await shot(founder, 'erp-document');
    await go(founder, 'erp/Trial Balance');
    await shot(founder, 'erp-report');
  }

  // A filing goes from the founder to an outside reviewer and back.
  await go(founder, 'admin');
  await press(founder, 'Add person');
  await fill(founder, person('Adviser', 'professional'));
  await go(founder, 'compliance');
  await press(founder, 'Add common subjects');
  await founder.getByText('GST registration and returns').waitFor();
  await press(founder, 'Add item');
  await fill(founder, { requirement: `Return ${tag}`, category: 'tax', rule: 'As the adviser gives it', reviewer_id: { label: 'Adviser' }, owner_id: { label: 'Founder' }, recurs_every_months: '1' });
  await founder.waitForURL(/compliance\/items\/\d+/);
  await settled(founder);
  await press(founder, 'Assess');
  await fill(founder, { applicability: 'applies', reason: 'We are registered' });
  await press(founder, 'Add date');
  await fill(founder, { due_on: '2027-01-20', period: 'December 2026' });
  const attach = async (title, kind) => {
    await press(founder, 'Add evidence');
    await founder.locator('dialog[open] [name=file]').setInputFiles({ name: `${kind}.txt`, mimeType: 'text/plain', buffer: Buffer.from(title) });
    await fill(founder, { title, kind, filing_id: { index: 1 } });
    await founder.getByText(title).waitFor();
  };
  await attach('Working papers', 'supporting');
  await press(founder, 'Hand over');
  await fill(founder, { note: 'Please check' });

  const adviser = await open();
  await signIn(adviser, 'adviser@example.com');
  assert.equal(await adviser.locator('#tabs a[data-view=sales]').isVisible(), false);
  await go(adviser, 'compliance');
  assert.equal(await adviser.locator('#view tbody tr').count(), 1, 'a professional sees only their own reviews');
  await adviser.getByText(`Return ${tag}`).click();
  await adviser.waitForURL(/items/);
  await settled(adviser);
  const [pack] = await Promise.all([adviser.waitForEvent('download'), press(adviser, 'Handoff pack')]);
  assert.match(pack.suggestedFilename(), /\.zip$/);
  await adviser.locator('.panel', { hasText: 'Dates' }).getByRole('button', { name: 'Review', exact: true }).click();
  await fill(adviser, { answer: 'yes', note: 'Correct' });
  await adviser.getByText('Review by adviser@example.com').waitFor();

  await founder.reload();
  await settled(founder);
  await attach('Receipt', 'acknowledgement');
  await press(founder, 'Record submission');
  await fill(founder, { submitted_on: '2026-12-01', reference: 'ARN-1' });
  await founder.getByText('2027-02-20').first().waitFor();
  await shot(founder, 'compliance');
  await go(founder, 'compliance');
  await shot(founder, 'compliance-register');

  // Everything else opens without an error.
  for (const view of ['overview', 'inbox', 'compliance/calendar', 'erp', 'finance', 'fundraising', 'grants', 'agents', 'skills', 'settings',
    'admin/approvals', 'admin/audit', 'sales/leads', 'sales/accounts', 'sales/opportunities', 'sales/orders',
    'sales/messages', 'sales/tenders', 'sales/products', 'sales/capabilities', 'sales/segments']) {
    await go(founder, view);
  }
  await go(founder, 'overview');
  await shot(founder, 'overview');
  await founder.fill('#search', tag);
  await founder.locator('#search-results a').first().waitFor();
  await founder.locator('#search-results a').first().click();
  await settled(founder);
  assert.match(founder.url(), /sales\//);

  await founder.setViewportSize({ width: 390, height: 800 });
  await go(founder, 'sales/leads');
  await shot(founder, 'phone');
  const overflow = await founder.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  assert.ok(overflow <= 0, `the page is ${overflow}px wider than a phone`);

  await press(founder, 'Sign out');
  await founder.reload();
  await founder.waitForSelector('#gate:not([hidden])');
  assert.deepEqual(problems, []);
  console.log('UI walkthrough passed');
} finally {
  await browser.close();
}
