/**
 * WEFIK Lead Engine — Sheet UI (Apps Script). UI ONLY: menu, edit helpers, Gmail drafts and (gated) sending.
 * All discovery, verification and scoring happens in the Python worker; this file never fetches websites
 * and never calls AI.
 *
 *  - Needs Review: pick Approve / Reject / Need more info in column A -> written to Leads (Human Review,
 *    Reviewed By, Reviewed Date). Low-confidence leads only become "Approved" through a person doing this.
 *  - Phone Contacts: pick a DND result in column A -> Leads "DND Checked". "Ready To Call" needs DND = Clear.
 *  - Outreach Log: type a Lead ID -> business, date, logged-at/by fill in. "Asked not to contact" -> DNC.
 *  - Leads: Lead Status "Do Not Contact" -> the phone/email/domain is added to the Do Not Contact tab.
 *  - Gmail: drafts by default. Sending is OFF until an admin sets SEND_ENABLED = TRUE on Config.
 *    Max SEND_DAILY_CAP per day, one email per 5-minute tick with a random pause (spaced sends).
 *  - "Check replies and bounces": bounce -> email Bounced + DNC; "unsubscribe"/"stop" -> DNC (permanent).
 * Secrets: none needed here. Nothing is stored in cells except what the team sees.
 */

var LEADS = 'Leads', HEADER_ROW = 2, FIRST_ROW = 3, VIEW_FIRST_ROW = 4;
var DNC_TAB = 'Do Not Contact', LOG_TAB = 'Outreach Log';
var ST = {
  AUTO_VERIFIED: 'Auto-Verified', APPROVED: 'Approved', REJECTED: 'Rejected', MORE: 'Need more info',
  CONTACT_VERIFIED: 'Verified from official source', BOUNCED: 'Bounced', DNC: 'Do Not Contact',
  DND_CLEAR: 'Clear'
};
var DECISION = { 'Approve': ST.APPROVED, 'Reject': ST.REJECTED, 'Need more info': ST.MORE };

/* ============================== menu ============================== */
function onOpen() {
  SpreadsheetApp.getUi().createMenu('WEFIK')
    .addItem('Create Gmail drafts for approved leads', 'createGmailDrafts')
    .addItem('Check replies and bounces', 'checkReplies')
    .addSeparator()
    .addItem('Start sending approved emails (admins)', 'startSending')
    .addItem('Stop sending', 'stopSending')
    .addSeparator()
    .addItem('Install edit helper (once per person)', 'installTriggers')
    .addItem('Open Start Here', 'openStartHere')
    .addToUi();
}

function openStartHere() { SpreadsheetApp.getActive().getSheetByName('Start Here').activate(); }

function installTriggers() {
  var ss = SpreadsheetApp.getActive();
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'onEditInstalled') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('onEditInstalled').forSpreadsheet(ss).onEdit().create();
  toast_('Edit helper installed. Your name will be recorded on reviews and log entries.');
}

/* ============================== helpers ============================== */
function cfg_(key) {
  var r = SpreadsheetApp.getActive().getRangeByName('CFG_' + key);
  return r ? r.getValue() : '';
}
function toast_(msg) { SpreadsheetApp.getActive().toast(msg, 'WEFIK', 8); }
function today_() { return Utilities.formatDate(new Date(), Session.getScriptTimeZone(), 'yyyy-MM-dd'); }
function user_() { return Session.getActiveUser().getEmail() || ''; }

function isAdmin_() {
  var me = user_().toLowerCase();
  if (!me) return false;
  var owner = (SpreadsheetApp.getActive().getOwner() || { getEmail: function () { return ''; } }).getEmail().toLowerCase();
  var admins = String(cfg_('ADMIN_EMAILS') || '').toLowerCase().split(',').map(function (s) { return s.trim(); });
  return me === owner || admins.indexOf(me) >= 0;
}

/** Column map from the Leads header row (row 2), so the script survives column moves. */
function cols_(sheet) {
  var h = sheet.getRange(HEADER_ROW, 1, 1, sheet.getLastColumn()).getValues()[0];
  var m = {};
  h.forEach(function (name, i) { if (name) m[String(name).trim()] = i + 1; });
  return m;
}

/** Leads row number for a Lead ID (or 0). */
function findLeadRow_(sheet, leadId) {
  if (!leadId) return 0;
  var last = sheet.getLastRow();
  if (last < FIRST_ROW) return 0;
  var ids = sheet.getRange(FIRST_ROW, 1, last - FIRST_ROW + 1, 1).getValues();
  for (var i = 0; i < ids.length; i++) if (String(ids[i][0]) === String(leadId)) return FIRST_ROW + i;
  return 0;
}

function readLeads_() {
  var sh = SpreadsheetApp.getActive().getSheetByName(LEADS);
  var c = cols_(sh);
  var last = sh.getLastRow();
  var rows = last >= FIRST_ROW ? sh.getRange(FIRST_ROW, 1, last - FIRST_ROW + 1, sh.getLastColumn()).getValues() : [];
  return { sheet: sh, c: c, rows: rows };
}

function val_(d, row, header) { return d.c[header] ? row[d.c[header] - 1] : ''; }
function setCell_(d, rowIndex0, header, value) {
  if (!d.c[header]) return;
  d.sheet.getRange(FIRST_ROW + rowIndex0, d.c[header]).setValue(value);
  d.rows[rowIndex0][d.c[header] - 1] = value;
}

function domainOf_(email) { return String(email || '').split('@')[1] || ''; }
function digits10_(phone) { var d = String(phone || '').replace(/\D/g, ''); return d.slice(-10); }

/** DNC sets (phones by last 10 digits, emails, domains). The list is permanent: rows are only ever added. */
function loadDnc_() {
  var sh = SpreadsheetApp.getActive().getSheetByName(DNC_TAB);
  var out = { phone: {}, email: {}, domain: {} };
  if (sh.getLastRow() < 2) return out;
  sh.getRange(2, 1, sh.getLastRow() - 1, 3).getValues().forEach(function (r) {
    if (r[0]) out.phone[digits10_(r[0])] = true;
    if (r[1]) out.email[String(r[1]).trim().toLowerCase()] = true;
    if (r[2]) out.domain[String(r[2]).replace(/^https?:\/\//, '').replace(/^www\./, '').split('/')[0].toLowerCase()] = true;
  });
  return out;
}

function addDnc_(phone, email, domain, reason, leadId) {
  var sh = SpreadsheetApp.getActive().getSheetByName(DNC_TAB);
  sh.appendRow([phone ? "'" + String(phone).replace(/^'/, '') : '', email || '', domain || '', reason, new Date(),
                user_() || 'Apps Script', leadId || '']);
}

/* ============================== edit helpers ============================== */
function onEditInstalled(e) { handleEdit_(e); }

function handleEdit_(e) {
  if (!e || !e.range) return;
  var sh = e.range.getSheet(), name = sh.getName(), row = e.range.getRow(), col = e.range.getColumn();
  if (e.range.getNumRows() > 1 || e.range.getNumColumns() > 1) return;
  var lock = LockService.getDocumentLock();
  if (!lock.tryLock(10000)) return;
  try {
    if (name === 'Needs Review' && col === 1 && row >= VIEW_FIRST_ROW) reviewDecision_(sh, row, e.value);
    else if (name === 'Phone Contacts' && col === 1 && row >= VIEW_FIRST_ROW) dndDecision_(sh, row, e.value);
    else if (name === LOG_TAB && row >= 2) logEdit_(sh, row, col);
    else if (name === LEADS && row >= FIRST_ROW) leadsEdit_(sh, row, col, e.value);
  } finally {
    lock.releaseLock();
  }
}

function reviewDecision_(view, row, choice) {
  var status = DECISION[choice];
  if (!status) return;
  var leadId = view.getRange(row, 2).getValue();
  var reviewer = String(view.getRange(2, 2).getValue() || user_() || '');
  if (!reviewer) { toast_('Type your name in B2 first.'); view.getRange(row, 1).clearContent(); return; }
  var d = readLeads_();
  var r = findLeadRow_(d.sheet, leadId);
  if (!r) { toast_('Lead ' + leadId + ' not found in Leads.'); return; }
  d.sheet.getRange(r, d.c['Human Review']).setValue(status);
  d.sheet.getRange(r, d.c['Reviewed By']).setValue(reviewer);
  d.sheet.getRange(r, d.c['Reviewed Date']).setValue(new Date());
  view.getRange(row, 1).clearContent();      // the row leaves the view once decided
  toast_(leadId + ': ' + status);
}

function dndDecision_(view, row, choice) {
  if (!choice) return;
  var leadId = view.getRange(row, 2).getValue();
  var d = readLeads_();
  var r = findLeadRow_(d.sheet, leadId);
  if (!r) return;
  d.sheet.getRange(r, d.c['DND Checked']).setValue(choice);
  view.getRange(row, 1).clearContent();
  toast_(leadId + ': DND ' + choice);
}

function logEdit_(sh, row, col) {
  var vals = sh.getRange(row, 1, 1, 10).getValues()[0];
  var leadId = vals[1];
  if (col === 2 && leadId) {
    var d = readLeads_();
    var r = findLeadRow_(d.sheet, leadId);
    if (!r) { toast_('Unknown Lead ID ' + leadId); return; }
    if (!vals[0]) sh.getRange(row, 1).setValue(new Date());
    sh.getRange(row, 3).setValue(d.sheet.getRange(r, d.c['Business Name']).getValue());
    if (!vals[8]) sh.getRange(row, 9).setValue(new Date());
    if (!vals[9]) sh.getRange(row, 10).setValue(user_() || String(vals[4] || ''));
  }
  if (col === 6 && vals[5] === 'Asked not to contact' && leadId) {
    var d2 = readLeads_();
    var r2 = findLeadRow_(d2.sheet, leadId);
    if (r2) {
      d2.sheet.getRange(r2, d2.c['Lead Status']).setValue(ST.DNC);
      leadToDnc_(d2, r2, 'Asked not to contact (Outreach Log)');
    }
  }
}

function leadsEdit_(sh, row, col, value) {
  var d = readLeads_();
  if (col === d.c['Lead Status'] && value === ST.DNC) leadToDnc_(d, row, 'Lead Status set to Do Not Contact');
}

function leadToDnc_(d, row, reason) {
  var r = d.sheet.getRange(row, 1, 1, d.sheet.getLastColumn()).getValues()[0];
  var phone = d.c['Phone'] ? r[d.c['Phone'] - 1] : '';
  var email = d.c['Email'] ? r[d.c['Email'] - 1] : '';
  addDnc_(phone, email, '', reason, r[0]);
  toast_(r[0] + ' added to Do Not Contact.');
}

/* ============================== Gmail drafts ============================== */
function eligible_(d, row, dnc) {
  if (String(val_(d, row, 'Lead ID')).indexOf('SAMPLE-') === 0) return 'sample row';
  if (val_(d, row, 'Auto-Verification Status') !== ST.AUTO_VERIFIED) return 'not auto-verified';
  if (val_(d, row, 'Human Review') !== ST.APPROVED) return 'not approved by a person';
  if (val_(d, row, 'Email Status') !== ST.CONTACT_VERIFIED || !val_(d, row, 'Email')) return 'no verified email';
  if (val_(d, row, 'Approved To Email') !== true) return 'Approved To Email not ticked';
  if (['Do Not Contact', 'Won', 'Lost'].indexOf(val_(d, row, 'Lead Status')) >= 0) return 'lead closed';
  var email = String(val_(d, row, 'Email')).toLowerCase();
  if (dnc.email[email] || dnc.domain[domainOf_(email)]) return 'on Do Not Contact';
  if (val_(d, row, 'Email Sent Date')) return 'already sent';
  return '';
}

function senderReady_() { return !!(String(cfg_('SENDER_NAME')).trim() && String(cfg_('SENDER_ADDRESS')).trim()); }

function footer_() {
  var lines = ['', '—', cfg_('SENDER_NAME'), cfg_('SENDER_COMPANY'), cfg_('SENDER_PHONE'), cfg_('SENDER_WEBSITE'),
               cfg_('SENDER_ADDRESS')].filter(function (x) { return x !== '' && x !== null; });
  return '\n' + lines.join('\n') + '\n\n' + cfg_('UNSUBSCRIBE_LINE');
}

function createGmailDrafts() {
  if (!senderReady_()) { toast_('Fill SENDER_NAME and SENDER_ADDRESS on Config first.'); return; }
  var d = readLeads_(), dnc = loadDnc_(), made = 0, skipped = 0;
  d.rows.forEach(function (row, i) {
    if (eligible_(d, row, dnc) || val_(d, row, 'Gmail Draft ID')) { skipped++; return; }
    var subj = val_(d, row, 'Draft Subject'), body = val_(d, row, 'Draft Body');
    if (!subj || !body) { skipped++; return; }
    var draft = GmailApp.createDraft(val_(d, row, 'Email'), subj, body + footer_());
    setCell_(d, i, 'Gmail Draft ID', draft.getId());
    setCell_(d, i, 'Email Result', 'Gmail draft created ' + today_() + ' - review in Gmail > Drafts');
    made++;
  });
  toast_('Gmail drafts created: ' + made + ' (skipped ' + skipped + ').');
}

/* ============================== sending (admins, gated) ============================== */
function startSending() {
  if (!isAdmin_()) { toast_('Only the owner or ADMIN_EMAILS can start sending.'); return; }
  if (cfg_('SEND_ENABLED') !== true) { toast_('Sending is OFF. An admin must set SEND_ENABLED = TRUE on Config.'); return; }
  if (!senderReady_()) { toast_('Fill SENDER_NAME and SENDER_ADDRESS on Config first.'); return; }
  stopSending(true);
  ScriptApp.newTrigger('sendTick').timeBased().everyMinutes(5).create();
  toast_('Sending started: one email every ~5 minutes, max ' + cfg_('SEND_DAILY_CAP') + ' per day.');
}

function stopSending(silent) {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'sendTick') ScriptApp.deleteTrigger(t);
  });
  if (silent !== true) toast_('Sending stopped.');
}

function sentToday_() {
  var props = PropertiesService.getScriptProperties();
  return Number(props.getProperty('sent_' + today_()) || 0);
}

/** The thread of the last email this Gmail account sent to the address, or null. */
function sentThread_(email) {
  var th = GmailApp.search('in:sent to:' + email, 0, 1);
  return th.length ? th[0] : null;
}

function labelName_() { return String(cfg_('GMAIL_LABEL') || '').trim() || 'WEFIK Outreach'; }
function label_() { return GmailApp.getUserLabelByName(labelName_()) || GmailApp.createLabel(labelName_()); }

/** Every address this account sends from, lowercase. */
function ownAddresses_() {
  return [Session.getEffectiveUser().getEmail()].concat(GmailApp.getAliases())
    .map(function (a) { return String(a).toLowerCase(); }).filter(String);
}

/** One email per tick: re-checks every rule at send time. */
function sendTick() {
  if (cfg_('SEND_ENABLED') !== true) { stopSending(true); return; }
  var cap = Number(cfg_('SEND_DAILY_CAP') || 20);
  if (sentToday_() >= cap || MailApp.getRemainingDailyQuota() < 5) return;
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(30000)) return;
  try {
    var d = readLeads_(), dnc = loadDnc_();
    for (var i = 0; i < d.rows.length; i++) {
      var row = d.rows[i];
      if (eligible_(d, row, dnc)) continue;
      var subj = val_(d, row, 'Draft Subject'), body = val_(d, row, 'Draft Body');
      if (!subj || !body) continue;
      // Ticks are 5 minutes apart (always more than SEND_MAX_GAP_SECONDS); add a little random jitter on top.
      Utilities.sleep(Math.floor(Math.random() * 30000));
      var draftId = val_(d, row, 'Gmail Draft ID'), thread = null, draft = null, already = false;
      // A person may have sent (or already emailed from) this Gmail account by hand: never write to them twice.
      thread = sentThread_(val_(d, row, 'Email'));
      already = !!thread;
      if (!already && draftId) {
        try { draft = GmailApp.getDraft(draftId); } catch (e) { draft = null; }
      }
      // The row is marked BEFORE the email leaves. If anything below fails, one email may go unsent and a person sees
      // "Sending"; the other way round the same business would get the same email every five minutes.
      setCell_(d, i, 'Email Sent Date', new Date());
      setCell_(d, i, 'Email Result', already ? 'Sent by hand' : 'Sending');
      SpreadsheetApp.flush();
      if (!already) {
        PropertiesService.getScriptProperties().setProperty('sent_' + today_(), String(sentToday_() + 1));
        if (draft) {
          thread = draft.send().getThread();
        } else {
          GmailApp.sendEmail(val_(d, row, 'Email'), subj, body + footer_(), { name: cfg_('SENDER_NAME') });
          thread = sentThread_(val_(d, row, 'Email'));
        }
        setCell_(d, i, 'Email Result', 'Sent');
      }
      if (thread) {
        setCell_(d, i, 'Gmail Thread ID', thread.getId());
        try { thread.addLabel(label_()); } catch (e) { console.warn('Could not label the thread: ' + e); }
      }
      if (!val_(d, row, 'Lead Status') || val_(d, row, 'Lead Status') === 'New') setCell_(d, i, 'Lead Status', 'Contacted');
      SpreadsheetApp.getActive().getSheetByName(LOG_TAB).appendRow([new Date(), row[0], val_(d, row, 'Business Name'),
        'Email', user_() || 'Apps Script', 'Email sent', subj, already ? 'Sent by hand from Gmail' : '', new Date(),
        'Apps Script']);
      return;                                   // exactly one per tick = spaced sends
    }
  } finally {
    lock.releaseLock();
  }
}

/* ============================== replies, bounces, unsubscribes ============================== */
function checkReplies() {
  var days = Number(cfg_('REPLY_SCAN_DAYS') || 14);
  var d = readLeads_(), byThread = {}, byEmail = {};
  d.rows.forEach(function (row, i) {
    var t = val_(d, row, 'Gmail Thread ID');
    if (t) byThread[t] = i;
    var e = String(val_(d, row, 'Email') || '').toLowerCase();
    if (e && val_(d, row, 'Email Sent Date')) byEmail[e] = i;
  });
  var replies = 0, bounces = 0, unsubs = 0, own = ownAddresses_();
  var threads = GmailApp.search('label:"' + labelName_() + '" newer_than:' + days + 'd', 0, 200)
    .concat(GmailApp.search('from:(mailer-daemon OR postmaster) newer_than:' + days + 'd', 0, 100));
  threads.forEach(function (th) {
    th.getMessages().forEach(function (m) {
      var from = m.getFrom().toLowerCase(), body = m.getPlainBody();
      var i = byThread[th.getId()];
      if (/mailer-daemon|postmaster/.test(from)) {
        for (var e in byEmail) if (body.toLowerCase().indexOf(e) >= 0) { i = byEmail[e]; break; }
        if (i === undefined || val_(d, d.rows[i], 'Email Result') === ST.BOUNCED) return;
        setCell_(d, i, 'Email Result', ST.BOUNCED);
        addDnc_('', val_(d, d.rows[i], 'Email'), '', 'Email bounced', d.rows[i][0]);
        bounces++;
        return;
      }
      // Anyone in this lead's thread except us counts: people often answer from another address, and "stop" is "stop".
      if (i === undefined || own.some(function (a) { return from.indexOf(a) >= 0; })) return;
      var firstLines = body.split('\n').slice(0, 8).join(' ').toLowerCase();
      if (/\bunsubscribe\b|\bstop\b|do not (contact|email)|remove me/.test(firstLines)) {
        if (val_(d, d.rows[i], 'Lead Status') === ST.DNC) return;
        setCell_(d, i, 'Lead Status', ST.DNC);
        setCell_(d, i, 'Email Result', 'Unsubscribed');
        var written = String(val_(d, d.rows[i], 'Email')).toLowerCase(), sender = (from.match(/[^\s<>"]+@[^\s<>"]+/) || [''])[0];
        addDnc_('', written, '', 'Asked to unsubscribe (email reply)', d.rows[i][0]);
        if (sender && sender !== written) addDnc_('', sender, '', 'Asked to unsubscribe (email reply)', d.rows[i][0]);
        unsubs++;
      } else if (val_(d, d.rows[i], 'Email Result') !== 'Replied') {
        setCell_(d, i, 'Email Result', 'Replied');
        if (['New', 'Contacted', ''].indexOf(val_(d, d.rows[i], 'Lead Status')) >= 0) setCell_(d, i, 'Lead Status', 'Replied');
        replies++;
      }
    });
  });
  toast_('Replies: ' + replies + ', bounces: ' + bounces + ', unsubscribes: ' + unsubs + ' (added to Do Not Contact).');
}
