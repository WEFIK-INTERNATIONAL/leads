// Runs apps_script/Code.gs against small stand-ins for the Google services. Called by tests/test_apps_script.py.
const fs = require('fs'), path = require('path'), vm = require('vm'), assert = require('assert');
const code = fs.readFileSync(path.join(__dirname, '../apps_script/Code.gs'), 'utf8');
const HEAD = ['Lead ID', 'Business Name', 'Email', 'Email Status', 'Auto-Verification Status', 'Human Review',
  'Approved To Email', 'Lead Status', 'Email Sent Date', 'Email Result', 'Gmail Draft ID', 'Gmail Thread ID',
  'Draft Subject', 'Draft Body'];

function world(o = {}) {
  const row = ['WL-000001', 'Lotus', 'hello@lotus.in', 'Verified from official source', 'Auto-Verified', 'Approved', true,
    'New', '', '', o.draftId || '', o.threadId || '', 'Hi', 'Body'];
  const grid = { Leads: [[], HEAD, row], 'Do Not Contact': [['p', 'e', 'd']], 'Outreach Log': [[]] };
  const w = { grid, row, sends: [], sent: o.sentBefore ? [thread([])] : [], props: {} };
  const cfg = { SEND_ENABLED: true, SEND_DAILY_CAP: 20, GMAIL_LABEL: 'L', SENDER_NAME: 'S', REPLY_SCAN_DAYS: 14, ...o.cfg };
  function thread(messages) { const t = { getId: () => 'T1', getMessages: () => (messages.length ? messages : [{ getThread: () => t }]),
    getMessageCount: () => messages.length || 1, addLabel() { if (o.labelFails) throw new Error('label service down'); } }; return t; }
  const sheet = (n) => ({ getName: () => n, getLastRow: () => grid[n].length, getLastColumn: () => HEAD.length,
    appendRow: (r) => grid[n].push(r),
    getRange: (r, c, nr = 1, nc = 1) => ({
      getValues: () => grid[n].slice(r - 1, r - 1 + nr).map((x) => Array.from({ length: nc }, (_, k) => x[c - 1 + k] ?? '')),
      setValue: (v) => { grid[n][r - 1][c - 1] = v; } }) });
  const send = (how) => { if (o.sendFails) throw new Error('gmail down'); w.sends.push(how); w.sent.push(thread([])); };
  const ctx = { console: { warn() {} }, Utilities: { sleep() {}, formatDate: () => '2026-12-11' },
    Session: { getActiveUser: () => ({ getEmail: () => '' }), getEffectiveUser: () => ({ getEmail: () => 'team@wefik.in' }), getScriptTimeZone: () => 'x' },
    LockService: { getScriptLock: () => ({ tryLock: () => true, releaseLock() {} }) },
    MailApp: { getRemainingDailyQuota: () => 100 }, ScriptApp: { getProjectTriggers: () => [] },
    PropertiesService: { getScriptProperties: () => ({ getProperty: (k) => w.props[k], setProperty: (k, v) => { w.props[k] = v; } }) },
    SpreadsheetApp: { flush() {}, getActive: () => ({ toast() {}, getSheetByName: sheet,
      getRangeByName: (k) => ({ getValue: () => cfg[k.slice(4)] ?? '' }) }) },
    GmailApp: { search: (q) => (q.includes('in:sent') ? w.sent : q.startsWith('label:') ? [thread(o.messages || [])] : []),
      getDraft: (id) => { if (o.draftGone) throw new Error('gone'); return { send() { send('draft'); return { getThread: () => thread([]) }; } }; },
      sendEmail: () => send('new'), getAliases: () => ['sales@wefik.in'], getUserLabelByName: () => ({}), createLabel: () => ({}) } };
  vm.createContext(ctx); vm.runInContext(code, ctx);
  w.ctx = ctx; w.cell = (h) => row[HEAD.indexOf(h)];
  w.tick = () => { try { ctx.sendTick(); } catch (e) { w.error = e; } };
  return w;
}
const message = (from, body) => ({ getFrom: () => from, getPlainBody: () => body });
const tests = {
  'sends once and marks the row'() {
    const w = world(); w.tick(); w.tick();
    assert.deepStrictEqual(w.sends, ['new']); assert.strictEqual(w.cell('Email Result'), 'Sent');
    assert.strictEqual(w.props['sent_2026-12-11'], '1');
  },
  'a label failure never causes a second email'() {
    const w = world({ labelFails: true }); w.tick(); w.tick(); w.tick(); assert.strictEqual(w.sends.length, 1);
  },
  'a Gmail failure never causes repeated attempts'() {
    const w = world({ sendFails: true }); w.tick(); w.tick();
    assert.strictEqual(w.cell('Email Result'), 'Sending'); assert.ok(w.cell('Email Sent Date'));
  },
  'a draft sent by hand is not sent again'() {
    const w = world({ draftId: 'D1', draftGone: true, sentBefore: true }); w.tick();
    assert.deepStrictEqual(w.sends, []); assert.strictEqual(w.cell('Email Result'), 'Sent by hand');
  },
  'an existing draft is the one that is sent'() {
    const w = world({ draftId: 'D1' }); w.tick(); assert.deepStrictEqual(w.sends, ['draft']);
  },
  'unsubscribe from another address counts'() {
    const w = world({ threadId: 'T1', messages: [message('Owner <owner@gmail.com>', 'Please unsubscribe')] });
    w.ctx.checkReplies(); assert.strictEqual(w.cell('Lead Status'), 'Do Not Contact');
    assert.deepStrictEqual(w.grid['Do Not Contact'].slice(1).map((r) => r[1]), ['hello@lotus.in', 'owner@gmail.com']);
  },
  'our own footer is not an unsubscribe'() {
    const w = world({ threadId: 'T1', messages: [message('WEFIK <sales@wefik.in>', 'Reply "unsubscribe" to stop')] });
    w.ctx.checkReplies(); assert.strictEqual(w.cell('Lead Status'), 'New');
  },
};
let failed = 0;
for (const [name, run] of Object.entries(tests)) {
  try { run(); console.log('ok   ' + name); } catch (e) { failed++; console.log('FAIL ' + name + ': ' + e.message.split('\n')[0]); }
}
process.exit(failed ? 1 : 0);
