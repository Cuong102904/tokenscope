// Headless Chrome CDP verification for the tokenscope dashboard.
// Checks all tabs across desktop (1280x900) and phone (390x844) in light & dark themes.
// Usage: node scripts/harness/verify_ui.mjs <base_url> <cdp_port>

const [baseUrl, cdpPort] = process.argv.slice(2);
if (!baseUrl || !cdpPort) {
  console.error('Usage: node scripts/harness/verify_ui.mjs <base_url> <cdp_port>');
  process.exit(2);
}

const sleep = ms => new Promise(r => setTimeout(r, ms));

const tabRes = await fetch(`http://127.0.0.1:${cdpPort}/json/new?about:blank`, { method: 'PUT' });
if (!tabRes.ok) {
  console.error(`Failed to open CDP tab: ${tabRes.status}`);
  process.exit(1);
}
const tab = await tabRes.json();
const ws = new WebSocket(tab.webSocketDebuggerUrl);
await new Promise((resolve, reject) => {
  ws.onopen = resolve;
  ws.onerror = err => reject(new Error(`WebSocket error: ${err?.message || err}`));
});

let seq = 0;
const pending = new Map();
const pageErrors = [];
const failedApi = [];

ws.onmessage = msg => {
  const data = JSON.parse(msg.data);
  if (data.method === 'Runtime.exceptionThrown') {
    const det = data.params?.exceptionDetails;
    pageErrors.push(det?.exception?.description || det?.text || 'Runtime.exceptionThrown');
  } else if (data.method === 'Log.entryAdded') {
    const entry = data.params?.entry;
    if (entry?.level === 'error') {
      const url = entry.url || '';
      if (!url.endsWith('/favicon.ico')) {
        pageErrors.push(`Log error (${entry.source}${url ? ' ' + url : ''}): ${entry.text}`);
      }
    }
  } else if (data.method === 'Network.responseReceived') {
    const resp = data.params?.response;
    if (resp && resp.url.startsWith(baseUrl + '/api/') && resp.status >= 400) {
      failedApi.push(`${resp.status} ${resp.url}`);
    }
  }
  if (pending.has(data.id)) {
    const { resolve, reject } = pending.get(data.id);
    pending.delete(data.id);
    if (data.error) reject(new Error(`${data.error.message}`));
    else resolve(data.result);
  }
};

const send = (method, params = {}) =>
  new Promise((resolve, reject) => {
    const id = ++seq;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });

const ev = async expression => {
  const res = await send('Runtime.evaluate', {
    expression,
    awaitPromise: true,
    returnByValue: true,
  });
  if (res?.exceptionDetails) {
    throw new Error(res.exceptionDetails.exception?.description || 'evaluate exception');
  }
  return res?.result?.value;
};

async function waitForStatus(tabName, timeoutMs = 10000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const ready = await ev(`(() => {
      const pane = document.querySelector('[data-pane="${tabName}"]');
      const status = document.getElementById('status')?.textContent || '';
      return Boolean(pane && !pane.hidden && status.includes('Updated at '));
    })()`);
    if (ready) return;
    await sleep(150);
  }
  throw new Error(`Timed out waiting for #${tabName} and #status "Updated at "`);
}

const VIEWPORTS = [
  { name: 'desktop', width: 1280, height: 900, mobile: false },
  { name: 'phone', width: 390, height: 844, mobile: true },
];
const THEMES = ['light', 'dark'];
const TABS = ['overview', 'limits', 'cost', 'sessions', 'skills', 'active'];

const failures = [];
let checks = 0;

try {
  await send('Page.enable');
  await send('Runtime.enable');
  await send('Log.enable');
  await send('Network.enable');

  for (const vp of VIEWPORTS) {
    await send('Emulation.setDeviceMetricsOverride', {
      width: vp.width,
      height: vp.height,
      deviceScaleFactor: 1,
      mobile: vp.mobile,
    });

    for (const theme of THEMES) {
      await send('Emulation.setEmulatedMedia', {
        features: [{ name: 'prefers-color-scheme', value: theme }],
      });

      for (const tabName of TABS) {
        checks += 1;
        const url = `${baseUrl}/?days=30#${tabName}`;
        await ev(`(() => { const s = document.getElementById('status'); if (s) s.textContent = ''; })()`);
        await send('Page.navigate', { url });
        await waitForStatus(tabName, 10000);
        // Allow charts/tables a brief settle tick after status update
        await sleep(150);

        const diag = await ev(`(() => {
          const doc = document.documentElement;
          const pane = document.querySelector('[data-pane="${tabName}"]');
          const visible = pane && !pane.hidden;
          const overflow = doc.scrollWidth > window.innerWidth + 1;
          return {
            visible,
            scrollWidth: doc.scrollWidth,
            innerWidth: window.innerWidth,
            overflow,
            ovKpis: document.querySelectorAll('#ovKpis .kpi').length,
            ovLimitsLen: (document.getElementById('ovLimits')?.innerHTML || '').trim().length,
            limGroups: document.querySelectorAll('#limCards .lim-group').length,
            costKpis: document.querySelectorAll('#costKpis .kpi').length,
            modelRows: document.querySelectorAll('#tModels tr').length,
            sessRows: document.querySelectorAll('#tSess tbody tr').length,
            sourceRows: document.querySelectorAll('#tSources tr').length,
          };
        })()`);

        if (!diag?.visible) {
          failures.push(`${vp.name}/${theme}#${tabName}: pane not visible`);
        }
        if (diag?.overflow) {
          failures.push(
            `${vp.name}/${theme}#${tabName}: horizontal overflow scrollWidth=${diag.scrollWidth} > innerWidth=${diag.innerWidth}`,
          );
        }
        if (tabName === 'overview' && (diag.ovKpis === 0 || diag.ovLimitsLen === 0)) {
          failures.push(`${vp.name}/${theme}#overview: missing KPIs or limits`);
        }
        if (tabName === 'limits' && diag.limGroups === 0) {
          failures.push(`${vp.name}/${theme}#limits: missing limit groups`);
        }
        if (tabName === 'cost' && (diag.costKpis === 0 || diag.modelRows <= 1)) {
          failures.push(`${vp.name}/${theme}#cost: missing cost KPIs or model rows`);
        }
        if (tabName === 'sessions' && diag.sessRows === 0) {
          failures.push(`${vp.name}/${theme}#sessions: missing session rows`);
        }
        if (tabName === 'active' && diag.sourceRows <= 1) {
          failures.push(`${vp.name}/${theme}#active: missing source rows`);
        }
      }
    }
  }
} finally {
  await fetch(`http://127.0.0.1:${cdpPort}/json/close/${tab.id}`).catch(() => {});
  ws.close();
}

if (pageErrors.length) {
  failures.push(`Page/console errors: ${pageErrors.join(' | ')}`);
}
if (failedApi.length) {
  failures.push(`Failed API responses: ${failedApi.join(' | ')}`);
}

if (failures.length) {
  console.error(`verify_ui: FAILED (${failures.length} issues across ${checks} views):`);
  for (const f of failures) console.error(`  - ${f}`);
  process.exit(1);
}

console.log(`verify_ui: ok (${checks} viewport/theme/tab views verified, 0 errors, 0 overflow)`);
