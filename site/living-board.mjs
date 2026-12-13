// Conceptual visualization only; no runtime telemetry or external calls.
const body = document.body;
const theme = document.querySelector('#lb-theme');
const pause = document.querySelector('#lb-pause');
const network = document.querySelector('.lb-network');
const panel = document.querySelector('#lb-inspection');
const close = document.querySelector('#lb-close');
let trigger = null;
let paused = false;
let selected = null;
const reduce = matchMedia('(prefers-reduced-motion: reduce)');
function read(key) { try { return localStorage.getItem(key); } catch { return null; } }
function save(key, value) { try { localStorage.setItem(key, value); } catch {} }
function setTheme(night) {
  body.dataset.theme = night ? 'night' : 'day';
  theme.setAttribute('aria-pressed', String(night));
  theme.textContent = night ? 'Day mode' : 'Night mode';
}
function setPause(value) {
  paused = value;
  body.dataset.paused = String(paused || reduce.matches);
  pause.setAttribute('aria-pressed', String(paused || reduce.matches));
  pause.textContent = reduce.matches ? 'Motion reduced' : paused ? 'Resume motion' : 'Pause motion';
  pause.disabled = reduce.matches;
}
setTheme(read('lb-theme') === 'night');
setPause(read('lb-paused') === 'true');
theme.hidden = pause.hidden = false;
theme.addEventListener('click', () => {
  const night = body.dataset.theme !== 'night';
  setTheme(night);
  save('lb-theme', night ? 'night' : 'day');
});
pause.addEventListener('click', () => { setPause(!paused); save('lb-paused', String(paused)); });
reduce.addEventListener('change', () => setPause(paused));
function visibility() { body.dataset.pageHidden = String(document.hidden); }
document.addEventListener('visibilitychange', visibility);
visibility();
if ('IntersectionObserver' in window) {
  new IntersectionObserver(([entry]) => {
    body.dataset.offscreen = String(!entry.isIntersecting);
  }).observe(network);
}
function traces() {
  const svg = network.querySelector('svg');
  const box = network.getBoundingClientRect();
  if (!box.width || !box.height) return;
  svg.setAttribute('viewBox', '0 0 ' + box.width + ' ' + box.height);
  const core = network.querySelector('[data-node="core"]').getBoundingClientRect();
  const cx = core.left + core.width / 2 - box.left;
  const cy = core.top + core.height / 2 - box.top;
  for (const node of network.querySelectorAll('[data-node]:not([data-node="core"])')) {
    const r = node.getBoundingClientRect();
    const x = r.left + r.width / 2 - box.left;
    const y = r.top + r.height / 2 - box.top;
    const middle = (x + cx) / 2;
    const d = 'M ' + cx + ' ' + cy + ' H ' + middle + ' V ' + y + ' H ' + x;
    for (const path of svg.querySelectorAll('[data-route="' + node.dataset.node + '"]')) path.setAttribute('d', d);
  }
}
if ('ResizeObserver' in window) new ResizeObserver(traces).observe(network);
else window.addEventListener('resize', traces);
traces();
function active(id) {
  network.querySelectorAll('.lb-wire').forEach(path => path.classList.toggle('is-active', id === 'core' || path.dataset.route === id));
}
for (const node of network.querySelectorAll('[data-node]')) {
  node.addEventListener('pointerenter', () => active(node.dataset.node));
  node.addEventListener('pointerleave', () => active(selected));
  node.addEventListener('focusin', () => active(node.dataset.node));
  node.addEventListener('focusout', event => { if (!node.contains(event.relatedTarget)) active(selected); });
}
function showInspection(button) {
  const item = button.closest('[data-inspect]');
  if (!item) return;
  const link = item.querySelector('h3 a');
  const title = item.querySelector('h3');
  const description = item.querySelector('p');
  const state = item.querySelector('.lb-state');
  trigger?.setAttribute('aria-expanded', 'false');
  trigger = button;
  button.setAttribute('aria-expanded', 'true');
  selected = item.dataset.node || null;
  active(selected);
  panel.querySelector('#lb-inspect-title').textContent = title.textContent;
  panel.querySelector('#lb-inspect-description').textContent = description.textContent;
  panel.querySelector('#lb-inspect-purpose').textContent = item.dataset.purpose;
  panel.querySelector('#lb-inspect-status').textContent = state.textContent;
  panel.querySelector('#lb-inspect-limits').textContent = item.dataset.limits;
  panel.querySelector('#lb-inspect-link').href = link.getAttribute('href');
  const evidence = panel.querySelector('#lb-inspect-evidence');
  evidence.href = item.dataset.evidence || '/research/';
  evidence.textContent = item.dataset.evidenceLabel || 'Related public research (not validation of this module)';
  panel.hidden = false;
  close.focus();
}
function hideInspection() {
  if (panel.hidden) return;
  panel.hidden = true;
  selected = null;
  active(null);
  trigger?.setAttribute('aria-expanded', 'false');
  trigger?.focus();
  trigger = null;
}
document.querySelectorAll('.lb-inspect').forEach(button => {
  button.hidden = false;
  button.addEventListener('click', () => showInspection(button));
});
close.addEventListener('click', hideInspection);
document.addEventListener('keydown', event => { if (event.key === 'Escape' && !panel.hidden) hideInspection(); });
const filter = document.querySelector('#lb-filter');
const count = document.querySelector('#lb-count');
const status = document.querySelector('#lb-status-filter');
function filterDirectory() {
  const query = filter.value.trim().toLowerCase();
  let visible = 0;
  for (const group of document.querySelectorAll('.lb-directory section')) {
    let groupCount = 0;
    for (const item of group.querySelectorAll('li')) {
      const matches = item.textContent.toLowerCase().includes(query) &&
        (status.value === 'all' || item.dataset.showroomState === status.value);
      item.hidden = !matches;
      if (matches) { visible++; groupCount++; }
    }
    group.hidden = groupCount === 0;
  }
  count.textContent = visible + ' of 30 entries';
}
filter.addEventListener('input', filterDirectory);
status.addEventListener('change', filterDirectory);
document.querySelector('.lb-filter').hidden = false;
