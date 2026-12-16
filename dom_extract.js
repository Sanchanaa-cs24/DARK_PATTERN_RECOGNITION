() => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim().slice(0, 320);
  const visible = e => {
    const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 1 && r.height > 1 && s.display !== 'none' &&
      s.visibility !== 'hidden' && Number(s.opacity) > 0 && r.bottom > 0 && r.right > 0 &&
      r.top < innerHeight && r.left < innerWidth;
  };
  const laidOut = e => {
    const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 1 && r.height > 1 && s.display !== 'none' &&
      s.visibility !== 'hidden' && Number(s.opacity) > 0;
  };
  const selector = 'h1,h2,h3,h4,p,button,a[href],label,summary,li,select,textarea,input,dialog,[role=button],[role=dialog],[role=checkbox],[role=alert],[role=status],[role=heading],[aria-live]';
  const items = [];
  for (const e of document.querySelectorAll(selector)) {
    if (items.length >= 260) break;
    if (!visible(e)) continue;
    const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    const tag = e.tagName.toLowerCase(), type = (e.getAttribute('type') || '').toLowerCase();
    const label = e.labels ? Array.from(e.labels).map(l => l.innerText).join(' ') : '';
    const text = clean(e.getAttribute('aria-label') || label || e.getAttribute('placeholder') || e.getAttribute('alt') || (tag === 'input' ? '' : e.innerText) || e.getAttribute('title'));
    if (!text && !['input','select','textarea'].includes(tag)) continue;
    const top = document.elementFromPoint(Math.max(0, Math.min(innerWidth-1, r.x+r.width/2)),
      Math.max(0, Math.min(innerHeight-1, r.y+r.height/2)));
    items.push({tag, type, role: e.getAttribute('role') || '', text,
      occluded: !!top && !e.contains(top) && !top.contains(e),
      checked: type === 'checkbox' || type === 'radio' ? e.checked : null,
      optional: !e.required && !e.hasAttribute('required'),
      box: [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)],
      color: s.color, background: s.backgroundColor, fontSize: parseFloat(s.fontSize) || 0,
      href: tag === 'a' ? e.href : ''});
  }
  const links = Array.from(document.querySelectorAll('a[href]')).slice(0, 700).filter(laidOut)
    .map(a => ({text: clean(a.innerText || a.getAttribute('aria-label')), href: a.href}));
  const textNodes = [];
  const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
  let node;
  while (textNodes.length < 240 && (node = walker.nextNode())) {
    const parent = node.parentElement;
    const text = clean(node.nodeValue);
    if (!parent || text.split(/\s+/).length < 2 || !visible(parent)) continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    const r = range.getBoundingClientRect();
    if (r.width <= 1 || r.height <= 1 || r.bottom <= 0 || r.right <= 0 || r.top >= innerHeight || r.left >= innerWidth) continue;
    const x = Math.max(0, r.x), y = Math.max(0, r.y);
    const top = document.elementFromPoint(Math.min(innerWidth-1, x + Math.max(1, r.width/2)),
      Math.min(innerHeight-1, y + Math.max(1, r.height/2)));
    if (top && !parent.contains(top) && !top.contains(parent)) continue;
    textNodes.push({text, box:[Math.round(x), Math.round(y), Math.round(Math.min(innerWidth, r.right)-x), Math.round(Math.min(innerHeight, r.bottom)-y)]});
  }
  return {title: clean(document.title), items, textNodes, links,
    hasPassword: !!document.querySelector('input[type=password]'),
    captcha: !!document.querySelector('iframe[src*="captcha"],[id*="captcha"],[class*="captcha"]'),
    dialogs: Array.from(document.querySelectorAll('[role=dialog],dialog')).filter(visible).length,
    viewport: [innerWidth, innerHeight]};
}
