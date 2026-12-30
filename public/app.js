'use strict';
const $ = id => document.getElementById(id);
const API = '/api/v1';
let busy = null;       // AbortController for the running check
let serverKey = false;

// Text is always added as text, never as HTML: sources are untrusted.
function el(tag, cls, ...kids) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  n.append(...kids.filter(k => k !== null && k !== undefined && k !== ''));
  return n;
}
function link(url, label) {
  let u;
  try { u = new URL(url); } catch { return document.createTextNode(label || url || ''); }
  if (!/^https?:$/.test(u.protocol)) return document.createTextNode(label || url);
  const a = el('a', '', label || u.hostname.replace(/^www\./, ''));
  a.href = u.href; a.rel = 'noreferrer nofollow'; a.target = '_blank';
  return a;
}
function say(message, error = false) {
  $('status').textContent = message;
  $('status').classList.toggle('error', error);
}

/* Tabs */
const tabs = [$('tab-quote'), $('tab-answer')];
function show(tab, focus) {
  for (const t of tabs) {
    const on = t === tab;
    t.setAttribute('aria-selected', on);
    t.tabIndex = on ? 0 : -1;
    $(t.getAttribute('aria-controls')).hidden = !on;
  }
  if (busy) busy.abort();
  $('results').replaceChildren(); say('');
  if (focus) tab.focus();
}
tabs.forEach((t, i) => {
  t.addEventListener('click', () => show(t));
  t.addEventListener('keydown', e => {
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') show(tabs[1 - i], true);
  });
});

/* Requests */
async function run(form, message, work) {
  if (busy) busy.abort();
  const mine = busy = new AbortController();
  const buttons = form.querySelectorAll('.go,.second');
  buttons.forEach(b => b.disabled = true);
  $('results').replaceChildren(); say(message);
  try {
    await work(mine.signal);
  } catch (e) {
    if (mine === busy && e.name !== 'AbortError') {
      say(e.shown ? e.message : 'Could not reach the checker. Check your connection and try again.', true);
    }
  } finally {
    buttons.forEach(b => b.disabled = false);
    if (mine === busy) busy = null;
  }
}
function fail(message) { const e = new Error(message); e.shown = true; return e; }
async function problem(res) {
  const body = await res.json().catch(() => ({}));
  const d = body.detail;
  if (typeof d === 'string') return fail(d);
  if (Array.isArray(d) && d[0]) return fail(String(d[0].msg || '').replace(/^Value error, /, '') || 'Check what you entered.');
  return fail('The check failed. Please try again.');
}
async function post(path, body, signal, headers = {}) {
  const res = await fetch(API + path, {
    method: 'POST', signal, headers: { 'Content-Type': 'application/json', ...headers }, body: JSON.stringify(body),
  });
  if (!res.ok) throw await problem(res);
  return res;
}

/* Quote check */
let pasted = false;
function useSource(on) {
  pasted = on;
  $('url-field').hidden = on; $('source-field').hidden = !on;
  $('swap').textContent = on ? 'Use a link instead' : 'Paste the source text instead';
  $('swap').setAttribute('aria-pressed', on);
}
$('swap').addEventListener('click', () => { useSource(!pasted); $(pasted ? 'source' : 'url').focus(); });

const QUOTE_RESULT = {
  EXACT: ['The source says exactly this', 'good'],
  ALTERED: ['The quote has been changed', 'bad'],
  NOT_FOUND: ['These words are not in the source', 'bad'],
  SOURCE_UNREACHABLE: ['The source could not be read', 'warn'],
};
function quoteCard(r) {
  const [title, tone] = QUOTE_RESULT[r.status];
  const card = el('article', 'result', el('h2', tone, title), el('p', '', r.reason));
  if (r.passage) {
    card.append(el('blockquote', 'passage',
      r.before ? el('span', 'ctx', '…' + r.before.replace(/^\S*\s/, '')) : null, el('mark', '', r.passage),
      r.after ? el('span', 'ctx', r.after.replace(/\s\S*$/, '') + '…') : null));
  }
  if (r.changes.length) {
    const list = el('ul', 'changes');
    for (const c of r.changes) {
      const li = el('li');
      if (c.quoted && c.source) li.append('Quote says ', el('del', '', c.quoted), ' but the source says ', el('strong', '', c.source));
      else if (c.quoted) li.append('Quote adds ', el('del', '', c.quoted));
      else li.append('Quote leaves out ', el('strong', '', c.source));
      list.append(li);
    }
    card.append(list);
  }
  if (r.omissions && r.status === 'EXACT') card.append(el('p', 'note', 'Words were left out where the quote has “…”. Read the full passage to make sure the meaning is the same.'));
  if (r.url) card.append(el('p', 'src', 'Source: ', link(r.url, r.title)));
  return card;
}
$('quote-form').addEventListener('submit', e => {
  e.preventDefault();
  const quote = $('quote').value.trim(), url = $('url').value.trim(), source = $('source').value.trim();
  if (quote.length < 8) { say('Paste the quote you want to check.', true); $('quote').focus(); return; }
  if (pasted ? !source : !url) { say(pasted ? 'Paste the source text.' : 'Add the link to the source.', true); $(pasted ? 'source' : 'url').focus(); return; }
  run(e.target, pasted ? 'Comparing the words…' : 'Opening the source and comparing the words…', async signal => {
    const item = pasted ? { quote, source_text: source } : { quote, url: /^https?:\/\//i.test(url) ? url : 'https://' + url };
    const data = await (await post('/quotes/check', { items: [item] }, signal)).json();
    $('results').replaceChildren(...data.results.map(quoteCard));
    say(''); $('results').focus();
  });
});
$('quote-example').addEventListener('click', () => {
  useSource(false);
  $('quote').value = 'We choose to go to the Moon in this decade and do the other things, not because they are necessary, but because they are hard';
  $('url').value = 'https://en.wikipedia.org/wiki/We_choose_to_go_to_the_Moon';
  $('quote-form').requestSubmit();
});

/* AI answer */
const VERDICT = {
  VERIFIED: ['Supported by evidence', 'good'],
  FALSE: ['Contradicted by evidence', 'bad'],
  UNVERIFIABLE: ['Not enough evidence', 'mute'],
};
$('key').value = sessionStorage.getItem('tl_key') || '';
$('key').addEventListener('input', () => sessionStorage.setItem('tl_key', $('key').value.trim()));

function claimCard(c) {
  const [title, tone] = VERDICT[c.verdict] || VERDICT.UNVERIFIABLE;
  const card = el('article', 'result', el('p', 'verdict ' + tone, title), el('h3', '', c.text));
  if (c.reasoning) card.append(el('p', '', c.reasoning));
  if (c.correction) card.append(el('p', '', el('strong', '', 'Evidence says: '), c.correction));
  const quoted = (c.sources || []).filter(s => s.quote);
  for (const s of quoted) {
    card.append(el('div', 'ev', el('blockquote', 'passage', el('mark', '', s.quote)),
      el('p', 'src', s.stance === 'contradicts' ? 'Contradicts the claim: ' : 'Supports the claim: ', link(s.url, s.title),
        s.copy_of ? ' (same text as another source)' : '')));
  }
  if (quoted.length && c.independent_sources === 1) card.append(el('p', 'note', 'Based on one publisher. Look for a second before relying on it.'));
  return card;
}
function answerText() {
  const text = $('answer').value.trim();
  if (text.length < 10) { say('Paste the AI answer you want to check.', true); $('answer').focus(); return null; }
  return text;
}
$('answer-form').addEventListener('submit', e => {
  e.preventDefault();
  const text = answerText();
  if (!text) return;
  const key = $('key').value.trim();
  if (!serverKey && !key) { say('Add a Gemini API key, or use “Find evidence without AI”.', true); $('key').focus(); return; }
  run(e.target, 'Splitting the answer into claims…', async signal => {
    const res = await post('/verify/stream', { text, mode: 'quick', source_type: 'web' }, signal, key ? { 'X-LLM-Key': key } : {});
    const reader = res.body.getReader(), decoder = new TextDecoder();
    let buffer = '', total = 0, done = 0, report = null;
    const handle = ({ event, data }) => {
      if (event === 'claims_extracted') { total = data.count; if (total) say(`Checking ${total} claim${total === 1 ? '' : 's'}…`); }
      else if (event === 'claim_verified') say(`Checked ${++done} of ${total} claims…`);
      else if (event === 'error') throw fail(data.message || 'The check failed. Please try again.');
      else if (event === 'complete') report = data;
    };
    while (!report) {
      const { value, done: end } = await reader.read();
      if (end) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n'); buffer = lines.pop();
      for (const l of lines) if (l.startsWith('data: ')) handle(JSON.parse(l.slice(6)));
    }
    if (!report) throw fail('The check stopped early. Try a shorter text.');
    if (!report.claims.length) { say(report.error || 'No checkable claims were found.'); return; }
    const order = { FALSE: 0, UNVERIFIABLE: 1, VERIFIED: 2 };
    const cards = [...report.claims].sort((a, b) => order[a.verdict] - order[b.verdict]).map(claimCard);
    const line = `${report.verified} supported, ${report.false} contradicted, ${report.unverifiable} without enough evidence.`
      + (report.skipped_claims ? ` ${report.skipped_claims} more were not checked. Paste a shorter text to cover them.` : '');
    $('results').replaceChildren(el('p', 'summary', line), ...cards);
    say(''); $('results').focus();
  });
});
$('evidence-only').addEventListener('click', () => {
  const text = answerText();
  if (!text) return;
  run($('answer-form'), 'Searching for each sentence…', async signal => {
    const data = await (await post('/evidence', { text: text.slice(0, 5000) }, signal)).json();
    const cards = data.sentences.map(s => {
      const card = el('article', 'result', el('h3', '', s.text));
      if (s.search_failed) card.append(el('p', 'warn', 'The search did not work for this sentence. Try again.'));
      else if (!s.sources.length) card.append(el('p', '', 'Nothing relevant was found.'));
      for (const x of s.sources) card.append(el('div', 'ev', el('blockquote', 'passage', x.passage), el('p', 'src', 'Source: ', link(x.url, x.title))));
      return card;
    });
    $('results').replaceChildren(el('p', 'summary', 'Nothing has been judged. Read each passage and decide for yourself. Up to 6 sentences are searched.'), ...cards);
    say(''); $('results').focus();
  });
});
$('answer-example').addEventListener('click', () => {
  $('answer').value = 'The Eiffel Tower was completed in 1889. It was designed as a permanent monument for the city of Lyon. The tower is about 330 metres tall.';
  $('answer').focus();
});

/* Connect */
$('mcp-url').textContent = location.origin + '/mcp';
$('copy').addEventListener('click', async () => {
  try { await navigator.clipboard.writeText($('mcp-url').textContent); $('copy').textContent = 'Copied'; }
  catch { getSelection().selectAllChildren($('mcp-url')); $('copy').textContent = 'Press Ctrl or ⌘ + C'; }
  setTimeout(() => { $('copy').textContent = 'Copy address'; }, 2500);
});

fetch(API + '/health').then(r => r.json()).then(h => {
  serverKey = h.llm === 'configured';
  $('key-field').hidden = serverKey;
}).catch(() => {});
