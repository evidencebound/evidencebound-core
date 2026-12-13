// Conceptual visualization only; no runtime telemetry or external calls.
const body = document.body;
const theme = document.querySelector('#lb-theme');
const pause = document.querySelector('#lb-pause');
const network = document.querySelector('.lb-network');
const board = document.querySelector('.lb-board');
const panel = document.querySelector('#lb-inspection');
const close = document.querySelector('#lb-close');
let trigger = null;
let paused = false;
let selected = null;
let selectedModule = null;
const reduce = matchMedia('(prefers-reduced-motion: reduce)');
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
setTheme(false);
setPause(false);
body.dataset.motionReady = 'true';
theme.hidden = pause.hidden = false;
theme.addEventListener('click', () => {
  const night = body.dataset.theme !== 'night';
  setTheme(night);
});
pause.addEventListener('click', () => setPause(!paused));
reduce.addEventListener('change', () => setPause(paused));
function visibility() { body.dataset.pageHidden = String(document.hidden); }
document.addEventListener('visibilitychange', visibility);
visibility();
if ('IntersectionObserver' in window) {
  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) entry.target.dataset.offscreen = String(!entry.isIntersecting);
  });
  observer.observe(network);
  observer.observe(board);
}
function coordinates(el, box) {
  const r = el.getBoundingClientRect();
  return {left:r.left-box.left, right:r.right-box.left,
          top:r.top-box.top, bottom:r.bottom-box.top,
          x:r.left+r.width/2-box.left, y:r.top+r.height/2-box.top,
          width:r.width, height:r.height};
}
function setPath(svg, selector, d) {
  for (const path of svg.querySelectorAll(selector)) path.setAttribute('d', d);
}
function traces() {
  const svg = network.querySelector('svg');
  const box = network.getBoundingClientRect();
  if (!box.width || !box.height) return;
  svg.setAttribute('viewBox', '0 0 ' + box.width + ' ' + box.height);
  const core = coordinates(network.querySelector('[data-node="core"]'), box);
  const routes = {
    discovery:[-1,.17,.22], harness:[-1,.46,.50], learning:[-1,.78,.78],
    native:[1,.17,.22], synthesis:[1,.46,.50], verification:[1,.78,.78]
  };
  for (const node of network.querySelectorAll('[data-node]:not([data-node="core"])')) {
    const r = coordinates(node, box);
    const id = node.dataset.node;
    let sx, sy, tx, ty, d;
    if (id === 'composition') {
      sx = core.x - 13; sy = core.top;
      tx = r.x + 13; ty = r.bottom;
      const channel = (sy+ty)/2;
      d = 'M '+sx+' '+sy+' V '+channel+' H '+tx+' V '+ty;
    } else {
      const [side, port, lane] = routes[id];
      sx = side < 0 ? core.left : core.right;
      sy = core.top + core.height * port;
      tx = side < 0 ? r.right : r.left;
      ty = r.y;
      const channel = sx + (tx-sx)*lane;
      d = 'M '+sx+' '+sy+' H '+channel+' V '+ty+' H '+tx;
    }
    setPath(svg, 'path[data-route="'+id+'"]', d);
    for (const terminal of svg.querySelectorAll('circle[data-route="'+id+'"]')) {
      const source = terminal.dataset.end === 'source';
      terminal.setAttribute('cx', source ? sx : tx);
      terminal.setAttribute('cy', source ? sy : ty);
    }
  }
}
function boardTraces() {
  const svg = board.querySelector('svg');
  const box = board.getBoundingClientRect();
  if (!box.width || !box.height) return;
  svg.setAttribute('viewBox', '0 0 '+box.width+' '+box.height);
  const energy = coordinates(board.querySelector('[data-module="energy"]'), box);
  const business = coordinates(board.querySelector('[data-module="business"]'), box);
  const y = (energy.bottom+business.top)/2;
  svg.querySelector('.lb-bus').setAttribute('d','M 8 '+y+' H '+(box.width-8));
  for (const item of board.querySelectorAll('[data-module]')) {
    const r = coordinates(item,box);
    const edge = r.y < y ? r.bottom : r.top;
    const x = r.x;
    const direction = r.y < y ? -1 : 1;
    const bend = y + direction * 8;
    const port = x + Math.min(24,r.width/8);
    setPath(svg,'path[data-module-route="'+item.dataset.module+'"]',
            'M '+x+' '+y+' V '+bend+' H '+port+' V '+edge);
  }
}
function updateTraces() { traces(); boardTraces(); }
if ('ResizeObserver' in window) {
  const observer = new ResizeObserver(updateTraces);
  observer.observe(network);
  observer.observe(board);
} else window.addEventListener('resize', updateTraces);
updateTraces();
function active(id) {
  network.querySelectorAll('.lb-wire').forEach(path => path.classList.toggle('is-active', id === 'core' || path.dataset.route === id));
}
for (const node of network.querySelectorAll('[data-node]')) {
  node.addEventListener('pointerenter', () => active(node.dataset.node));
  node.addEventListener('pointerleave', () => active(selected));
  node.addEventListener('focusin', () => active(node.dataset.node));
  node.addEventListener('focusout', event => { if (!node.contains(event.relatedTarget)) active(selected); });
}
function activeModule(id) {
  board.querySelectorAll('.lb-wire').forEach(path => path.classList.toggle('is-active', path.dataset.moduleRoute === id));
}
for (const node of board.querySelectorAll('[data-module]')) {
  node.addEventListener('pointerenter', () => activeModule(node.dataset.module));
  node.addEventListener('pointerleave', () => activeModule(selectedModule));
  node.addEventListener('focusin', () => activeModule(node.dataset.module));
  node.addEventListener('focusout', event => { if (!node.contains(event.relatedTarget)) activeModule(selectedModule); });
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
  selectedModule = item.dataset.module || null;
  active(selected);
  activeModule(selectedModule);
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
  panel.showModal();
  close.focus();
}
function hideInspection() {
  if (panel.hidden) return;
  panel.close();
  panel.hidden = true;
  selected = null;
  selectedModule = null;
  active(null);
  activeModule(null);
  trigger?.setAttribute('aria-expanded', 'false');
  trigger?.focus();
  trigger = null;
}
document.querySelectorAll('.lb-inspect').forEach(button => {
  button.hidden = false;
  button.addEventListener('click', () => showInspection(button));
});
close.addEventListener('click', hideInspection);
panel.addEventListener('cancel', event => { event.preventDefault(); hideInspection(); });
const filter = document.querySelector('#lb-filter');
const count = document.querySelector('#lb-count');
const status = document.querySelector('#lb-status-filter');
const discipline = document.querySelector('#lb-group-filter');
function filterDirectory() {
  const query = filter.value.trim().toLowerCase();
  let visible = 0;
  for (const group of document.querySelectorAll('.lb-directory section')) {
    let groupCount = 0;
    for (const item of group.querySelectorAll('li')) {
      const matches = item.textContent.toLowerCase().includes(query) &&
        (status.value === 'all' || item.dataset.showroomState === status.value) &&
        (discipline.value === 'all' || item.dataset.showroomGroup === discipline.value);
      item.hidden = !matches;
      if (matches) { visible++; groupCount++; }
    }
    group.hidden = groupCount === 0;
  }
  count.textContent = visible + ' of 30 entries';
}
filter.addEventListener('input', filterDirectory);
status.addEventListener('change', filterDirectory);
discipline.addEventListener('change', filterDirectory);
document.addEventListener('keydown', event => {
  if (event.key === '/' && panel.hidden && !event.ctrlKey && !event.metaKey &&
      !event.altKey && !['INPUT','TEXTAREA','SELECT'].includes(document.activeElement?.tagName)) {
    event.preventDefault();
    filter.focus();
  }
});
document.querySelector('.lb-filter').hidden = false;
