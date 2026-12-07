// Load the «Qamar Circuits» demo data (gen_qamar.py's seed.json) through the API, as the signed-in owner in a Chrome
// started with --remote-debugging-port (default 9334). Every call runs inside the ProcurePilot tab with that tab's own
// session, so this script never sees a password or token. Idempotency keys are derived from fixed names, so a re-run
// returns the same rows instead of duplicating them. Refuses to run against any workspace but Qamar Circuits.
// usage: NODE_PATH=apps/web/node_modules node seed_qamar.cjs <out dir> setup|rfqs|quotes|status
const { chromium } = require('@playwright/test');
const crypto = require('crypto'); const fs = require('fs'); const path = require('path');
const ORIGIN = 'https://procurepilot.iron-sys.com'; const BASE = ORIGIN + '/api/v1';
const OUT = path.resolve(process.argv[2]); const PHASE = process.argv[3];
const S = JSON.parse(fs.readFileSync(path.join(OUT, 'seed.json'), 'utf8'));
const STATE_FILE = path.join(OUT, 'state.json');
const state = fs.existsSync(STATE_FILE) ? JSON.parse(fs.readFileSync(STATE_FILE, 'utf8')) : {};
const save = () => fs.writeFileSync(STATE_FILE, JSON.stringify(state, null, 2));
const uuidFor = (name) => { const h = crypto.createHash('sha1').update(S.ns + ':' + name).digest('hex'); return `${h.slice(0, 8)}-${h.slice(8, 12)}-5${h.slice(13, 16)}-${((parseInt(h[16], 16) & 3) | 8).toString(16)}${h.slice(17, 20)}-${h.slice(20, 32)}`; };

(async () => {
  const b = await chromium.connectOverCDP('http://127.0.0.1:' + (process.env.PP_CDP_PORT || '9334'));
  const page = b.contexts().flatMap((c) => c.pages()).find((p) => p.url().startsWith(ORIGIN));
  if (!page) throw new Error('no ProcurePilot tab');
  const token = () => `(localStorage.getItem('pp.access_token') ?? JSON.parse(localStorage.getItem('pp.session') || '{}').access_token)`;
  const call = (method, p, body, key) => page.evaluate(async ([m, url, bd, k, tk]) => {
    const h = { Authorization: 'Bearer ' + eval(tk), 'Content-Type': 'application/json' };
    if (k) h['Idempotency-Key'] = k;
    const r = await fetch(url, { method: m, headers: h, body: bd ? JSON.stringify(bd) : undefined });
    const t = await r.text(); let j; try { j = JSON.parse(t); } catch { j = t; }
    return { status: r.status, body: j };
  }, [method, BASE + p, body, key ? uuidFor(key) : null, token()]);
  const ok = (r, what) => { if (r.status >= 300) throw new Error(`${what}: ${r.status} ${JSON.stringify(r.body).slice(0, 400)}`); return r.body; };

  const me = ok(await call('GET', '/me'), 'me');
  if (me.tenant.name !== S.tenant || me.tenant.currency !== S.currency) throw new Error(`wrong workspace: ${me.tenant.name} ${me.tenant.currency}`);
  console.log('workspace', me.tenant.name, me.tenant.currency, me.tenant.tax_model, me.role);

  if (PHASE === 'setup') {
    const ids = state.ids = { branch: {}, cc: {}, supplier: {}, product: {} };
    for (const x of S.branches) ids.branch[x.key] = ok(await call('POST', '/organisation/branches', { name: x.name, address: x.address, region: x.region }, `branch-${x.key}`), x.name).id;
    for (const x of S.costCentres) ids.cc[x.key] = ok(await call('POST', '/organisation/cost-centres', { name: x.name, code: x.code, branch_id: ids.branch[x.branch], budget_owner_membership_id: me.membership_id }, `cc-${x.key}`), x.name).id;
    for (const x of S.costCentres) for (const start of S.budgetPeriods) ok(await call('POST', '/organisation/budgets', { amount: x.budget, currency: S.currency, period: 'monthly', period_start: start, scope: 'cost_centre', cost_centre_id: ids.cc[x.key] }, `budget-${x.key}-${start}`), `budget ${x.name} ${start}`);
    console.log('branches', S.branches.length, 'cost centres', S.costCentres.length, 'budgets', S.costCentres.length * S.budgetPeriods.length);
    for (const x of S.suppliers) ids.supplier[x.key] = ok(await call('POST', '/suppliers', { name: x.name, payment_terms: x.payment_terms, lead_time_days: x.lead_time_days, contact_email: x.contact_email, preferred_locale: 'en' }, `supplier-${x.key}`), x.name).id;
    console.log('suppliers', S.suppliers.length); save();
    const queue = [...S.products]; let n = 0;
    await Promise.all(Array.from({ length: 6 }, async () => {
      for (let p = queue.shift(); p; p = queue.shift()) {
        ids.product[p.mpn] = ok(await call('POST', '/products', { tenant_name: p.tenant_name, brand: p.brand, base_unit: 'each', pack: { pack_count: 1, unit_size: String(p.pcs) } }, `product-${p.mpn}`), p.mpn).id;
        if (++n % 40 === 0) console.log('products', n);
      }
    }));
    console.log('products', n); save();
    const mail = await call('POST', '/tenants/email-config/enable', {});
    console.log('inbound email', mail.status, mail.body.inbound_address || mail.body.address || JSON.stringify(mail.body).slice(0, 160));
  }

  if (PHASE === 'rfqs') {
    const ids = state.ids; state.rfq = state.rfq || {};
    for (const [key, r] of Object.entries(S.rfqs)) {
      const lines = r.lines.map(([mpn, q]) => ({ workspace_product_id: ids.product[mpn], quantity: String(q) }));
      const created = ok(await call('POST', '/rfq', { lines, recipient_supplier_ids: r.recipients.map((k) => ids.supplier[k]), needed_by_date: r.needed_by, tenant_terms: r.terms }, `rfq-${key}`), 'create ' + key);
      const id = created.rfq.id; state.rfq[key] = id; save();
      const sent = await call('POST', `/rfq/${id}/send`, {}, `rfq-send-${key}`);
      console.log(key, created.rfq.reference || id, 'recipients', created.recipients.length, 'rejected', created.rejected_recipients.length, 'send', sent.status, sent.status < 300 ? '' : JSON.stringify(sent.body).slice(0, 200));
    }
  }

  if (PHASE === 'quotes') {
    state.quote = state.quote || {};
    for (const q of S.quotes) {
      const qk = `${q.rfq}-${q.supplier}`;
      if (state.quote[qk]?.job) { console.log(qk, 'already uploaded', state.quote[qk].id); continue; }
      const bytes = Buffer.from(q.b64, 'base64');
      const hash = crypto.createHash('sha256').update(bytes).digest('hex');
      const pre = ok(await call('POST', '/documents/presign', { filename: q.file, mime_type: 'application/pdf', size_bytes: bytes.length, content_hash: hash }, `presign-${qk}`), 'presign ' + qk);
      const put = await page.evaluate(async ([url, b64, tk]) => {
        const bin = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
        const r = await fetch(url, { method: 'PUT', headers: { Authorization: 'Bearer ' + eval(tk), 'Content-Type': 'application/pdf' }, body: new Blob([bin], { type: 'application/pdf' }) });
        return { status: r.status, body: (await r.text()).slice(0, 300) };
      }, [pre.upload_url, q.b64, token()]);
      if (put.status >= 300 && !/already exists|Duplicate/i.test(put.body)) throw new Error(`upload ${qk}: ${put.status} ${put.body}`);
      const quote = ok(await call('POST', '/quotations', { document_id: pre.document_id, supplier_id: state.ids.supplier[q.supplier] }, `quotation-${qk}`), 'quotation ' + qk);
      ok(await call('PUT', `/quotations/${quote.id}/rfq-link`, { rfq_id: state.rfq[q.rfq] }, `link-${qk}`), 'link ' + qk);
      const job = ok(await call('POST', `/quotations/${quote.id}/extract`, {}, `extract-${qk}`), 'extract ' + qk);
      state.quote[qk] = { id: quote.id, job: job.id }; save();
      console.log(qk, q.number, 'quotation', quote.id, 'job', job.id);
    }
  }

  if (PHASE === 'status') {
    for (const [qk, v] of Object.entries(state.quote || {})) {
      const job = (await call('GET', `/jobs/${v.job}`)).body; const qd = (await call('GET', `/quotations/${v.id}`)).body;
      console.log(qk, 'job', job.status, 'quote', qd.status ?? qd.quotation?.status, 'lines', (qd.lines || qd.quotation?.lines || []).length, job.error ? JSON.stringify(job.error).slice(0, 200) : '');
    }
  }
  process.exit(0);
})().catch((e) => { console.error('FAIL', e.message); process.exit(1); });
