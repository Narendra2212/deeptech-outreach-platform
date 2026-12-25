/* Drives the real interface in Chromium, from the first founder to an order.
 *
 * Opt-in. Start the platform on an EMPTY throwaway database, then:
 *   UI_URL=http://localhost:8011 UI_KEY=<API_KEY> node tests/e2e/ui_walkthrough.mjs
 * SHOTS=<folder> also saves screenshots. WITH_ERP=1 needs ERPNext configured.
 */
import assert from 'node:assert/strict';
import { createHmac } from 'node:crypto';
import { createRequire } from 'node:module';

const { chromium } = createRequire(import.meta.url)('playwright');
const { UI_URL = 'http://localhost:8011', UI_KEY = '', SHOTS, WITH_ERP } = process.env;
const PASSWORD = 'correct horse battery';
const tag = Date.now().toString(36).toUpperCase();
const problems = [];
const browser = await chromium.launch();

async function open() {
  const context = await browser.newContext({ timezoneId: 'Asia/Kolkata', viewport: { width: 1280, height: 900 } });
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
/** Approve one request, found by its words, from the inbox. */
async function approve(page, text) {
  // Going to the address already shown would not load it again.
  await go(page, 'overview');
  await go(page, 'inbox');
  const row = page.locator('#view tr', { hasText: text });
  await row.getByRole('button', { name: 'Approve', exact: true }).click();
  await row.getByRole('button', { name: 'Approve', exact: true }).waitFor({ state: 'detached' });
}
async function signIn(page, email) {
  await page.fill('#gate-email', email);
  await page.fill('#gate-password', PASSWORD);
  await press(page, 'Sign in');
  await page.waitForSelector('#shell:not([hidden])');
  await settled(page);
}
/** A small real PDF with these lines on one page. */
function pdf(text) {
  const body = `BT /F1 12 Tf 40 780 Td 16 TL ${text.map((t) => `(${t}) Tj T*`).join(' ')} ET`;
  const parts = ['<< /Type /Catalog /Pages 2 0 R >>', '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
    `<< /Length ${body.length} >>\nstream\n${body}\nendstream`, '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>'];
  let out = '%PDF-1.4\n';
  const at = parts.map((part, n) => { const from = out.length; out += `${n + 1} 0 obj\n${part}\nendobj\n`; return from; });
  const xref = out.length;
  out += `xref\n0 6\n0000000000 65535 f \n${at.map((n) => `${String(n).padStart(10, '0')} 00000 n \n`).join('')}`;
  return Buffer.from(`${out}trailer << /Size 6 /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF`);
}
/** What an authenticator app shows. */
function code(secret, later = 0) {
  const bits = [...secret].map((c) => 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'.indexOf(c).toString(2).padStart(5, '0')).join('');
  const key = Buffer.from(bits.match(/.{8}/g).map((b) => Number.parseInt(b, 2)));
  const step = Buffer.alloc(8);
  step.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30_000) + later));
  const mac = createHmac('sha1', key).update(step).digest();
  return String((mac.readUInt32BE(mac[19] & 15) & 0x7fffffff) % 1_000_000).padStart(6, '0');
}
const person = (name, role) => ({ full_name: name, email: `${name.toLowerCase()}@example.com`, role, password: PASSWORD });

try {
  // The shared key makes the first founder; everyone else signs in.
  const founder = await open();
  await founder.waitForSelector('#gate details[open]');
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
  assert.equal(await books.locator('#tabs a[data-view=sales]:visible').count(), 0);
  assert.equal(await books.locator('#tabs a[data-view=admin]:visible').count(), 0);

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
  assert.equal(await adviser.locator('#tabs a[data-view=sales]:visible').count(), 0);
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

  // Raising money: a round, an investor, a message, a commitment.
  await go(founder, 'fundraising');
  await press(founder, 'Add round');
  await fill(founder, { name: `Round ${tag}`, target_amount: '50000000', sectors: 'robotics, drones' });
  await founder.waitForURL(/rounds\/\d+/);
  await settled(founder);
  const round = founder.url().split('#/')[1];
  await press(founder, 'Mark active');
  await founder.locator('#view .pill', { hasText: 'active' }).first().waitFor();
  await go(founder, 'fundraising/investors');
  await press(founder, 'Add investor');
  await fill(founder, { name: `Fund ${tag}`, website: 'fund.example', source_url: 'https://fund.example/' });
  await founder.waitForURL(/investors\/\d+/);
  await settled(founder);
  await press(founder, 'Add fact');
  await fill(founder, { field: 'sectors', value: 'robotics', source_url: 'https://fund.example/thesis' });
  await press(founder, 'Correct');
  await founder.locator('#view .pill', { hasText: 'verified' }).last().waitFor();
  await press(founder, 'Add person');
  await fill(founder, { full_name: `Partner ${hostile}`, work_email: 'partner@fund.example', lawful_basis: 'published_business_contact',
    source_url: 'https://fund.example/team', last_verified_on: '2026-12-01' });
  await go(founder, round);
  await press(founder, 'Add investor');
  await fill(founder, { firm_id: { label: `Fund ${tag}` } });
  await founder.locator('#view').getByRole('link', { name: `Fund ${tag}` }).click();
  await founder.waitForURL(/targets\/\d+/);
  await settled(founder);
  const target = founder.url().split('#/')[1];
  await press(founder, 'Score fit');
  await press(founder, 'Schedule meeting');
  await fill(founder, { starts_at: '2030-01-10T10:00', ends_at: '2030-01-10T10:30', agenda: 'Us' });
  await founder.waitForURL(/meetings\/\d+/);
  await settled(founder);
  await shot(founder, 'meeting');
  await go(founder, target);
  await press(founder, 'Add request');
  await fill(founder, { item: 'Cap table' });
  await press(founder, 'Provided');
  await fill(founder, { where: 'Data room' });
  await press(founder, 'Write');
  await founder.locator('dialog[open] [name=purpose]').selectOption('introduction');
  await founder.locator('dialog[open] [type=submit]').click();
  await founder.locator('dialog[open] [name=subject_choice]').waitFor();
  await fill(founder, { subject_choice: { index: 1 }, opening_choice: { index: 1 } });
  await founder.waitForURL(/fundraising\/messages/);
  await settled(founder);
  assert.equal(await founder.locator('#view img').count(), 0, 'text must never become markup');
  await press(founder, 'Approve');
  await founder.getByRole('button', { name: 'Queue to send', exact: true }).waitFor();
  await go(founder, target);
  await shot(founder, 'investor');
  await go(founder, round);
  await press(founder, 'Add commitment');
  await fill(founder, { investor_name: `Fund ${tag}`, amount: '10000000', target_id: { label: `Fund ${tag}` } });
  await press(founder, 'Signed');
  await fill(founder, { evidence: 'Agreements folder' });
  await press(founder, 'Money received');
  await fill(founder, { evidence: 'Bank reference 1' });
  await founder.locator('.metric', { hasText: 'Received' }).getByText('10,000,000').waitFor();
  await founder.getByText('20.0% of the round').waitFor();
  await shot(founder, 'round');

  // Files are shown to one named person, after two decisions.
  await go(founder, 'fundraising/data_room');
  await press(founder, 'Add file');
  await founder.locator('dialog[open] [name=file]').setInputFiles({ name: 'plan.txt', mimeType: 'text/plain', buffer: Buffer.from('The plan') });
  await fill(founder, { title: `Plan ${hostile}`, category: 'Business' });
  await press(founder, 'Clear for investors');
  await press(founder, 'Share files');
  await founder.locator('dialog[open] input[name=file_ids]').check();
  await fill(founder, { target_id: { index: 1 }, recipient: 'Partner' });
  const second = await open();
  await signIn(second, 'second@example.com');
  await approve(second, `Plan ${hostile}`);
  await press(founder, 'Create link');
  const address = await founder.locator('dialog[open] [name=url]').inputValue();
  await fill(founder, {});
  const visitor = await (await browser.newContext({ timezoneId: 'Asia/Kolkata' })).newPage();
  await visitor.goto(address);
  assert.equal(await visitor.locator('img').count(), 0, 'text must never become markup');
  const [plan] = await Promise.all([visitor.waitForEvent('download'), visitor.locator('li a').click()]);
  assert.equal(plan.suggestedFilename(), 'plan.txt');
  await founder.reload();
  await settled(founder);
  await founder.getByText('2 times').waitFor();
  await shot(founder, 'data-room');

  // A campaign: text, people, approval by someone else, start and pause.
  await go(seller, 'sales/segments');
  await press(seller, 'Add ready-made segments');
  await fill(seller, { geographies: 'India' });
  await seller.getByText('Cement plants').waitFor();
  await shot(seller, 'segments');
  await go(seller, 'sales/accounts');
  await press(seller, 'Add account');
  await fill(seller, { name: `Plant ${tag}`, domain: 'plant.example', source_url: 'https://plant.example/' });
  await press(seller, 'Add person');
  await fill(seller, { full_name: 'Purchase team', email: `purchase.${tag.toLowerCase()}@plant.example`, source_url: 'https://plant.example/contact', last_verified_on: '2026-12-01' });
  await press(seller, 'Confirm basis for all');
  await fill(seller, { note: 'Purchase address on their contact page' });
  await press(seller, 'Add lead');
  await fill(seller, { title: 'Silo coating', source_url: 'https://plant.example/' });
  await go(seller, 'campaigns');
  await press(seller, 'New campaign');
  await fill(seller, { name: `Plants ${tag}`, start: { index: 1 } });
  await seller.waitForURL(/campaigns\/\d+/);
  await settled(seller);
  await press(seller, 'Edit');
  await fill(seller, { subject_0: 'Coating at {{organisation}}', daily_limit: '5' });
  await press(seller, 'Add people');
  await seller.locator('dialog[open]').getByText(`Purchase team, Plant ${tag}`).click();
  await fill(seller, {});
  await seller.getByText(`Coating at Plant ${tag}`).first().click();
  await shot(seller, 'campaign-draft');
  await press(seller, 'Request approval');
  await seller.getByRole('button', { name: 'Start', exact: true }).waitFor();
  await go(founder, 'inbox');
  await founder.getByRole('link', { name: new RegExp(`Plants ${tag}`) }).click();
  await founder.waitForURL(/campaigns\/\d+/);
  await settled(founder);
  await approve(founder, `Plants ${tag}`);
  await press(seller, 'Start');
  await seller.getByRole('button', { name: 'Pause', exact: true }).waitFor();
  await shot(seller, 'campaign');
  await press(seller, 'Pause');
  await fill(seller, { reason: 'Checking the text' });
  await seller.getByText('Paused: Checking the text').waitFor();
  assert.equal(await seller.getByRole('button', { name: 'Resume', exact: true }).count(), 0, 'only an approver resumes');
  await go(seller, 'campaigns/do_not_contact');
  await press(seller, 'Add');
  await fill(seller, { scope: 'domain', value: 'competitor.example', reason: 'Not a customer' });
  await seller.getByText('competitor.example').waitFor();

  // A grant, from its page to its submission.
  await go(founder, 'grants');
  await press(founder, 'Paste a page');
  await fill(founder, { name: `Challenge ${tag}`, source_url: 'https://funder.example/challenge',
    text: 'Funding up to Rs. 50 lakh for robotics.\nEligibility: 1. The applicant must be incorporated in India.\n\nApplication deadline: 15 March 2030' });
  await founder.getByText('2030-03-15').waitFor();
  await shot(founder, 'grants');
  await press(founder, 'Apply');
  await founder.waitForURL(/applications\/\d+/);
  await settled(founder);
  await press(founder, 'Show');
  await fill(founder, { evidence: 'Certificate of incorporation' });
  await press(founder, 'Set budget');
  await fill(founder, { lines: 'Prototype parts 3,000,000\nTesting 1000000' });
  await press(founder, 'Edit');
  await fill(founder, { funder: 'Test Funder', amount_requested: '4000000', last_verified_on: new Date().toISOString().slice(0, 10) });
  await press(founder, 'Simple outline');
  await founder.getByText('Fill in the parts of the text in square brackets').waitFor();
  await shot(founder, 'grant');
  await founder.locator('.panel', { hasText: 'Application text' }).getByRole('button', { name: 'Edit text', exact: true }).click();
  await fill(founder, { draft: 'What we will build.' });
  await press(founder, 'Request approval');
  await founder.getByRole('button', { name: 'Record submission', exact: true }).waitFor();
  await approve(second, `Challenge ${tag}`);
  await founder.reload();
  await settled(founder);
  await press(founder, 'Record submission');
  await fill(founder, { reference: 'APP-1', acknowledgement: 'Portal receipt' });
  await press(founder, 'Record outcome');
  await fill(founder, { outcome: 'awarded', note: 'Letter', amount_awarded: '4000000', agreement: 'Agreements folder' });
  await press(founder, 'Record spending');
  await fill(founder, { budget_line_id: { index: 1 }, amount: '1000', document: 'PINV-1' });
  await founder.getByText('PINV-1').waitFor();
  await founder.getByText('2,999,000').first().waitFor();

  // Marketing: a brief becomes drafts, a second person approves, a person records it is online.
  await go(founder, 'marketing');
  await press(founder, 'New brief');
  await founder.locator('dialog[open] input[name=formats][value=carousel]').check();
  await fill(founder, { topic: `Safer silos ${tag}`, message: 'Nobody should paint a silo from a rope.',
    points: 'Ropes are slow\nScaffolding takes days | https://source.example/study', link: 'https://company.example/silos' });
  await founder.waitForURL(/marketing\/briefs\/\d+/);
  await founder.getByText('Drafts are ready').waitFor();
  await settled(founder);
  await founder.getByRole('link', { name: 'LinkedIn Carousel' }).click();
  await founder.locator('#slides img').nth(3).waitFor();
  await shot(founder, 'marketing-carousel');
  const [slides] = await Promise.all([founder.waitForEvent('download'), press(founder, 'Download slides')]);
  assert.match(slides.suggestedFilename(), /-draft\.zip$/);
  await go(founder, 'marketing');
  await founder.getByRole('link', { name: 'LinkedIn Post' }).first().click();
  await settled(founder);
  const piece = founder.url().split('#/')[1];
  await press(founder, 'Plan a date');
  await fill(founder, { planned_on: '2027-03-01' });
  await press(founder, 'Request approval');
  await founder.getByText('Someone else decides').waitFor();
  await approve(second, `Safer silos ${tag}`);
  await go(founder, 'marketing');
  await go(founder, piece);
  await press(founder, 'I published it');
  await fill(founder, { published_url: 'https://social.example/1' });
  await press(founder, 'Add figures');
  await fill(founder, { views: '120', enquiries: '2' });
  await shot(founder, 'marketing-post');
  await go(founder, 'marketing/results');
  await founder.locator('#view tr', { hasText: 'LinkedIn' }).getByText('120').waitFor();
  await go(founder, 'marketing/plans');
  await press(founder, 'New plan');
  await fill(founder, { name: 'Weekly', topics: 'Why ropes\nHow a drone holds still' });
  await founder.getByText('Next: Why ropes').waitFor();

  // A prototype: a plan, a budget, an approved order, its bill, and the proof that it works.
  // The company's date, which is hours ahead of UTC.
  const day = (n) => new Date(Date.now() + 5.5 * 3_600_000 + n * 86_400_000).toISOString().slice(0, 10);
  const putFile = (name) => founder.locator('dialog[open] [name=file]').setInputFiles({ name, mimeType: 'text/plain', buffer: Buffer.from(`${name} ${tag}`) });
  await go(founder, 'projects');
  await press(founder, 'New project');
  await fill(founder, { name: `Prototype ${tag}`, target_on: day(60) });
  await founder.waitForURL(/projects\/\d+/);
  await settled(founder);
  const prototype = founder.url().split('#/')[1];
  await press(founder, 'Add milestone');
  await fill(founder, { title: `First flight ${tag}`, done_when: 'Hovers for ten minutes', due_on: day(20), planned_cost: '80000' });
  await press(founder, 'Add milestone');
  await founder.locator('dialog[open] input[name=waits_for]').check();
  await fill(founder, { title: 'First painted wall', done_when: 'Paints ten square metres', due_on: day(45) });
  await founder.getByRole('link', { name: `First flight ${tag}` }).first().click();
  await settled(founder);
  const flight = founder.url().split('#/')[1];

  await go(founder, 'spending');
  await press(founder, 'New budget');
  await fill(founder, { name: `Budget ${tag}`, project_id: { label: `Prototype ${tag}` }, lines: 'Motors 1,00,000\nFrame parts 50000' });
  await founder.waitForURL(/spending\/budgets\/\d+/);
  const money = founder.url().split('#/')[1];
  await founder.getByText('Waiting to be agreed').waitFor();
  await approve(second, `Budget ${tag}`);
  await go(founder, 'spending');
  await go(founder, money);
  await press(founder, 'Put into force');
  await founder.getByText('150,000').first().waitFor();

  await go(founder, 'spending/purchases');
  await press(founder, 'New purchase request');
  const pick = (name, text) => founder.locator(`dialog[open] [name=${name}] option`, { hasText: text }).first().getAttribute('value');
  await fill(founder, { title: `Motors ${tag}`, reason: 'For the first frame', vendor: 'ABC Motors', lines: 'Motor 5 kW | 4 | 12500', extra_charges: '9000',
    budget_line_id: await pick('budget_line_id', 'Motors'), milestone_id: await pick('milestone_id', tag) });
  await founder.waitForURL(/spending\/purchases\/\d+/);
  await settled(founder);
  const purchase = founder.url().split('#/')[1];
  await press(founder, 'Request approval');
  await founder.getByText('Waiting for someone').waitFor();
  await approve(second, `Motors ${tag}`);
  await go(founder, 'spending');
  await go(founder, purchase);
  await press(founder, 'I ordered it');
  await fill(founder, { reference: 'PO-1' });
  await press(founder, 'It arrived');
  await fill(founder, { note: 'Four motors, undamaged' });
  await shot(founder, 'purchase');
  await press(founder, 'Record its bill');
  await putFile('bill.txt');
  await fill(founder, { number: `B-${tag}`, amount: '59000', due_on: day(5) });
  await founder.waitForURL(/spending\/bills\/\d+/);
  await founder.getByRole('cell', { name: 'bill.txt' }).waitFor();
  await press(founder, 'Make it payable');
  await press(founder, 'I paid it');
  await fill(founder, { bank_reference: 'UTR 1' });
  await founder.locator('.pill', { hasText: 'paid' }).first().waitFor();
  await shot(founder, 'bill');
  await go(founder, 'spending/bills');
  await press(founder, 'Spreadsheet for the accountant');
  const [sheet] = await Promise.all([founder.waitForEvent('download'), founder.locator('dialog[open] [type=submit]').click()]);
  assert.match(sheet.suggestedFilename(), /^bills-.*\.csv$/);
  await founder.locator('dialog[open]').waitFor({ state: 'detached' });

  await go(founder, 'spending/cash');
  await press(founder, 'Record a balance');
  await fill(founder, { on: day(-1), amount: '1000000', source: 'Bank statement' });
  await press(founder, 'Add monthly cost');
  await fill(founder, { name: 'Salaries', amount: '2000000' });
  await founder.getByText(/\d months, until/).waitFor();
  // The balance, plus the investment received above, less the bill just paid.
  await founder.getByText('10,941,000').first().waitFor();
  await shot(founder, 'cash');

  // The bank's statement: read from a file, and tied to the payment by itself.
  await go(founder, 'banking/accounts');
  await press(founder, 'Add an account');
  await fill(founder, { name: 'Current account', bank: 'Example Bank', last_digits: '4321' });
  await press(founder, 'Read a statement');
  const lines = [`${day(0)},NEFT UTR 1 ABC MOTORS,59000,,941000`, `${day(0)},BANK CHARGES ${tag},118,,940882`];
  await founder.locator('dialog[open] input[type=file]').setInputFiles({ name: 'statement.csv', mimeType: 'text/csv',
    buffer: Buffer.from(['Date,Narration,Debit,Credit,Balance', ...lines].join('\n')) });
  await founder.locator('dialog[open] [type=submit]').click();
  await founder.locator('dialog[open] [name=agree]').check();
  await founder.getByRole('button', { name: 'Add them' }).click();
  await founder.getByText('1 matched').first().waitFor();
  await shot(founder, 'bank-account');
  await go(founder, 'banking');
  await press(founder, 'Say what it was');
  await fill(founder, { meaning: 'bank_charge', contains: 'BANK CHARGES' });
  await founder.getByText('Every line is explained.').waitFor();
  await go(founder, 'banking/lines/all');
  await founder.getByText('matched', { exact: true }).first().waitFor();
  await shot(founder, 'bank-lines');

  // GST and TDS: the setup, a rate a second person confirms, and a bill's details.
  await go(founder, 'tax/setup');
  await press(founder, 'Fill in');
  await fill(founder, { legal_name: 'Example Robotics Private Limited' });
  await go(founder, 'tax/rates');
  await press(founder, 'Add a rate');
  await fill(founder, { kind: 'tds', code: 'EXAMPLE', description: `Example only ${tag}`, percent: '10', starts_on: day(-300), source_url: 'https://example.gov.in/rates' });
  await shot(founder, 'tax-rates');
  await go(second, 'tax/rates');
  await press(second, 'Confirm');
  await second.locator('.pill', { hasText: 'confirmed' }).first().waitFor();
  await go(founder, 'tax/bills');
  await founder.locator('#view tbody a').first().click();
  await settled(founder);
  await press(founder, 'Check and confirm');
  await shot(founder, 'tax-bill');
  await founder.locator('dialog[open]').getByRole('button', { name: 'Cancel' }).click();

  // A PDF bill fills in the form; a person checks it before it is kept.
  await go(founder, 'spending/bills');
  await press(founder, 'Read from a PDF');
  await founder.locator('dialog[open] input[type=file]').setInputFiles({ name: 'scan.pdf', mimeType: 'application/pdf',
    buffer: pdf(['Tax Invoice', 'Frame Makers Pvt Ltd', `Invoice No: FM/${tag}`, `Invoice Date: ${day(0)}`, 'Grand Total Rs. 11,800.00']) });
  await founder.locator('dialog[open] [type=submit]').click();
  await founder.getByText('Read from: “Grand Total Rs. 11,800.00”').waitFor();
  assert.equal(await founder.locator('dialog[open] [name=amount]').inputValue(), '11800.00');
  await shot(founder, 'bill-read');
  await fill(founder, {});
  await founder.waitForURL(/spending\/bills\/\d+/);
  await founder.getByRole('cell', { name: 'scan.pdf' }).waitFor();

  await go(founder, flight);
  await press(founder, 'Attach file');
  await putFile('flight-log.txt');
  await fill(founder, { title: 'Flight log' });
  await press(founder, 'Hand in the proof');
  await fill(founder, { evidence: 'Hovered for eleven minutes' });
  await founder.getByText('Another person is checking').waitFor();
  await approve(second, `First flight ${tag}`);
  await go(founder, 'projects');
  await go(founder, flight);
  await press(founder, 'Record as finished');
  await press(founder, 'Allow for investors');
  await fill(founder, { note: 'The first prototype hovered for eleven minutes.' });
  await shot(founder, 'milestone');
  await go(founder, prototype);
  await founder.getByText('1 of 2 milestones').waitFor();
  await shot(founder, 'project');
  await go(seller, flight);
  assert.equal(await seller.getByRole('heading', { name: 'Cost' }).count(), 0);

  // A confidential paper: approved, signed, and unknown to others until they are named.
  await go(founder, 'documents');
  await press(founder, 'Add document');
  await putFile('nda.txt');
  await fill(founder, { title: `NDA ${tag}`, kind: 'nda', party: 'Falcon Works', expires_on: day(10) });
  await founder.waitForURL(/documents\/\d+/);
  await founder.getByRole('cell', { name: /nda\.txt/ }).waitFor();
  const paper = founder.url().split('#/')[1];
  await press(founder, 'Ask to sign it');
  await founder.getByText('A founder is asked').waitFor();
  await approve(second, 'version 1');
  await go(founder, 'documents');
  await go(books, 'documents');
  assert.equal(await books.getByText(tag).count(), 0, 'a confidential paper shows to nobody else');
  await go(founder, paper);
  await press(founder, 'File the signed copy');
  await putFile('signed.txt');
  await fill(founder, {});
  await founder.locator('.pill', { hasText: 'in force' }).waitFor();
  await press(founder, 'Change');
  await founder.locator('dialog[open]').getByLabel('Second').first().check();
  await fill(founder, {});
  await founder.getByRole('cell', { name: 'Second' }).first().waitFor();
  await shot(founder, 'document');

  // The week's report: prepared, commented on by someone who sees only part of it, reviewed.
  await go(founder, 'weekly');
  await founder.getByRole('button', { name: /^Prepare / }).click();
  await founder.waitForURL(/weekly\/\d+/);
  await settled(founder);
  const weekly = founder.url().split('#/')[1];
  await founder.getByRole('heading', { name: 'Cash and runway' }).waitFor();
  await go(seller, weekly);
  assert.equal(await seller.getByText('Cash and runway').count(), 0);
  assert.equal(await seller.getByRole('button', { name: 'Mark reviewed' }).count(), 0);
  await seller.locator('.panel', { hasText: 'Sales and expected revenue' }).getByRole('button', { name: 'Comment' }).click();
  await fill(seller, { text: 'Two <b>visits</b> next week' });
  await press(founder, 'Read the figures again');
  await founder.getByText('about earlier figures').waitFor();
  await founder.getByText('Two <b>visits</b> next week').waitFor();
  await shot(founder, 'weekly');
  await press(founder, 'Mark reviewed');
  await fill(founder, { note: 'Agreed: visit both' });
  await founder.getByText('Agreed: visit both').waitFor();
  assert.equal(await founder.getByRole('button', { name: 'Read the figures again' }).count(), 0);

  // An agent reads the round, and its run is kept with what it used.
  await go(founder, 'agents');
  await shot(founder, 'agents');
  const runAgent = async (title, values) => {
    await go(founder, 'agents');
    await founder.locator('#view tr', { hasText: title }).getByRole('button', { name: 'Run', exact: true }).click();
    await fill(founder, values);
    await founder.waitForURL(/agents\/runs\/\d+/);
    await settled(founder);
  };
  await runAgent('Fundraising strategy', { round_id: { index: 1 } });
  await founder.getByText('Money received').first().waitFor();
  await founder.getByRole('heading', { name: 'How it ran' }).waitFor();
  await shot(founder, 'agent-run');

  // The directory: tags, a field of our own, a saved list, duplicates and an export.
  await go(founder, 'directory/companies');
  const plant = founder.locator('#view tr', { hasText: `Plant ${tag}` });
  await plant.getByRole('button', { name: 'Tags', exact: true }).click();
  await fill(founder, { tags: 'cement, gujarat' });
  await press(founder, 'Add a field');
  await fill(founder, { label: `Silos ${tag}`, type: 'number' });
  await plant.getByRole('button', { name: 'Fields', exact: true }).click();
  await founder.locator('dialog[open] input').first().fill('4');
  await fill(founder, {});
  await press(founder, '#cement (1)');
  await founder.getByText('tagged cement').waitFor();
  await press(founder, 'Save this list');
  await fill(founder, { name: `Cement ${tag}` });
  await founder.getByRole('heading', { name: 'Saved lists' }).waitFor();
  await shot(founder, 'directory');
  const [csv] = await Promise.all([founder.waitForEvent('download'), press(founder, 'Export CSV')]);
  assert.equal(csv.suggestedFilename(), 'companies.csv');

  // A person can be erased; their name goes everywhere at once.
  await go(founder, 'directory/contacts');
  await founder.locator('#view tr', { hasText: 'Purchase team' }).getByRole('button', { name: 'Erase', exact: true }).click();
  await fill(founder, { reason: 'They asked us to' });
  await founder.getByText('Erased person').first().waitFor();
  assert.equal(await founder.getByText('Purchase team').count(), 0);

  // Automations say what they do, and an administrator can switch one off.
  await go(founder, 'automations');
  await shot(founder, 'automations');
  const job = founder.locator('#view tr', { hasText: 'Raise follow-ups' });
  await job.getByRole('button', { name: 'Switch off' }).click();
  await job.getByRole('button', { name: 'Switch on' }).click();
  await job.getByRole('button', { name: 'Switch off' }).waitFor();

  // Rules: a ready recipe is switched on, and one is made by hand.
  await go(founder, 'automations/recipes');
  await shot(founder, 'recipes');
  await founder.locator('#view tr').getByRole('button', { name: 'Switch on', exact: true }).first().click();
  await fill(founder, { person_id: { label: 'Founder' } });
  await founder.locator('.pill', { hasText: 'on' }).first().waitFor();
  await go(founder, 'automations/rules');
  await press(founder, 'Make a rule');
  await founder.locator('dialog[open] [name=trigger]').selectOption('bill.added');
  await founder.locator('dialog[open] [type=submit]').click();
  await founder.locator('dialog[open] [name=steps]').fill('Compare with the order +2');
  await fill(founder, { name: `Large bills ${tag}`, field: 'amount', op: 'at_least', value: '50000' });
  await founder.getByText('Compare with the order (2 days)').waitFor();
  await founder.getByText('only if amount is at least 50000').waitFor();
  await shot(founder, 'rules');

  // Papers: prepared from the records, finished by a person.
  await go(founder, 'papers');
  await founder.locator('#view tr', { hasText: 'Monthly money summary' }).getByRole('button', { name: 'Prepare now' }).click();
  await founder.locator('#view a', { hasText: 'Money, ' }).first().click();
  await settled(founder);
  await founder.getByText('Check before using it').waitFor();
  await press(founder, 'Edit');
  await fill(founder, { body: '# Money\n\nChecked with the accountant.' });
  await founder.locator('.pill', { hasText: 'edited' }).waitFor();
  await shot(founder, 'paper');

  // A ready plan, begun too long ago, says when it can still be ready.
  await go(founder, 'projects');
  await press(founder, 'New project');
  await fill(founder, { name: `Pilot ${tag}` });
  await founder.waitForURL(/projects\/\d+/);
  await press(founder, 'Use a ready plan');
  await fill(founder, { template: 'pilot', starts_on: day(-40) });
  await founder.getByText('Where the plan is heading').waitFor();
  await shot(founder, 'forecast');
  await press(founder, 'Move the dates');
  await founder.getByText('Where the plan is heading').waitFor({ state: 'detached' });

  // Somebody is invited, joins with a password of their own, and protects the account.
  await go(founder, 'admin/teams');
  await press(founder, 'New team');
  await fill(founder, { name: `Workshop ${tag}`, purpose: 'Builds and paints' });
  await go(founder, 'admin/people');
  await press(founder, 'Invite someone');
  await founder.locator('dialog[open] input[value=engineering]').check();
  await founder.locator('dialog[open] input[name=teams]').first().check();
  await founder.locator('dialog[open] [name=full_name]').fill('Maker');
  await founder.locator('dialog[open] [name=email]').fill('maker@example.com');
  await founder.locator('dialog[open] [type=submit]').click();
  const invitation = await founder.locator('dialog[open] [name=link]').inputValue();
  await founder.locator('dialog[open] [name=link]').locator('xpath=ancestor::form').locator('[type=submit]').click();
  const maker = await open();
  await maker.goto(invitation);
  await maker.reload();
  await maker.waitForSelector('#gate-form:not([hidden])');
  assert.ok(!maker.url().includes('join'), 'the secret must leave the address');
  await maker.goto(invitation);
  await maker.locator('#step-password').fill(PASSWORD);
  await maker.locator('#step-again').fill('something else');
  await press(maker, 'Open my account');
  await maker.getByText('The two passwords differ').waitFor();
  await maker.locator('#step-again').fill(PASSWORD);
  await shot(maker, 'join');
  await press(maker, 'Open my account');
  await maker.getByText('Your account is ready').waitFor();
  await press(maker, 'Back to sign in');
  await signIn(maker, 'maker@example.com');
  await go(maker, 'account');
  await press(maker, 'Set up the second step');
  await maker.locator('dialog[open] [name=password]').fill(PASSWORD);
  await press(maker, 'Next');
  await maker.locator('.qr').waitFor();
  const secret = (await maker.locator('dialog[open] code').textContent()).replaceAll(' ', '');
  await shot(maker, 'second_step');
  await maker.locator('dialog[open] [name=code]').fill(code(secret));
  await press(maker, 'Switch on');
  await Promise.all([maker.waitForEvent('load'), press(maker, 'I have kept them')]);
  await maker.waitForSelector('#shell:not([hidden])');
  await settled(maker);
  await shot(maker, 'account');
  await press(maker, 'Sign out');
  await maker.fill('#gate-email', 'maker@example.com');
  await maker.fill('#gate-password', PASSWORD);
  await press(maker, 'Sign in');
  await maker.locator('#step-code').fill(code(secret, 1));
  await press(maker, 'Continue');
  await maker.waitForSelector('#shell:not([hidden])');
  await settled(maker);

  // They ask for more, and the founder gives it for a while.
  await go(maker, 'account');
  await press(maker, 'Ask for more access');
  await fill(maker, { permission: 'tax.read', reason: 'I check part numbers on bills' });
  await go(founder, 'admin/access');
  await press(founder, 'Give it');
  await fill(founder, { ends_on: day(30) });
  await shot(founder, 'access');
  await maker.reload();
  await settled(maker);
  assert.equal(await maker.locator('#tabs a[data-view=tax]:visible').count(), 1);

  // Work is given out by skill and room, done in order, and planned.
  await press(maker, 'Edit');
  await fill(maker, { skills: 'painting' });
  await go(founder, prototype);
  await press(founder, 'Choose people');
  await founder.locator('dialog[open] label', { hasText: 'Maker' }).locator('input').check();
  await fill(founder, {});
  for (const [title, extra] of [[`Buy nozzles ${tag}`, {}], [`Paint the wall ${tag}`, { labels: 'painting', checks: 'Mask the edges' }]]) {
    await press(founder, 'New task');
    await founder.locator('dialog[open] [name=choose_for_me]').check();
    await fill(founder, { title, estimate_hours: '12', ...extra });
  }
  await founder.locator('.timeline').scrollIntoViewIfNeeded();
  await shot(founder, 'timeline');
  await go(maker, 'tasks');
  await maker.getByRole('link', { name: `Paint the wall ${tag}` }).click();
  await settled(maker);
  const wall = maker.url().split('#/')[1];
  await press(maker, 'Set what comes first');
  await maker.locator('dialog[open] label', { hasText: 'Buy nozzles' }).locator('input').check();
  await fill(maker, {});
  await press(maker, 'Start');
  await maker.locator('#toast', { hasText: 'It waits for: Buy nozzles' }).waitFor();
  await press(maker, 'Write');
  await fill(maker, { text: `The nozzles are late ${hostile}` });
  assert.equal(await maker.locator('#view img').count(), 0, 'text must never become markup');
  await maker.locator('#view [data-check]').check();
  await maker.locator('#view .done-line').waitFor();
  await shot(maker, 'task');
  await go(maker, `tasks/${wall.split('/')[1]}`);
  await go(founder, `${prototype}/work`);
  await shot(founder, 'work_plan');
  await press(founder, 'Take these dates over');
  await founder.locator('#toast', { hasText: 'new dates' }).waitFor();
  await go(founder, `tasks/project/${prototype.split('/')[1]}`);
  await shot(founder, 'board');
  await founder.locator('.card', { hasText: 'Buy nozzles' }).dragTo(founder.locator('[data-column=in_progress]'));
  await founder.locator('[data-column=in_progress] .card', { hasText: 'Buy nozzles' }).waitFor();
  await go(founder, 'tasks/calendar');
  await shot(founder, 'calendar');
  await go(founder, 'tasks/repeats');
  await press(founder, 'New repeating task');
  await fill(founder, { title: `Tidy the workshop ${tag}`, checks: 'Bins\nFloor' });
  await go(founder, 'tasks/workload');
  await press(founder, 'Enter days');
  await fill(founder, { starts_on: day(3), ends_on: day(4) });
  await shot(founder, 'workload');

  // Everything else opens without an error.
  for (const view of ['overview', 'inbox', 'weekly', 'compliance/calendar', 'erp', 'finance', 'fundraising', 'fundraising/investors', 'fundraising/messages',
    'fundraising/data_room', 'campaigns', 'grants', 'grants/applications', 'agents', 'skills', 'settings',
    'account', 'team', 'tasks', 'tasks/board', 'admin/people', 'admin/joining', 'admin/teams', 'admin/access', 'admin/security', 'admin/approvals', 'admin/audit', 'sales/leads', 'sales/accounts', 'sales/opportunities', 'sales/orders',
    'agents/runs', 'agents/to_review', 'agents/finance_skills', 'directory', 'directory/investors', 'directory/investor_people',
    'directory/contacts', 'directory/companies/duplicates', 'automations/history', 'automations/recipes', 'automations/rules', 'automations/answered', 'papers',
    'banking', 'banking/accounts', 'banking/rules', 'tax', 'tax/bills', 'tax/portal', 'tax/invoices', 'tax/tds', 'tax/rates', 'tax/setup', 'automations/problems', 'company', 'meetings', 'marketing', 'marketing/calendar',
    'projects', 'spending', 'spending/purchases', 'spending/bills', 'spending/cash', 'documents', 'documents/kind/nda',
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
  for (const view of [weekly, prototype, money, purchase, 'spending/cash', paper, 'banking', 'tax', 'automations/recipes', 'papers', 'campaigns', 'fundraising/investors', 'sales/leads', wall, `${prototype}/work`, 'tasks', 'tasks/board', 'tasks/calendar', 'tasks/workload', 'team', 'account', 'admin/people', 'admin/access']) await go(founder, view);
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
