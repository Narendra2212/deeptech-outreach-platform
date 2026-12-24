/* Everything before the application opens: signing in, the second step, asking
 * for an account, invitations, and a forgotten password.
 */

import { api, clearApiKey, setApiKey, setToken } from './api.js';
import { html } from './ui.js';

const at = (id) => document.getElementById(id);
const gate = at('gate');
const signIn = at('gate-form');
const step = at('gate-step');
const LINKS = /^#\/(join|reset|confirm)\/([\w-]+)$/;
const LENGTH = 'At least 12 characters. A few unrelated words are easy to remember and hard to guess.';

/** Told by the shell what to do once somebody is in. */
let enter;

function fail(node, error) {
  node.textContent = error.message;
  node.hidden = false;
}

/** Replace the card with one small form. */
function open(title, intro, fields, label, save) {
  step.innerHTML = String(html`<h1>${title}</h1>${intro ? html`<p class="muted">${intro}</p>` : ''}
    ${fields.map(({ name, text, type = 'text', hint, value, optional, auto = 'off' }) => html`
      <label for="step-${name}">${text}</label>
      <input id="step-${name}" name="${name}" type="${type}" value="${value ?? ''}" autocomplete="${auto}"
        ${optional ? '' : html`required`} />${hint ? html`<p class="hint">${hint}</p>` : ''}`)}
    <p class="error" role="alert" hidden></p>
    ${label ? html`<button type="submit" class="primary">${label}</button>` : ''}
    <p class="gate-links"><button type="button" class="link" data-back>Back to sign in</button></p>`);
  signIn.hidden = true;
  step.hidden = false;
  gate.hidden = false;
  step.querySelector('[data-back]').addEventListener('click', () => openSignIn());
  step.querySelector('input')?.focus();
  step.onsubmit = async (event) => {
    event.preventDefault();
    const note = step.querySelector('.error');
    const button = step.querySelector('[type=submit]');
    const values = Object.fromEntries(new FormData(step));
    note.hidden = true;
    if ('again' in values) {
      if (values.again !== values.password) return fail(note, new Error('The two passwords differ'));
      delete values.again;
    }
    button.disabled = true;
    try {
      await save(values);
    } catch (error) {
      fail(note, error);
    } finally {
      button.disabled = false;
    }
    return undefined;
  };
}

const say = (title, text) => open(title, text, [], '', null);
const twice = [
  { name: 'password', text: 'Choose a password', type: 'password', auto: 'new-password', hint: LENGTH },
  { name: 'again', text: 'The same password again', type: 'password', auto: 'new-password' },
];

async function entered(reply) {
  setToken(reply.token);
  await (await enter())();
}

function askCode(ticket) {
  open('One more step', 'Type the code your authenticator app shows for this account, or one of your recovery codes.', [
    { name: 'code', text: 'Code', auto: 'one-time-code' },
  ], 'Continue', async ({ code }) => {
    await entered(await api.post('/api/auth/login/code', { ticket, code }));
    step.hidden = true;
  });
}

export async function openSignIn() {
  step.hidden = true;
  step.innerHTML = '';
  signIn.hidden = false;
  gate.hidden = false;
  at('gate-email').focus();
  const options = await api.get('/api/auth/options').catch(() => null);
  at('gate-sign-up').hidden = !options?.sign_up;
  if (options?.first_run) signIn.querySelector('details').open = true;
}

const join = async (token) => {
  let who;
  try {
    who = await api.post('/api/auth/invitation', { token });
  } catch (error) {
    say('Your invitation', error.message);
    return;
  }
  open(`Welcome, ${who.full_name}`, `Your account is for ${who.email}.`, [
    { name: 'full_name', text: 'Your name', value: who.full_name, auto: 'name' }, ...twice,
  ], 'Open my account', async (v) => {
    say('Done', (await api.post('/api/auth/join', { token, ...v })).message);
  });
};

const reset = (token) => open('Set a new password', 'You will be signed out everywhere else.', twice, 'Save password', async (v) => {
  await api.post('/api/auth/reset', { token, ...v });
  say('Your password is changed', 'Sign in with the new one.');
});

const confirm = (token) => open('Confirm your address', 'Type the password you chose when you asked for the account.', [
  { name: 'password', text: 'Password', type: 'password', auto: 'current-password' },
], 'Confirm', async (v) => {
  say('Address confirmed', (await api.post('/api/auth/confirm', { token, ...v })).message);
});

/** Open the page of a link from an email. The secret leaves the address bar at once. */
export function openLink() {
  const [, kind, token] = window.location.hash.match(LINKS) ?? [];
  if (!kind) return false;
  window.history.replaceState(null, '', window.location.pathname);
  // Nobody else's session may stay open behind the new account.
  clearApiKey();
  ({ join, reset, confirm })[kind](token);
  return true;
}

export function startGate(whenIn) {
  enter = whenIn;
  signIn.addEventListener('submit', async (event) => {
    event.preventDefault();
    const note = at('gate-error');
    note.hidden = true;
    clearApiKey();
    try {
      if (at('gate-email').value) {
        const reply = await api.post('/api/auth/login', {
          email: at('gate-email').value.trim(), password: at('gate-password').value,
        });
        at('gate-password').value = '';
        if (reply.needs_code) askCode(reply.ticket);
        else await entered(reply);
      } else {
        setApiKey(at('gate-key').value.trim());
        const go = await enter();
        at('gate-key').value = '';
        await go();
      }
    } catch (error) {
      clearApiKey();
      fail(note, error);
    }
  });
  at('gate-forgot').addEventListener('click', () => open('A new password', 'We send a link to your address.', [
    { name: 'email', text: 'Email', type: 'email', auto: 'username', value: at('gate-email').value },
  ], 'Send the link', async (v) => {
    say('Thank you', (await api.post('/api/auth/forgot', v)).message);
  }));
  at('gate-sign-up').addEventListener('click', () => open('Ask for an account', 'We check your address by email. An administrator then decides what you can open.', [
    { name: 'full_name', text: 'Your name', auto: 'name' },
    { name: 'email', text: 'Work email', type: 'email', auto: 'username' }, ...twice,
    { name: 'note', text: 'What you need it for', optional: true },
  ], 'Ask for an account', async ({ note, ...v }) => {
    say('Look in your mailbox', (await api.post('/api/auth/sign-up', { ...v, ...(note ? { note } : {}) })).message);
  }));
}
