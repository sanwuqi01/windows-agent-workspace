#!/usr/bin/env node
/**
 * Cross-platform (macOS + Win 11) Parameterized Multi-Directional Pure Kinetic Typography Renderer.
 * 100% Transparent Background (ProRes 4444 yuva444p10le).
 *
 * Usage:
 *   node render_kinetic.mjs <plan.json> <output_dir> [--per-beat] [--preview]
 *
 * Modes:
 *   Default      : Renders one continuous transparent ProRes 4444 .mov across the whole plan duration.
 *   --per-beat   : Renders one compact transparent ProRes 4444 .mov per beat + kinetic_manifest.json
 *                  (recommended for full-episode Jianying overlay tracks: fast render, small files, exact timestamps).
 *   --preview    : Also writes studio-backdrop composited preview MP4 / beat keyframes for visual review.
 */
import { execFileSync, spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const WIDTH = 1080;
const HEIGHT = 1920;

const args = process.argv.slice(2);
const wantPreview = args.includes('--preview');
const perBeat = args.includes('--per-beat');
const positional = args.filter((a) => !a.startsWith('--'));
const [planPath, outDir] = positional;

if (!planPath || !outDir) {
  console.error('Usage: node render_kinetic.mjs <plan.json> <output_dir> [--per-beat] [--preview]');
  process.exit(1);
}

const findFirst = (candidates) => candidates.find((p) => p && fs.existsSync(p));

function findBrowserBinary() {
  const candidates = [
    process.env.CHROME_BIN,
    process.env.EDGE_BIN,
    process.env.HYPERFRAMES_BROWSER_PATH,
  ];
  if (process.platform === 'win32') {
    candidates.push(
      'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
      'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
      'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
      'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
    );
  } else {
    candidates.push(
      '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
      '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    );
  }
  const found = findFirst(candidates);
  if (!found) {
    throw new Error('未找到可用的 Chromium/Edge 浏览器，请设置 CHROME_BIN 或 EDGE_BIN');
  }
  return found;
}

function findFfmpegBinary() {
  const candidates = [process.env.FFMPEG_BIN, process.env.HYPERFRAMES_FFMPEG_PATH];
  if (process.platform === 'win32') {
    candidates.push('C:\\Users\\Administrator\\ffmpeg-dl\\bin\\ffmpeg.exe');
  }
  return findFirst(candidates) || 'ffmpeg';
}

const BROWSER_BIN = findBrowserBinary();
const FFMPEG_BIN = findFfmpegBinary();

const plan = JSON.parse(fs.readFileSync(planPath, 'utf8').replace(/^\uFEFF/, ''));
const FPS = Number(plan.fps || 30);
const ACCENT = String(plan.accent_color || '#FFF589');
const resolvedOut = path.resolve(outDir);
fs.mkdirSync(resolvedOut, { recursive: true });

const winFontsDir = 'C:\\Users\\Administrator\\AppData\\Local\\Microsoft\\Windows\\Fonts';
const fontHeavy = findFirst([
  process.env.KINETIC_FONT_HEAVY,
  path.join(winFontsDir, '思源宋体 Heavy.otf'),
  path.join(winFontsDir, '思源宋体 Bold.otf'),
  'C:\\Windows\\Fonts\\SourceHanSerifCN-Heavy.otf',
  'C:\\Windows\\Fonts\\SourceHanSerifCN-Bold.otf',
  '/Users/huamingtan/Library/Fonts/SourceHanSerifCN-Heavy-4.otf',
  'C:\\Windows\\Fonts\\msyhbd.ttc',
]);
const fontLight = findFirst([
  process.env.KINETIC_FONT_LIGHT,
  path.join(winFontsDir, '思源宋体 ExtraLight.otf'),
  path.join(winFontsDir, '思源宋体 Light.otf'),
  path.join(winFontsDir, '思源宋体 Regular.otf'),
  '/Users/huamingtan/Library/Fonts/SourceHanSerifCN-ExtraLight-3.otf',
  fontHeavy,
]);
if (!fontHeavy) {
  throw new Error('未找到思源宋体字体文件，请通过 KINETIC_FONT_HEAVY 指定或安装思源宋体 Bold/Heavy');
}

const fontHeavyUrl = pathToFileURL(fontHeavy).href;
const fontLightUrl = pathToFileURL(fontLight).href;

function esc(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function buildBeatMarkup(beat, idx) {
  const id = `beat_${idx}`;
  if (beat.layout === 'cross_overlap') {
    return `
    <div class="beat" id="${id}" data-layout="cross_overlap">
      <div class="co-watermark sh-soft" id="${id}_wm">${esc(beat.watermark)}</div>
      <div class="co-cross sh-hard" id="${id}_cross">${esc(beat.cross_phrase)}</div>
      <div class="co-punch-wrap" id="${id}_punch">
        <span class="co-punch-pre sh-hard">${esc(beat.punch_prefix)}</span><span class="co-punch-hero sh-hard">${esc(beat.punch_hero)}</span>
      </div>
    </div>`;
  }
  if (beat.layout === 'staircase_stagger') {
    return `
    <div class="beat" id="${id}" data-layout="staircase_stagger">
      <div class="ss-bgnum" id="${id}_bgnum">${esc(beat.bg_num)}</div>
      <div class="ss-vert sh-soft" id="${id}_vert">${esc(beat.edge_vertical)}</div>
      <div class="ss-step1" id="${id}_s1">
        <span class="ss-small sh-hard">${esc(beat.step1_small)}</span><span class="ss-big sh-hard">${esc(beat.step1_big)}</span>
      </div>
      <div class="ss-step2 sh-hard" id="${id}_s2">${esc(beat.step2_track)}</div>
    </div>`;
  }
  if (beat.layout === 'vertical_edge_split') {
    return `
    <div class="beat" id="${id}" data-layout="vertical_edge_split">
      <div class="ve-left sh-hard" id="${id}_left">${esc(beat.left_vertical_hero)}</div>
      <div class="ve-right-box">
        <div class="ve-cursor-row" id="${id}_cur_wrap">
          <span class="ve-cursor-text sh-hard" id="${id}_cur_txt">${esc(beat.cursor_phrase)}</span><span class="ve-cursor-bar" id="${id}_cur_bar"></span>
        </div>
        <div class="ve-sub sh-soft" id="${id}_sub">${esc(beat.sub_note)}</div>
      </div>
    </div>`;
  }
  if (beat.layout === 'surround_scatter') {
    return `
    <div class="beat" id="${id}" data-layout="surround_scatter">
      <div class="sc-wm" id="${id}_wm">${esc(beat.bg_watermark)}</div>
      <div class="sc-tilt sh-hard" id="${id}_tilt">${esc(beat.tilt_punch)}</div>
      <div class="sc-stat-wrap" id="${id}_stat">
        <span class="sc-num sh-hard">${esc(beat.stat_num)}</span><span class="sc-unit sh-soft">${esc(beat.stat_unit)}</span>
      </div>
      <div class="sc-vert sh-soft" id="${id}_vert">${esc(beat.side_vertical)}</div>
      <div class="sc-lower sh-hard" id="${id}_lower">${esc(beat.lower_punch)}</div>
    </div>`;
  }
  throw new Error(`未知版式: ${beat.layout}`);
}

function buildHtml(beats) {
  const beatsHtml = beats.map((b, i) => buildBeatMarkup(b, i)).join('\n');
  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<style>
  @font-face { font-family: 'KineticSerif'; src: url('${fontHeavyUrl}'); font-weight: 700 900; }
  @font-face { font-family: 'KineticSerif'; src: url('${fontLightUrl}'); font-weight: 200 400; }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: ${WIDTH}px; height: ${HEIGHT}px; overflow: hidden;
    background: transparent !important;
    font-family: 'KineticSerif', serif;
    -webkit-font-smoothing: antialiased;
  }
  #stage { position: relative; width: ${WIDTH}px; height: ${HEIGHT}px; background: transparent; }
  .beat { position: absolute; inset: 0; opacity: 0; }
  .sh-hard { text-shadow: 0 6px 18px rgba(0, 0, 0, 0.65), 0 2px 4px rgba(0, 0, 0, 0.55); }
  .sh-soft { text-shadow: 0 4px 12px rgba(0, 0, 0, 0.42); }

  /* LAYOUT 1: cross_overlap */
  .co-watermark { position: absolute; left: 64px; top: 200px; font-weight: 900; font-size: 270px; line-height: 0.95; color: rgba(255, 245, 137, 0.28); letter-spacing: 0.04em; transform-origin: left center; }
  .co-cross { position: absolute; left: 112px; top: 306px; font-weight: 900; font-size: 74px; line-height: 1.1; color: #FFFFFF; letter-spacing: 0.08em; font-style: italic; }
  .co-punch-wrap { position: absolute; right: 84px; top: 472px; display: flex; align-items: baseline; white-space: nowrap; }
  .co-punch-pre { font-weight: 400; font-size: 58px; color: #FFFFFF; letter-spacing: 0.06em; }
  .co-punch-hero { font-weight: 900; font-size: 142px; line-height: 0.92; color: ${ACCENT}; margin-left: 8px; }

  /* LAYOUT 2: staircase_stagger */
  .ss-bgnum { position: absolute; left: 56px; top: 380px; font-weight: 900; font-size: 290px; line-height: 0.85; color: rgba(255, 255, 255, 0.14); font-style: italic; }
  .ss-vert { position: absolute; right: 76px; top: 220px; writing-mode: vertical-rl; font-weight: 300; font-size: 40px; color: ${ACCENT}; letter-spacing: 0.36em; }
  .ss-step1 { position: absolute; left: 96px; top: 245px; display: flex; align-items: baseline; transform-origin: left center; }
  .ss-small { font-weight: 400; font-size: 56px; color: #FFFFFF; letter-spacing: 0.06em; }
  .ss-big { font-weight: 900; font-size: 136px; line-height: 0.95; color: ${ACCENT}; margin-left: 10px; font-style: italic; }
  .ss-step2 { position: absolute; right: 148px; top: 495px; font-weight: 900; font-size: 72px; color: #FFFFFF; white-space: nowrap; }

  /* LAYOUT 3: vertical_edge_split */
  .ve-left { position: absolute; left: 72px; top: 215px; writing-mode: vertical-rl; font-weight: 900; font-size: 132px; line-height: 1.0; color: ${ACCENT}; letter-spacing: 0.10em; }
  .ve-right-box { position: absolute; left: 266px; top: 318px; width: 740px; display: flex; flex-direction: column; align-items: flex-start; gap: 24px; }
  .ve-cursor-row { display: inline-flex; align-items: center; white-space: nowrap; }
  .ve-cursor-text { font-weight: 900; font-size: 86px; line-height: 1.1; color: #FFFFFF; letter-spacing: 0.05em; }
  .ve-cursor-bar { display: inline-block; width: 12px; height: 82px; background: ${ACCENT}; margin-left: 10px; box-shadow: 0 4px 12px rgba(0, 0, 0, 0.5); }
  .ve-sub { font-weight: 300; font-size: 46px; color: rgba(255, 255, 255, 0.84); letter-spacing: 0.22em; padding-left: 4px; }

  /* LAYOUT 4: surround_scatter */
  .sc-wm { position: absolute; left: 0; top: 215px; width: 1080px; text-align: center; font-weight: 900; font-size: 215px; line-height: 1; color: rgba(255, 255, 255, 0.13); letter-spacing: 0.08em; transform-origin: center center; }
  .sc-tilt { position: absolute; left: 86px; top: 240px; font-weight: 900; font-size: 98px; line-height: 1.05; color: ${ACCENT}; letter-spacing: 0.04em; transform-origin: left center; }
  .sc-stat-wrap { position: absolute; right: 144px; top: 418px; display: flex; align-items: baseline; white-space: nowrap; }
  .sc-num { font-weight: 900; font-size: 176px; line-height: 0.88; color: ${ACCENT}; letter-spacing: -0.03em; }
  .sc-unit { font-weight: 300; font-size: 56px; color: #FFFFFF; margin-left: 8px; }
  .sc-vert { position: absolute; right: 68px; top: 415px; writing-mode: vertical-rl; font-weight: 300; font-size: 36px; color: rgba(255, 255, 255, 0.85); letter-spacing: 0.28em; }
  .sc-lower { position: absolute; left: 0; top: 1245px; width: 1080px; text-align: center; font-weight: 900; font-size: 80px; line-height: 1.1; color: #FFFFFF; letter-spacing: 0.12em; }
</style>
</head>
<body>
<div id="stage">
${beatsHtml}
</div>
<script>
  const BEATS = ${JSON.stringify(beats)};
  const clamp = (v, lo = 0, hi = 1) => Math.max(lo, Math.min(hi, v));
  const easeOutExpo = (t) => (t >= 1 ? 1 : 1 - Math.pow(2, -10 * t));
  const easeOutQuart = (t) => 1 - Math.pow(1 - t, 4);
  const easeInCubic = (t) => t * t * t;
  const $ = (id) => document.getElementById(id);
  const pExpo = (local, start, dur) => easeOutExpo(clamp((local - start) / dur));
  const pQuart = (local, start, dur) => easeOutQuart(clamp((local - start) / dur));

  window.__setTime = function(t) {
    BEATS.forEach((beat, idx) => {
      const id = 'beat_' + idx;
      const root = $(id);
      const local = t - beat.start_s;
      const dur = beat.duration_s;
      if (local < 0 || local > dur) { root.style.opacity = '0'; return; }

      const exitDur = Math.min(0.18, dur * 0.12);
      const exitP = local > dur - exitDur ? 1 - easeInCubic(clamp((local - (dur - exitDur)) / exitDur)) : 1;
      root.style.opacity = exitP.toFixed(4);

      if (beat.layout === 'cross_overlap') {
        const pWm = pQuart(local, 0.0, 0.45);
        const wm = $(id + '_wm');
        wm.style.opacity = clamp(pWm * 1.2).toFixed(3);
        wm.style.transform = 'scale(' + (1.18 - 0.18 * pWm).toFixed(4) + ')';

        const pCr = pExpo(local, 0.14, 0.46);
        const sideClip = ((1 - pCr) * 50).toFixed(2);
        const cr = $(id + '_cross');
        cr.style.clipPath = 'inset(0% ' + sideClip + '% 0% ' + sideClip + '%)';
        cr.style.opacity = clamp(pCr * 1.5).toFixed(3);

        const pPu = pExpo(local, Math.min(0.45, dur * 0.25), 0.44);
        const pu = $(id + '_punch');
        pu.style.clipPath = 'inset(0% 0% ' + ((1 - pPu) * 100).toFixed(2) + '% 0%)';
        pu.style.transform = 'translate3d(0,' + (-(1 - pPu) * 32).toFixed(2) + 'px,0)';
        pu.style.opacity = clamp(pPu * 1.5).toFixed(3);
      } else if (beat.layout === 'staircase_stagger') {
        const pBg = pQuart(local, 0.0, 0.55);
        const bg = $(id + '_bgnum');
        bg.style.opacity = pBg.toFixed(3);
        bg.style.transform = 'translate3d(' + (-(1 - pBg) * 28).toFixed(2) + 'px,' + ((1 - pBg) * 24).toFixed(2) + 'px,0)';

        const pVt = pExpo(local, 0.10, 0.46);
        const vt = $(id + '_vert');
        vt.style.clipPath = 'inset(0% 0% ' + ((1 - pVt) * 100).toFixed(2) + '% 0%)';
        vt.style.opacity = clamp(pVt * 1.4).toFixed(3);

        const pS1 = pExpo(local, 0.04, 0.46);
        const s1 = $(id + '_s1');
        s1.style.clipPath = 'inset(0% ' + ((1 - pS1) * 100).toFixed(2) + '% 0% 0%)';
        s1.style.transform = 'rotate(-3deg) translate3d(' + (-(1 - pS1) * 46).toFixed(2) + 'px,0,0)';
        s1.style.opacity = clamp(pS1 * 1.4).toFixed(3);

        const pS2 = pExpo(local, Math.min(0.42, dur * 0.22), 0.52);
        const s2 = $(id + '_s2');
        s2.style.letterSpacing = (0.36 - 0.30 * pS2).toFixed(3) + 'em';
        s2.style.transform = 'translate3d(' + ((1 - pS2) * 36).toFixed(2) + 'px,0,0)';
        s2.style.opacity = clamp(pS2 * 1.3).toFixed(3);
      } else if (beat.layout === 'vertical_edge_split') {
        const pL = pExpo(local, 0.0, 0.48);
        const l = $(id + '_left');
        l.style.clipPath = 'inset(0% 0% ' + ((1 - pL) * 100).toFixed(2) + '% 0%)';
        l.style.transform = 'translate3d(0,' + (-(1 - pL) * 28).toFixed(2) + 'px,0)';
        l.style.opacity = clamp(pL * 1.4).toFixed(3);

        const txt = $(id + '_cur_txt');
        const bar = $(id + '_cur_bar');
        const pC = clamp((local - 0.18) / 0.45);
        const chars = beat.cursor_phrase.length;
        const shown = Math.max(0, Math.ceil(easeOutQuart(pC) * chars));
        const rightClip = (((chars - shown) / chars) * 100).toFixed(2);
        txt.style.clipPath = 'inset(0% ' + rightClip + '% 0% 0%)';
        txt.style.opacity = local >= 0.18 ? '1' : '0';
        const blink = Math.floor(local * 6) % 2 === 0 ? 1 : 0.25;
        bar.style.opacity = local >= 0.18 ? (pC < 1 ? '1' : String(blink)) : '0';
        bar.style.transform = 'translate3d(' + (-Math.round((chars - shown) * 88)) + 'px,0,0)';

        const pSub = pExpo(local, Math.min(0.60, dur * 0.28), 0.44);
        const sub = $(id + '_sub');
        sub.style.clipPath = 'inset(' + ((1 - pSub) * 100).toFixed(2) + '% 0% 0% 0%)';
        sub.style.transform = 'translate3d(0,' + ((1 - pSub) * 18).toFixed(2) + 'px,0)';
        sub.style.opacity = clamp(pSub * 1.3).toFixed(3);
      } else if (beat.layout === 'surround_scatter') {
        const pDrift = clamp(local / dur);
        const wm = $(id + '_wm');
        wm.style.opacity = clamp(local / 0.25).toFixed(3);
        wm.style.transform = 'scale(' + (1.0 + 0.07 * pDrift).toFixed(4) + ')';

        const pTi = pExpo(local, 0.04, 0.38);
        const ti = $(id + '_tilt');
        ti.style.opacity = clamp(pTi * 1.5).toFixed(3);
        ti.style.transform = 'rotate(-4deg) scale(' + (1.24 - 0.24 * pTi).toFixed(4) + ')';

        const pSt = pExpo(local, 0.22, 0.44);
        const st = $(id + '_stat');
        st.style.clipPath = 'inset(' + ((1 - pSt) * 100).toFixed(2) + '% 0% 0% 0%)';
        st.style.transform = 'translate3d(0,' + ((1 - pSt) * 44).toFixed(2) + 'px,0)';
        st.style.opacity = clamp(pSt * 1.4).toFixed(3);

        const pVt = pExpo(local, 0.34, 0.42);
        const vt = $(id + '_vert');
        vt.style.clipPath = 'inset(0% 0% ' + ((1 - pVt) * 100).toFixed(2) + '% 0%)';
        vt.style.opacity = clamp(pVt * 1.3).toFixed(3);

        const pLo = pExpo(local, Math.min(0.55, dur * 0.26), 0.42);
        const lo = $(id + '_lower');
        const lc = ((1 - pLo) * 50).toFixed(2);
        lo.style.clipPath = 'inset(0% ' + lc + '% 0% ' + lc + '%)';
        lo.style.opacity = clamp(pLo * 1.5).toFixed(3);
      }
    });
  };
  window.__setTime(0);
</script>
</body>
</html>`;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function getWsUrl(port) {
  for (let i = 0; i < 60; i++) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/json/list`);
      const list = await res.json();
      const page = list.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
      if (page) return page.webSocketDebuggerUrl;
    } catch {}
    await sleep(150);
  }
  throw new Error(`Browser CDP failed to start on port ${port}`);
}

class CDPClient {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.id = 0;
    this.pending = new Map();
    this.ready = new Promise((resolve, reject) => {
      this.ws.addEventListener('open', resolve);
      this.ws.addEventListener('error', reject);
    });
    this.ws.addEventListener('message', (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(msg.error.message));
        else resolve(msg.result);
      }
    });
  }
  async send(method, params = {}) {
    await this.ready;
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  close() { this.ws.close(); }
}

async function renderClip(cdp, beatsForClip, durationS, outMovPath, kfPngPath) {
  const htmlFile = path.join(resolvedOut, '_render_tmp.html');
  const framesDir = path.join(resolvedOut, '_frames_tmp');
  fs.rmSync(framesDir, { recursive: true, force: true });
  fs.mkdirSync(framesDir, { recursive: true });
  fs.writeFileSync(htmlFile, buildHtml(beatsForClip), 'utf8');

  await cdp.send('Page.navigate', { url: pathToFileURL(htmlFile).href });
  await sleep(350);
  await cdp.send('Runtime.evaluate', { expression: 'document.fonts.ready', awaitPromise: true });

  const totalFrames = Math.max(1, Math.round(durationS * FPS));
  const kfIndex = Math.min(totalFrames - 1, Math.round(Math.min(1.0, durationS * 0.65) * FPS));

  for (let f = 0; f < totalFrames; f++) {
    const t = f / FPS;
    await cdp.send('Runtime.evaluate', { expression: `window.__setTime(${t.toFixed(4)})` });
    const res = await cdp.send('Page.captureScreenshot', { format: 'png', omitBackground: true });
    const buf = Buffer.from(res.data, 'base64');
    fs.writeFileSync(path.join(framesDir, `frame_${String(f).padStart(4, '0')}.png`), buf);
    if (kfPngPath && f === kfIndex) {
      fs.writeFileSync(kfPngPath, buf);
    }
  }

  execFileSync(FFMPEG_BIN, [
    '-y', '-framerate', String(FPS),
    '-i', path.join(framesDir, 'frame_%04d.png'),
    '-c:v', 'prores_ks', '-profile:v', '4444', '-pix_fmt', 'yuva444p10le',
    '-alpha_bits', '16',
    outMovPath,
  ], { stdio: 'pipe' });

  fs.rmSync(framesDir, { recursive: true, force: true });
  fs.rmSync(htmlFile, { force: true });
}

async function main() {
  const port = 9300 + Math.floor(Math.random() * 450);
  const userDataDir = path.join(resolvedOut, `_browser_profile_${port}`);
  fs.mkdirSync(userDataDir, { recursive: true });
  const browser = spawn(BROWSER_BIN, [
    '--headless=new', '--disable-gpu', '--no-sandbox', '--hide-scrollbars',
    `--remote-debugging-port=${port}`, `--user-data-dir=${userDataDir}`,
    `--window-size=${WIDTH},${HEIGHT}`, 'about:blank',
  ], { stdio: 'ignore' });

  try {
    const wsUrl = await getWsUrl(port);
    const cdp = new CDPClient(wsUrl);
    await cdp.send('Page.enable');
    await cdp.send('Emulation.setDeviceMetricsOverride', {
      width: WIDTH, height: HEIGHT, deviceScaleFactor: 1, mobile: false,
    });
    await cdp.send('Emulation.setDefaultBackgroundColorOverride', {
      color: { r: 0, g: 0, b: 0, a: 0 },
    });

    if (perBeat) {
      const clips = [];
      for (let i = 0; i < plan.beats.length; i++) {
        const beat = plan.beats[i];
        const beatId = beat.id || `beat-${String(i + 1).padStart(2, '0')}`;
        const localBeat = { ...beat, start_s: 0.0 };
        const movPath = path.join(resolvedOut, `${beatId}_${beat.layout}.mov`);
        const kfPath = wantPreview ? path.join(resolvedOut, `${beatId}_${beat.layout}_kf.png`) : null;
        await renderClip(cdp, [localBeat], beat.duration_s, movPath, kfPath);
        clips.push({
          id: beatId,
          layout: beat.layout,
          path: movPath,
          start_s: beat.start_s,
          duration_s: beat.duration_s,
          subtitle_ref: beat.subtitle_ref || '',
          keyframe_png: kfPath,
        });
      }
      cdp.close();
      const manifestPath = path.join(resolvedOut, 'kinetic_manifest.json');
      const manifest = {
        schema_version: 3,
        accent_color: ACCENT,
        fps: FPS,
        width: WIDTH,
        height: HEIGHT,
        pixel_format: 'yuva444p10le',
        clips,
      };
      fs.writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + '\n', 'utf8');
      console.log('KINETIC_PER_BEAT_OK', manifestPath);
    } else {
      const durationS = Number(plan.duration_s || Math.max(...plan.beats.map((b) => b.start_s + b.duration_s)));
      const alphaMov = path.join(resolvedOut, 'kinetic_alpha_prores4444.mov');
      await renderClip(cdp, plan.beats, durationS, alphaMov, null);
      cdp.close();
      console.log('KINETIC_OK', alphaMov);
    }
  } finally {
    try { browser.kill('SIGKILL'); } catch {}
    fs.rmSync(userDataDir, { recursive: true, force: true });
  }
}

main().catch((err) => { console.error(err); process.exit(1); });
