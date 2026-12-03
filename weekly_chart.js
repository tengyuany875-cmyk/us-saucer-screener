/* Self-contained weekly display. No network requests or changes to detection. */
(() => {
  'use strict';
  const data = JSON.parse(document.getElementById('weekly-chart-data').textContent);
  const dialog = document.getElementById('weekly-chart-dialog');
  const largeBox = document.getElementById('weekly-large-chart');
  function chart(ticker, large = false) {
    const bars = data[ticker].bars.slice(large ? -104 : -52);
    const w = large ? 1100 : 660, h = large ? 470 : 330;
    const left = 12, right = 64, top = 18, priceBottom = h - 79, volTop = h - 67, volBottom = h - 36;
    const values = bars.flatMap(b => [b.high, b.low, b.sma10, b.sma40]).filter(Number.isFinite);
    let low = Math.min(...values), high = Math.max(...values);
    const pad = Math.max((high - low) * .07, high * .002);
    low -= pad; high += pad;
    const x = i => left + (i + .5) * (w - left - right) / bars.length;
    const y = value => top + (high - value) / (high - low) * (priceBottom - top);
    const ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
    svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', `${ticker}、${bars[0].date}週から${bars.at(-1).date}週の週足ローソク足、10週・40週移動平均線、出来高`);
    const add = (tag, attrs, text, parent = svg) => {
      const e = document.createElementNS(ns, tag);
      for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
      if (text !== undefined) e.textContent = text;
      parent.append(e); return e;
    };
    const fs = large ? 12 : 16;
    for (let i = 0; i < 4; i++) {
      const value = low + (high - low) * i / 3, pos = y(value);
      add('line', {x1: left, x2: w - right + 3, y1: pos, y2: pos, class: 'weekly-chart-grid'});
      add('text', {x: w - right + 8, y: pos + 5, class: 'weekly-chart-axis', 'font-size': fs}, value.toFixed(value >= 1000 ? 0 : value >= 100 ? 1 : 2));
    }
    const volMax = Math.max(...bars.map(b => b.volume), 1), body = (w - left - right) / bars.length * .58;
    const money = value => `$${value.toFixed(2)}`;
    bars.forEach((b, i) => {
      const color = b.close >= b.open ? '#2c8565' : '#c17468', group = add('g', {'data-week': b.date});
      add('title', {}, `${b.date}週 始${money(b.open)} 高${money(b.high)} 安${money(b.low)} 終${money(b.close)} 出来高${b.volume.toLocaleString('en-US')}`, group);
      add('line', {x1: x(i), x2: x(i), y1: y(b.high), y2: y(b.low), stroke: color, 'stroke-width': 1.3}, undefined, group);
      add('rect', {x: x(i) - body / 2, y: Math.min(y(b.open), y(b.close)), width: body, height: Math.max(1.4, Math.abs(y(b.open) - y(b.close))), fill: color}, undefined, group);
      const volHeight = (volBottom - volTop) * b.volume / volMax;
      add('rect', {x: x(i) - body / 2, y: volBottom - volHeight, width: body, height: volHeight, fill: color, opacity: .35}, undefined, group);
    });
    for (const [key, color] of [['sma10', '#31866a'], ['sma40', '#bd8d38']]) {
      let connected = false;
      const path = bars.map((b, i) => {
        if (!Number.isFinite(b[key])) { connected = false; return ''; }
        const command = connected ? 'L' : 'M'; connected = true;
        return `${command}${x(i).toFixed(2)},${y(b[key]).toFixed(2)}`;
      }).join(' ');
      add('path', {d: path, fill: 'none', stroke: color, 'stroke-width': 1.8, 'stroke-linejoin': 'round'});
    }
    for (const i of [0, Math.floor((bars.length - 1) / 2), bars.length - 1]) {
      add('text', {x: x(i), y: h - 8, 'text-anchor': i === 0 ? 'start' : i === bars.length - 1 ? 'end' : 'middle', class: 'weekly-chart-axis', 'font-size': fs}, bars[i].date.slice(0, 7).replace('-', '/'));
    }
    return svg;
  }
  const render = box => {
    const frame = box.querySelector('.weekly-chart-frame');
    if (!frame.firstChild) frame.append(chart(box.dataset.weeklyTicker));
  };
  if ('IntersectionObserver' in window) {
    const observer = new IntersectionObserver(entries => {
      for (const entry of entries) if (entry.isIntersecting) { render(entry.target); observer.unobserve(entry.target); }
    }, {rootMargin: '300px'});
    document.querySelectorAll('.weekly-chart').forEach(box => observer.observe(box));
  } else document.querySelectorAll('.weekly-chart').forEach(render);
  document.addEventListener('click', event => {
    const button = event.target.closest('[data-weekly-expand]');
    if (!button) return;
    const ticker = button.dataset.weeklyExpand;
    document.getElementById('weekly-chart-title').textContent = ticker;
    largeBox.replaceChildren(chart(ticker, true));
    dialog.showModal();
    largeBox.scrollLeft = largeBox.scrollWidth;
  });
  document.getElementById('weekly-chart-close').addEventListener('click', () => dialog.close());
})();
