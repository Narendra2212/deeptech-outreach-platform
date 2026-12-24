/* My account: password, second sign-in step, where I am signed in, what I may open. */

import { api, date, dateTime } from '../api.js';
import { leave, state, toast } from '../app.js';
import { ask, button, facts, html, panel, pill, reload, show, table, words } from '../ui.js';

const A = '/api/auth';
const password = { name: 'password', label: 'Your password', type: 'password', required: true };
const code = { name: 'code', label: 'Code from the app, or a recovery code', required: true };

/** Recovery codes are shown once, so they stay until the person says they are kept. */
function keep(codes, after) {
  const dialog = document.createElement('dialog');
  dialog.innerHTML = String(html`<h2>Keep these recovery codes</h2>
    <p>Each opens your account once if you lose your phone. They are not shown again. Keep them away from this computer.</p>
    <pre class="output">${codes.join('\n')}</pre>
    <div class="inline-actions"><button type="button" class="primary">I have kept them</button></div>`);
  document.body.append(dialog);
  dialog.addEventListener('close', () => { dialog.remove(); after(); });
  dialog.querySelector('button').addEventListener('click', () => dialog.close());
  dialog.showModal();
}

/** Everything about the caller changed, so start the page afresh. */
const afresh = () => window.location.reload();

export async function renderAccount(host) {
  if (!state.me.verified) {
    show(host, html`<h1>My account</h1><div class="banner info">You are using the shared key, which has no account. Sign in with your own.</div>`);
    return;
  }
  const [me, access] = await Promise.all([
    api.get(`${A}/account`), state.me.must_add_second_step ? { modules: {}, could_ask: [] } : api.get('/api/access/mine'),
  ]);
  const setUp = async (v) => {
    const { secret, picture } = await api.post(`${A}/second-step`, v);
    ask('Scan this with your authenticator app', [
      { name: 'code', label: 'The six digits the app shows', required: true },
    ], async (given) => {
      const { recovery_codes: codes } = await api.post(`${A}/second-step/confirm`, given);
      keep(codes, afresh);
    }, 'Switch on');
    const shown = document.createElement('div');
    shown.innerHTML = String(html`<img class="qr" src="${picture}" alt="Code to scan" />
      <p class="hint">No camera? Type this into the app: <code class="wrap">${secret.match(/.{1,4}/g).join(' ')}</code></p>`);
    [...document.querySelectorAll('dialog[open] h2')].at(-1).after(shown);
  };
  show(host, html`<h1>My account</h1>
    ${state.me.must_add_second_step ? html`<div class="banner warn">The company asks for a second sign-in step. Set it up to go on.</div>` : ''}
    ${panel(me.full_name, facts([
      ['Email', html`${me.name} ${me.email_verified ? pill('confirmed') : ''}`], ['Roles', me.roles.map(words).join(', ')],
      ['Teams', me.teams.join(', ')], ['Good at', me.skills.join(', ')], ['Hours a week', me.weekly_hours],
      ['Morning brief by email', me.wants_mail ? 'yes' : 'no'], ['Access until', me.access_ends_on],
    ]), button('edit', 'Edit'))}
    ${panel('Signing in', html`${facts([
      ['Second step', me.second_step ? html`${pill('on')} Asked for a code at every sign-in` : html`${pill('off')} Your password alone opens this account`],
    ])}<p class="hint">With a second step, a stolen password is not enough. You need an authenticator app on your phone.</p>`,
    html`<div class="inline-actions">${button('password', 'Change password')}
      ${me.second_step
        ? html`${button('codes', 'New recovery codes')}${me.second_step_required ? '' : button('remove', 'Switch off the second step')}`
        : button('second', 'Set up the second step', {}, 'small primary')}</div>`)}
    ${panel('Where I am signed in', table([
      ['Device', (s) => html`<span class="wrap">${s.device ?? 'Unknown'}</span>`], ['Address', (s) => s.address],
      ['Since', (s) => dateTime(s.created_at)], ['Last used', (s) => s.last_seen_at && dateTime(s.last_seen_at)],
      ['', (s) => (s.is_this_one ? 'this one' : button('end', 'Sign out', { id: s.id }))],
    ], me.sessions), me.sessions.length > 1 ? button('others', 'Sign out all others') : '')}
    ${state.me.must_add_second_step ? '' : html`${panel('What I can open', table([
      ['Area', ([name]) => words(name)], ['I may', ([, may]) => may.join(', ') || 'nothing'],
    ], Object.entries(access.modules)), access.could_ask.length ? button('ask', 'Ask for more access', {}, 'primary') : '')}
    ${me.grants.length ? panel('Extra access', table([
      ['What', (g) => g.permission.replace('.', ': ')], ['State', (g) => pill(g.is_live || g.stage !== 'active' ? g.stage : 'ended')],
      ['Until', (g) => g.ends_on && date(g.ends_on)], ['Reason', (g) => g.reason], ['Decided by', (g) => g.decided_by],
    ], me.grants)) : ''}`}
    ${panel('Recent sign-ins', table([
      ['When', (e) => dateTime(e.at)], ['What', (e) => words(e.kind)], ['Result', (e) => pill(e.ok ? 'succeeded' : 'failed')],
      ['Address', (e) => e.address], ['Device', (e) => html`<span class="wrap">${e.device ?? ''}</span>`],
    ], me.history))}`, {
    edit: () => ask('Edit my details', [
      { name: 'full_name', label: 'Name', required: true, value: me.full_name },
      { name: 'skills', label: 'Good at', value: me.skills.join(', '), hint: 'Separate with commas. Tasks with the same label are offered to you first.' },
      { name: 'wants_mail', label: 'Send me the morning brief by email', type: 'checkbox', value: me.wants_mail },
    ], async (v) => {
      await api.patch(`${A}/account`, { ...v, skills: (v.skills ?? '').split(',').map((s) => s.trim()).filter(Boolean) });
      reload();
    }),
    password: () => ask('Change password', [
      { name: 'current', label: 'Current password', type: 'password', required: true },
      { name: 'new', label: 'New password', type: 'password', required: true, hint: 'At least 12 characters. You will be signed out everywhere.' },
    ], async (v) => { await api.post(`${A}/password`, v); leave(); }),
    second: () => ask('Set up the second step', [password], setUp, 'Next'),
    codes: () => ask('New recovery codes', [password, code], async (v) => {
      keep((await api.post(`${A}/second-step/codes`, v)).recovery_codes, reload);
    }, 'Make new codes'),
    remove: () => ask('Switch off the second step', [password, code], async (v) => {
      await api.post(`${A}/second-step/remove`, v);
      afresh();
    }, 'Switch off'),
    end: async ({ id }) => { await api.del(`${A}/sessions/${id}`); reload(); },
    others: async () => { await api.del(`${A}/sessions`); toast('Signed out everywhere else'); reload(); },
    ask: () => ask('Ask for more access', [
      { name: 'permission', label: 'What', required: true, options: access.could_ask.map((p) => [p, p.replace('.', ': ')]) },
      { name: 'reason', label: 'What you need it for', type: 'textarea', required: true },
      { name: 'ends_on', label: 'Until', type: 'date', hint: 'Leave empty if there is no end.' },
    ], async (v) => { await api.post('/api/access/requests', v); toast('Asked. You will be told.'); reload(); }, 'Ask'),
  });
}
