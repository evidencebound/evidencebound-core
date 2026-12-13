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
  theme.textContent = night ? 'Day' : 'Night';
  theme.setAttribute('aria-label', night ? 'Switch to day mode' : 'Switch to night mode');
}
function setPause(value) {
  paused = value;
  body.dataset.paused = String(paused || reduce.matches);
  pause.setAttribute('aria-pressed', String(paused || reduce.matches));
  pause.textContent = reduce.matches ? 'Motion off' : paused ? 'Resume' : 'Pause';
  pause.setAttribute('aria-label', reduce.matches ? 'Motion reduced' : paused ? 'Resume motion' : 'Pause motion');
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
const desktop = matchMedia('(min-width: 801px)');

function setBus(svg, lanes) {
  svg.querySelector('.lb-bus').setAttribute('d', lanes.join(' '));
  svg.querySelector('.lb-backbone-packet').setAttribute('d', lanes[2]);
}

function layoutCircuit(container, layout) {
  const svg = container.querySelector('svg');
  const box = container.getBoundingClientRect();
  if (!box.width || !box.height) return;
  svg.setAttribute('viewBox', `0 0 ${box.width} ${box.height}`);
  layout(svg, box);
}

function traces(svg, box) {
  const core = coordinates(network.querySelector('[data-node="core"]'), box);
  const lanes = [-12, -6, 0, 6, 12];
  setBus(svg, lanes.map(offset =>
    `M 14 ${core.y + offset} H ${box.width - 14}`
  ));
  const ports = {
    discovery: [-1, .2], harness: [-1, .5], learning: [-1, .8],
    native: [1, .2], synthesis: [1, .5], verification: [1, .8]
  };
  for (const node of network.querySelectorAll('[data-node]:not([data-node="core"])')) {
    const target = coordinates(node, box);
    const id = node.dataset.node;
    const vertical = id === 'composition';
    const [side, port] = ports[id] || [0, 0];
    const sx = vertical ? core.x : side < 0 ? core.left : core.right;
    const sy = vertical ? core.bottom : core.top + core.height * port;
    const tx = vertical ? target.x : side < 0 ? target.right : target.left;
    const ty = vertical ? target.top : target.y;
    const route = offset => {
      if (vertical) return `M ${sx + offset} ${sy} V ${ty}`;
      const bend = (sx + tx) / 2 + offset;
      return `M ${sx} ${sy + offset} H ${bend} V ${ty + offset} H ${tx}`;
    };
    setPath(svg, `.lb-wire[data-route="${id}"]`, [-7, 0, 7].map(route).join(' '));
    setPath(svg, `.lb-pulse[data-route="${id}"]`, route(0));
    for (const terminal of svg.querySelectorAll(`circle[data-route="${id}"]`)) {
      const source = terminal.dataset.end === 'source';
      terminal.setAttribute('cx', source ? sx : tx);
      terminal.setAttribute('cy', source ? sy : ty);
    }
  }
}

function boardTraces(svg, box) {
  const lanes = [10, 18, 26, 34, 42];
  setBus(svg, lanes.map(x => `M ${x} 9 V ${box.height - 9}`));
  for (const item of board.querySelectorAll('[data-module]')) {
    const {left, y} = coordinates(item, box);
    const id = item.dataset.module;
    const route = offset => `M ${26 + offset} ${y + offset} H ${left}`;
    setPath(svg, `.lb-wire[data-module-route="${id}"]`, [-7, 0, 7].map(route).join(' '));
    setPath(svg, `.lb-pulse[data-module-route="${id}"]`, route(0));
  }
}

// Narrow layouts use a separate five-channel vertical backplane.
function mobileTraces(container, svg, box) {
  const lanes = [12, 18, 24, 30, 36];
  setBus(svg, lanes.map(x => `M ${x} 8 V ${box.height - 8}`));
  const isNetwork = container === network;
  if (isNetwork) {
    const core = coordinates(container.querySelector('[data-node="core"]'), box);
    svg.querySelector('.lb-bus').setAttribute('d',
      svg.querySelector('.lb-bus').getAttribute('d') + ` M 24 ${core.y} H ${core.left}`);
  }
  const attr = isNetwork ? 'data-route' : 'data-module-route';
  const nodes = container.querySelectorAll(isNetwork ?
    '[data-node]:not([data-node="core"])' : '[data-module]');
  for (const node of nodes) {
    const target = coordinates(node, box);
    const id = isNetwork ? node.dataset.node : node.dataset.module;
    const route = offset => `M ${24 + offset} ${target.y + offset} H ${target.left}`;
    setPath(svg, `.lb-wire[${attr}="${id}"]`, [-6, 0, 6].map(route).join(' '));
    setPath(svg, `.lb-pulse[${attr}="${id}"]`, route(0));
    for (const terminal of svg.querySelectorAll(`circle[${attr}="${id}"]`)) {
      terminal.setAttribute('cx', terminal.dataset.end === 'source' ? 24 : target.left);
      terminal.setAttribute('cy', target.y);
    }
  }
}

function updateTraces() {
  layoutCircuit(network, desktop.matches ? traces : (svg, box) => mobileTraces(network, svg, box));
  layoutCircuit(board, desktop.matches ? boardTraces : (svg, box) => mobileTraces(board, svg, box));
}

if ('ResizeObserver' in window) {
  const observer = new ResizeObserver(updateTraces);
  observer.observe(network);
  observer.observe(board);
} else window.addEventListener('resize', updateTraces);
desktop.addEventListener('change', updateTraces);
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
  const details = panel.querySelector('#lb-inspect-details');
  details.replaceChildren();
  for (const extra of item.querySelectorAll(':scope > ul, :scope > .lb-metric')) {
    details.append(extra.cloneNode(true));
  }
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
// Native dialog focus stays within the inspection controls.
panel.addEventListener('keydown', event => {
  if (event.key !== 'Tab') return;
  const controls = [...panel.querySelectorAll('button:not([disabled]), a[href]')];
  const first = controls[0], last = controls[controls.length - 1];
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault(); last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault(); first.focus();
  }
});
document.querySelector('.lb-filter').hidden = false;

// Native disclosures keep the main board compact without removing any content.
function revealAnchor() {
  const id = location.hash.slice(1);
  if (!id) return;
  const target = document.getElementById(id);
  const fold = target?.closest('details');
  if (fold) {
    fold.open = true;
    target.scrollIntoView({block:'start'});
  }
}
window.addEventListener('hashchange', revealAnchor);
revealAnchor();
