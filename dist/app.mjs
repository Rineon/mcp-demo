const $ = (selector, root = document) => root.querySelector(selector);
const escape = (value) => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const integer = value => Number.isFinite(value) ? new Intl.NumberFormat('en-CA').format(value) : 'Unknown';
const currency = value => Number.isFinite(value) ? `${integer(value)} C` : 'Not fully priced';
const stable = value => JSON.stringify(canonical(value));
function canonical(value) {
  if (Array.isArray(value)) return value.map(canonical);
  if (value && typeof value === 'object') return Object.fromEntries(Object.keys(value).sort().map(key => [key, canonical(value[key])]));
  return value;
}
const state = {fixtures: null, mode: 'browser', busy: false, tab: 'operations', last: null};
const allowedTools = new Set(['get_operations_health', 'get_collector_statistics', 'plan_demo_upgrade']);
const budgetOptions = {value:[150000,190000,250000], overflow:[2500000,3100000,3600000]};

function announce(message) { $('#status-live').textContent = message; }
function setBusy(busy) {
  state.busy = busy;
  document.querySelectorAll('form button, form select, form input, #reset-demo, #ops-invalid').forEach(el => { el.disabled = busy; });
  $('#ops-results').setAttribute('aria-busy', String(busy));
  $('#fusion-results').setAttribute('aria-busy', String(busy));
  if (!busy) $('#ops-period').disabled = $('#ops-question').value === 'health';
}
function modeCopy() {
  $('#runtime-mode').textContent = state.mode === 'local' ? 'Live local MCP' : 'Browser walkthrough';
  $('#runtime-note').textContent = state.mode === 'local'
    ? 'Real MCP over stdio, with synthetic data and the local Python planning core. Explanations use templates; no model API is called.'
    : 'Synthetic data and precomputed Python results. Tool transport is simulated in this browser; explanations use templates. No live model or production connection.';
}
function renderControls() {
  $('#ops-controls').innerHTML = `
    <form id="ops-form" class="control-stack">
      <div class="field"><label for="ops-question">What would you like to understand?</label>
        <select id="ops-question"><option value="monthly">Summarize a month of collection activity</option><option value="health">Check service health and data freshness</option></select></div>
      <div class="field"><label for="ops-period">UTC reporting month</label><select id="ops-period"><option value="2026-10">October 2026</option><option value="2026-09">September 2026</option></select></div>
      <p class="preset-note">A bounded query against a synthetic dataset. Service health is a point-in-time snapshot, separate from monthly activity.</p>
      <button class="primary-button" type="submit">Run read-only workflow <span aria-hidden="true">↗</span></button>
      <button class="secondary-button" type="button" id="ops-invalid">Try a blocked action</button>
      <p class="hint">The sandbox has no shell, SQL, service controls, or production credentials.</p>
    </form>`;
  $('#fusion-controls').innerHTML = `
    <form id="fusion-form" class="control-stack">
      <div class="field"><label for="fusion-case">Planning example</label><select id="fusion-case"><option value="value">Compare complete upgrade costs</option><option value="overflow">Inspect Core use and overflow</option></select></div>
      <p id="fusion-case-note" class="preset-note"></p>
      <div class="field"><label for="fusion-budget">Maximum incremental cash</label><select id="fusion-budget"></select></div>
      <label class="checkbox-field"><input id="fusion-owned" type="checkbox"><span>I already own the strong donor</span></label>
      <p class="hint">Owned equipment and material inventory reduce new cash spending. Their replacement value is not included.</p>
      <button class="primary-button" type="submit">Calculate and explain <span aria-hidden="true">↗</span></button>
      <p class="hint">Persistent world only. Every donor and price here is a demo input, not a current auction offer.</p>
    </form>`;
  updateFusionCase();
  $('#ops-question').addEventListener('change', () => { $('#ops-period').disabled = $('#ops-question').value === 'health'; });
  $('#fusion-case').addEventListener('change', updateFusionCase);
  $('#ops-form').addEventListener('submit', runOperations);
  $('#fusion-form').addEventListener('submit', runFusion);
  $('#ops-invalid').addEventListener('click', showBlockedAction);
}
function updateFusionCase() {
  const demoCase = $('#fusion-case').value;
  $('#fusion-budget').innerHTML = budgetOptions[demoCase].map((amount,index) => `<option value="${amount}"${index === 1 ? ' selected' : ''}>${currency(amount)}</option>`).join('');
  $('#fusion-owned').checked = false;
  $('#fusion-case-note').textContent = demoCase === 'value'
    ? 'A 100,000 C donor competes with two 20,000 C donors. The simplified template uses two attributes, assumed material prices and a zero fee; it is not a real game recipe.'
    : 'A complete Power Armor example uses verified attribute mechanics. Prices, inventory and equipment IDs are illustrative; the local core determines gains, fees, Core use and overflow.';
}
function emptyResult(kind) {
  const container = kind === 'operations' ? $('#ops-results') : $('#fusion-results');
  container.innerHTML = `<div class="workspace-empty"><span class="eyebrow">READY WHEN YOU ARE</span><h3>${kind === 'operations' ? 'A question, a bounded query, an inspectable answer.' : 'The price of a donor is only part of the cost.'}</h3><p>${kind === 'operations' ? 'Choose a monthly summary or a service-health check. Inspect the tool inputs and structured results after running the workflow.' : 'Change the budget or existing ownership, then compare the complete routes. The planner calculates the numbers; the explanation describes them.'}</p><div class="empty-flow"><span>01 Validate</span><span>02 Read / calculate</span><span>03 Explain</span></div></div>`;
}
async function callTools(calls) {
  if (!calls.length || calls.length > 3 || calls.some(call => !allowedTools.has(call.name))) throw new Error('Blocked before MCP: this sandbox exposes only three read-only demo tools.');
  if (state.mode === 'local') {
    const response = await fetch('/api/tools/call', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({calls}), signal:AbortSignal.timeout(30000)});
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || 'The local MCP request did not complete.');
    if (!Array.isArray(payload.results)) throw new Error('The local server returned an invalid result.');
    return payload.results;
  }
  return calls.map(call => {
    const found = state.fixtures.calls.find(item => item.name === call.name && stable(item.arguments) === stable(call.arguments));
    if (!found) throw new Error('This query is outside the published fixture set. Run the local MCP version for supported live tool calls.');
    return structuredClone(found);
  });
}
function resultHeader(title, status, tone='good') {
  return `<div class="result-heading"><div><span class="eyebrow">TOOL-GROUNDED RESULT</span><h3>${escape(title)}</h3></div><span class="result-status state-${tone}">${escape(status)}</span></div>`;
}
function explanation(text, source) {
  return `<div class="explanation-box"><div class="explanation-label"><span class="explanation-icon" aria-hidden="true">✦</span><span>Illustrative explanation</span><span class="explanation-type">Template, not a live LLM</span></div><p>${escape(text)}</p><span class="source-tag">Source: ${escape(source)}</span></div>`;
}
function trace(records) {
  const mode = state.mode === 'local' ? 'Real MCP stdio call' : 'Simulated transport · computed fixture';
  return `<details class="tool-trace"><summary>Inspect ${records.length === 1 ? 'the tool call' : 'tool calls'} <span>${escape(mode)}</span></summary>${records.map(record => `<div class="tool-record"><h4>${escape(record.name)}</h4><span class="code-label">ARGUMENTS</span><pre class="trace-code">${escape(JSON.stringify(record.arguments,null,2))}</pre><span class="code-label">STRUCTURED RESPONSE</span><pre class="trace-code">${escape(JSON.stringify(record.data,null,2))}</pre></div>`).join('')}</details>`;
}
function metrics(items) {
  return `<div class="metric-strip">${items.map(([value,label]) => `<div class="metric"><span class="metric-value">${escape(value)}</span><span class="metric-label">${escape(label)}</span></div>`).join('')}</div>`;
}
function actions() { return `<div class="result-actions"><button class="text-button" type="button" data-action="copy-json">Copy evidence JSON</button><button class="text-button" type="button" data-action="download-json">Download snapshot <span aria-hidden="true">↓</span></button></div>`; }
function bindActions(container, records) {
  const content = JSON.stringify({data_classification:'synthetic_demo',transport:state.mode === 'local' ? 'MCP stdio' : 'browser_simulation',explanation:'template',results:records},null,2);
  $('[data-action="copy-json"]',container)?.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(content); announce('Evidence JSON copied.'); }
    catch { announce('Clipboard unavailable. Use Download snapshot instead.'); }
  });
  $('[data-action="download-json"]',container)?.addEventListener('click', () => {
    const url = URL.createObjectURL(new Blob([content],{type:'application/json'}));
    const link = document.createElement('a'); link.href=url; link.download='mcp-demo-snapshot.json'; link.click();
    setTimeout(() => URL.revokeObjectURL(url),5000); announce('Synthetic evidence snapshot downloaded.');
  });
}
function dataNumber(object, paths) {
  for (const path of paths) { let value=object; for (const key of path.split('.')) value=value?.[key]; if (Number.isFinite(value)) return value; }
  return null;
}
async function runOperations(event) {
  event?.preventDefault(); if(state.busy) return;
  const kind = $('#ops-question').value;
  const period = $('#ops-period').value;
  const calls = kind === 'health'
    ? [{name:'get_operations_health',arguments:{service_ids:['collector','market-export']}}]
    : [{name:'get_collector_statistics',arguments:{period,world:'all',sections:['runs','attempts']}}];
  setBusy(true); announce('Reading bounded demo evidence.');
  try {
    const records = await callTools(calls);
    const data = records[0].data;
    if (kind === 'monthly') renderMonthly(data,period,records);
    else renderHealth(data,records);
    state.last=records; announce('Read-only workflow complete. The explanation is a labeled template.');
  } catch(error) { renderError($('#ops-results'),error); }
  finally {setBusy(false);}
}
function renderMonthly(data,period,records) {
  const cycles=dataNumber(data,['totals.attempts.known_cycles','totals.known_cycles']);
  const attempts=dataNumber(data,['totals.attempts.attempt_count','totals.attempt_count']);
  const recovered=dataNumber(data,['totals.attempts.recovered_after_retry','totals.recovered_after_retry']);
  const text=`The synthetic ${period} dataset records ${integer(cycles)} logical collection cycles across ${integer(attempts)} attempts. ${integer(recovered)} cycle${recovered === 1 ? '' : 's'} recovered after a retry. Attempts and cycles are different measures. These counts describe the supplied records, not complete market coverage.`;
  $('#ops-results').innerHTML = resultHeader(`${period} collection activity`,'Read only')
    + metrics([[integer(cycles),'logical cycles'],[integer(attempts),'recorded attempts'],[integer(recovered),'recovered after retry']])
    + `<p class="scope-note">Scope: UTC calendar month, start inclusive / end exclusive. Attempt counts span shared collection cycles across both markets.</p>`
    + explanation(text,'get_collector_statistics')
    + `<p class="disclosure">Synthetic operational records. The query does not infer business completion from process exit status or subtract unlike counters.</p>`
    + trace(records)+actions();
  bindActions($('#ops-results'),records);
}
function renderHealth(data,records) {
  const services = Array.isArray(data.services) ? data.services : [];
  const rows=services.map(service => {
    const cache=service.caches?.[0];
    const freshness=cache ? `${cache.freshness || 'unknown'} export / ${cache.scopes?.[0]?.source_freshness || cache.source_freshness || 'unknown'} source` : 'Not reported';
    const process=service.states?.[0]?.interpretation === 'oneshot_idle_can_be_normal' ? 'Completed oneshot; idle can be normal' : service.states?.[0]?.interpretation || 'Inspect structured response';
    return `<tr><th scope="row">${escape(service.service_id)}</th><td>${escape(process)}</td><td>${escape(freshness)}</td></tr>`;
  }).join('');
  $('#ops-results').innerHTML = resultHeader('A process can be healthy while its data is old','Separate signals','warning')
    + `<div class="table-scroll"><table class="cost-table"><caption>Illustrative service snapshot · ${escape(data.as_of || 'fixed demo time')}</caption><thead><tr><th>Service</th><th>Process interpretation</th><th>Source / cache freshness</th></tr></thead><tbody>${rows}</tbody></table></div>`
    + explanation('A completed oneshot may normally be inactive. A fresh export can still contain stale source observations. Check process state, export time and source age separately; a successful exit does not prove that all business stages completed.','get_operations_health')
    + `<p class="disclosure">This tool only reads a synthetic snapshot. It cannot start, restart or retry a service.</p>`+trace(records)+actions();
  bindActions($('#ops-results'),records);
}
async function showBlockedAction() {
  if(state.busy) return;
  setBusy(true);
  try {
    let gatewayStatus=null;
    if(state.mode === 'local') {
      const response=await fetch('/api/tools/call',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:'restart_service',arguments:{service_id:'collector'}}),signal:AbortSignal.timeout(5000)});
      if(response.status !== 400) throw new Error('The allowlist test returned an unexpected status.');
      gatewayStatus=response.status;
    } else {
      try { await callTools([{name:'restart_service',arguments:{service_id:'collector'}}]); throw new Error('The allowlist did not reject the request.'); }
      catch(error) {if(!error.message.startsWith('Blocked before MCP:'))throw error;}
    }
    $('#ops-results').innerHTML = resultHeader('Service restart blocked','No tool executed','warning')
      + `<div class="explanation-box"><h4>A read-only boundary, enforced before execution.</h4><p><code>restart_service</code> is not in the sandbox tool allowlist. ${state.mode === 'local' ? 'The local gateway returned HTTP 400 before opening an MCP session.' : 'The browser allowlist rejected the request before any tool or network call.'}</p></div>`
      + `<pre class="trace-code">${escape(JSON.stringify({requested_tool:'restart_service',decision:'rejected_before_mcp',enforced_by:state.mode === 'local'?'local_gateway':'browser_allowlist',http_status:gatewayStatus,model_called:false,production_access:false},null,2))}</pre>`
      + `<p class="disclosure">This is an allowlist demonstration. No production service is contacted.</p>`;
    announce('Blocked action demonstrated. No MCP tool or model was called.');
  } catch(error) {renderError($('#ops-results'),error);}
  finally {setBusy(false);}
}
async function runFusion(event) {
  event?.preventDefault(); if(state.busy) return;
  const call={name:'plan_demo_upgrade',arguments:{demo_case:$('#fusion-case').value,budget_C:Number($('#fusion-budget').value),owns_donor:$('#fusion-owned').checked}};
  setBusy(true); announce('Validating the fixed equipment scenario and calculating the route.');
  try {
    const records=await callTools([call]); renderFusion(records[0].data,records); state.last=records;
    announce('Plan calculated from supplied demo candidates and prices. No purchase or game action was performed.');
  } catch(error) { renderError($('#fusion-results'),error); }
  finally {setBusy(false);}
}
function renderFusion(data,records) {
  const outer=data.plan || {};
  const plan=outer.plan;
  const feasible=outer.status === 'feasible_under_inputs' && plan && Number.isFinite(plan.cash_cost_C) && plan.cash_cost_C <= data.budget_C;
  const comparisons=Array.isArray(data.comparison_routes) ? data.comparison_routes : [];
  const fullyPriced=comparisons.filter(row => Number.isFinite(row.plan?.plan?.cash_cost_C));
  const bestReference=fullyPriced.reduce((best,row) => !best || row.plan.plan.cash_cost_C < best.plan.plan.cash_cost_C ? row : best,null);
  const chosen=feasible ? plan : null;
  let text;
  if(feasible) text=`The lowest-cash route found in this supplied candidate set costs ${currency(chosen.cash_cost_C)}, leaving ${currency(data.budget_C-chosen.cash_cost_C)} of the selected budget. It uses ${chosen.steps.length} fusion step${chosen.steps.length === 1 ? '' : 's'}. Compare the complete route cost, including materials and fees, rather than donor price alone.`;
  else text=`No fully priced route meeting the target was found within ${currency(data.budget_C)} in the supplied candidate set.${bestReference ? ` The lowest comparison route shown costs ${currency(bestReference.plan.plan.cash_cost_C)} without applying this budget.` : ''} This conclusion is limited to these demo candidates, prices and search limits.`;
  const rows=comparisons.map(row => {const route=row.plan?.plan; return `<tr><th scope="row">${escape(row.label)}</th><td>${route ? currency(route.donor_cost_C) : '—'}</td><td>${route ? currency((route.materials?.cost_C ?? 0)+(route.fixed_fees_C ?? 0)) : '—'}</td><td><strong>${route ? currency(route.cash_cost_C) : 'No full route'}</strong></td></tr>`;}).join('');
  const targetStats=data.target?.stats || {};
  const stats=chosen?.final_stats || bestReference?.plan?.plan?.final_stats || {};
  const statRows=Object.keys(targetStats).map(name=>`<tr><th scope="row">${escape(name)}</th><td>${integer(targetStats[name])}</td><td>${Number.isFinite(stats[name]) ? integer(stats[name]) : '—'}</td></tr>`).join('');
  const overflow=chosen?.steps?.flatMap(step=>step.overflow || []) || [];
  const coreUsed=chosen?.materials?.inventory_used?.['60422'];
  $('#fusion-results').innerHTML = resultHeader(data.demo_case === 'value' ? 'Compare complete upgrade costs' : 'Follow every Core and overflow point',feasible ? 'Within budget' : 'Budget too low',feasible ? 'good' : 'warning')
    + metrics([[chosen ? currency(chosen.cash_cost_C) : 'No route','incremental cash'],[chosen ? String(chosen.steps.length) : '—',chosen?.steps.length === 1 ? 'fusion step' : 'fusion steps'],[currency(data.budget_C),'selected budget']])
    + explanation(text,'plan_demo_upgrade → local deterministic core')
    + `<div class="table-scroll"><table class="cost-table"><caption>Uncapped-budget comparisons · identical target and inventory</caption><thead><tr><th>Route</th><th>Donors</th><th>Materials + fees</th><th>Total</th></tr></thead><tbody>${rows}</tbody></table></div>`
    + (data.demo_case === 'overflow' ? `<p class="scope-note">${Number.isFinite(coreUsed) ? `${integer(coreUsed)} Armor Cores used from demo inventory. ` : ''}${overflow.length ? `Overflow recipients in order: ${escape(overflow.join(' → '))}.` : 'Inspect the unconstrained comparison for the full overflow route.'}</p>` : `<p class="scope-note">The simplified recipe assumes a zero fusion fee and 4,000 C per Binding. It illustrates cost trade-offs, not the fee schedule of a real template.</p>`)
    + `<details class="tool-trace"><summary>Inspect attribute changes <span>${chosen ? 'Selected route' : 'Lowest comparison route · outside budget'}</span></summary><div class="table-scroll"><table class="stat-table"><thead><tr><th>Attribute</th><th>Before</th><th>After</th></tr></thead><tbody>${statRows}</tbody></table></div></details>`
    + `<p class="disclosure">${escape(data.disclosure || 'Synthetic equipment IDs, inventory and prices. Not a live auction quote.')} Search claims apply only to supplied inputs. This demo cannot bid, buy, fuse or modify inventory.</p>`
    + trace(records)+actions();
  bindActions($('#fusion-results'),records);
}
function renderError(container,error) {container.innerHTML=resultHeader('The request could not be completed','No advice returned','warning')+`<p class="error-message">${escape(error.message || 'Unexpected error')}</p><p class="disclosure">No price or recommendation is invented when a tool fails.</p>`;announce('The request failed. No advice was invented.');}
function switchTab(tab, updateHash=true) {
  state.tab=tab;
  document.querySelectorAll('[data-tab]').forEach(button=>{const selected=button.dataset.tab === tab;button.setAttribute('aria-selected',String(selected));button.tabIndex=selected ? 0 : -1;});
  $('#panel-operations').hidden=tab !== 'operations'; $('#panel-fusion').hidden=tab !== 'fusion';
  if(updateHash) history.replaceState(null,'',`#${tab === 'operations' ? 'operations' : 'fusion'}`);
}
function followProjectHash() {
  if(!['#operations','#fusion'].includes(location.hash)) return;
  switchTab(location.hash === '#fusion' ? 'fusion' : 'operations',false);
  $('#demo').scrollIntoView({block:'start',behavior:'instant'});
}
function reset() {if(state.busy)return; renderControls();emptyResult('operations');emptyResult('fusion');state.last=null;announce('Demo reset. Synthetic data and read-only boundaries are unchanged.');}
async function init() {
  renderControls();emptyResult('operations');emptyResult('fusion');modeCopy();
  document.querySelectorAll('[data-tab]').forEach(button=>{
    button.addEventListener('click',()=>switchTab(button.dataset.tab));
    button.addEventListener('keydown',event=>{if(['ArrowLeft','ArrowRight','Home','End'].includes(event.key)){event.preventDefault();const next=event.key==='Home'?'operations':event.key==='End'?'fusion':state.tab === 'operations'?'fusion':'operations';switchTab(next);$(`[data-tab="${next}"]`).focus();}});
  });
  $('#reset-demo').addEventListener('click',reset);
  document.querySelectorAll('a[href="#operations"],a[href="#fusion"]').forEach(link=>link.addEventListener('click',()=>switchTab(link.hash === '#fusion'?'fusion':'operations',false)));
  switchTab(location.hash === '#fusion' ? 'fusion' : 'operations',false);
  window.addEventListener('hashchange',followProjectHash);
  requestAnimationFrame(followProjectHash);
  try {
    const response=await fetch('./demo-fixtures.json'); if(!response.ok)throw new Error('Missing demo fixtures.');state.fixtures=await response.json();
    if(!Array.isArray(state.fixtures.calls))throw new Error('Invalid demo fixtures.');
  } catch(error) {renderError($('#ops-results'),error);renderError($('#fusion-results'),error);document.querySelectorAll('form button').forEach(button=>button.disabled=true);return;}
  if(['127.0.0.1','localhost','[::1]'].includes(location.hostname)) {
    try {const response=await fetch('/api/demo-info',{signal:AbortSignal.timeout(1200)});if(response.ok){const info=await response.json();if(info.mode === 'local_mcp')state.mode='local';}} catch {}
  }
  modeCopy();announce('Demo ready. Choose a question and run the read-only workflow.');
}
init();
