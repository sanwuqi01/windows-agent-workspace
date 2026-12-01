import { createRequire } from 'node:module';
import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const measure = (time) => {
  const failures = [];
  const root = document.querySelector('[data-composition-id]');
  if (!root) return ['缺少 [data-composition-id] 合成根元素'];
  const label = el => {
    const id = el.id ? `#${el.id}` : '';
    const cls = typeof el.className === 'string' && el.className.trim() ? '.' + el.className.trim().replace(/\s+/g, '.') : '';
    return `${el.localName}${id}${cls}`;
  };
  const visible = el => {
    let current = el;
    while (current && current !== document.documentElement) {
      const s = getComputedStyle(current);
      if (s.display === 'none' || s.visibility !== 'visible' || Number(s.opacity) < 0.02) return false;
      current = current.parentElement;
    }
    const r = el.getBoundingClientRect();
    return r.width > 0.5 && r.height > 0.5;
  };
  const background = el => !!el.closest('[data-background]');
  const bounds = (r, name) => {
    if (r.left < 95 || r.right > 985 || r.top < 195 || r.bottom > 1451)
      failures.push(`${name} 超出安全区 [96,984]×[196,1450]：left=${Math.round(r.left)}, top=${Math.round(r.top)}, right=${Math.round(r.right)}, bottom=${Math.round(r.bottom)}`);
  };
  const elements = [...root.querySelectorAll('*')].filter(visible);
  for (const el of elements) {
    if (background(el)) continue;
    const s = getComputedStyle(el);
    const textNodes = [...el.childNodes].filter(n => n.nodeType === Node.TEXT_NODE && n.textContent.trim());
    // A parent used only for positioning is not itself a visual object. Check painted leaves, text, SVG and declared items.
    const painted = s.backgroundImage !== 'none' || (s.backgroundColor !== 'rgba(0, 0, 0, 0)' && s.backgroundColor !== 'transparent') ||
      parseFloat(s.borderTopWidth) > 0 || parseFloat(s.borderRightWidth) > 0 || parseFloat(s.borderBottomWidth) > 0 || parseFloat(s.borderLeftWidth) > 0;
    if (textNodes.length || painted || el.hasAttribute('data-item') || el instanceof SVGElement && (el.localName === 'svg' || el.localName === 'path'))
      bounds(el.getBoundingClientRect(), label(el));
    if (!textNodes.length) continue;
    const size = parseFloat(s.fontSize);
    if (size < 44) failures.push(`${label(el)} 可见文字字号 ${size}px，小于 44px：${el.textContent.trim().slice(0, 36)}`);
    if (el.clientWidth && el.scrollWidth > el.clientWidth + 1)
      failures.push(`${label(el)} 文字横向溢出：scrollWidth=${el.scrollWidth}, clientWidth=${el.clientWidth}`);
    for (const node of textNodes) {
      const range = document.createRange();
      range.selectNodeContents(node);
      const rects = [...range.getClientRects()].filter(r => r.width > 0.5 && r.height > 0.5);
      for (const r of rects) bounds(r, `${label(el)} 文字“${node.textContent.trim().slice(0, 24)}”`);
      if (rects.length > 1 || (rects.length === 1 && el.clientWidth && rects[0].width > el.clientWidth + 1))
        failures.push(`${label(el)} 文字发生浏览器自动折行或截断，请缩短文字、调小字号或用 <br> 明确分行：${node.textContent.trim().slice(0, 40)}`);
    }
  }
  const items = [...root.querySelectorAll('[data-item]')].filter(el => visible(el) && !background(el));
  for (let i = 0; i < items.length; i++) for (let j = i + 1; j < items.length; j++) {
    const a = items[i].getBoundingClientRect(), b = items[j].getBoundingClientRect();
    const area = Math.max(0, Math.min(a.right,b.right)-Math.max(a.left,b.left)) * Math.max(0, Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top));
    const smaller = Math.min(a.width*a.height, b.width*b.height);
    if (smaller && area / smaller > 0.2) failures.push(`${label(items[i])} 与 ${label(items[j])} 重叠 ${Math.round(area/smaller*100)}%，超过 20%`);
  }
  return [...new Set(failures)].map(reason => `t=${time.toFixed(2)}s ${reason}`);
};

export async function checkLayout({ appRoot, project, output, expected }) {
  const require = createRequire(path.join(appRoot, 'package.json'));
  const puppeteer = require('puppeteer-core');
  const evidence = path.join(output, 'layout-qa');
  await mkdir(evidence, { recursive: true });
  const browser = await puppeteer.launch({ executablePath: process.env.HYPERFRAMES_BROWSER_PATH,
    headless: true, args: ['--no-sandbox', '--disable-dev-shm-usage'] });
  const failures = [];
  try {
    const page = await browser.newPage();
    await page.setViewport({ width: expected.width, height: expected.height, deviceScaleFactor: 1 });
    await page.goto(pathToFileURL(path.join(project, 'index.html')).href, { waitUntil: 'load' });
    await page.evaluate(async () => { if (document.fonts?.ready) await document.fonts.ready; });
    const times = [Math.max(0, expected.duration * 0.35), Math.max(0, expected.duration * 0.65), Math.max(0, expected.duration - 0.4)];
    for (let i = 0; i < times.length; i++) {
      const time = times[i];
      const result = await page.evaluate(async t => {
        const timelines = window.__timelines;
        if (!timelines || !Object.values(timelines).length) return '缺少 window.__timelines，无法在指定时刻检查画面';
        for (const timeline of Object.values(timelines)) {
          if (!timeline || typeof timeline.seek !== 'function') return 'window.__timelines 中存在无法 seek 的时间轴';
          timeline.pause().seek(t, false);
        }
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        return null;
      }, time);
      if (result) failures.push(`t=${time.toFixed(2)}s ${result}`);
      else failures.push(...await page.evaluate(measure, time));
      await page.screenshot({ path: path.join(evidence, `frame-${i+1}.png`) });
    }
    const report = { passed: failures.length === 0, times, failures, screenshots: times.map((_, i) => `frame-${i+1}.png`) };
    await writeFile(path.join(evidence, 'report.json'), JSON.stringify(report, null, 2) + '\n');
  } finally { await browser.close(); }
  if (failures.length) {
    const error = new Error(`版式质检失败（证据：${evidence}）：\n${failures.join('\n')}`);
    error.exitCode = 3;
    throw error;
  }
  console.log(`版式质检通过：${evidence}`);
}
