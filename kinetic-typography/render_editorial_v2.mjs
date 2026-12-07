#!/usr/bin/env node
/**
 * Render v2 Editorial Pure Kinetic Typography (100% Transparent Background):
 * - Accent color: #FFF589 (editorial warm cream-gold) + #FFFFFF (pure white)
 * - Zero background, zero cards, zero boxes, zero stickers
 * - Asymmetric editorial typography (Heavy + ExtraLight Source Han Serif contrast)
 * - Linear Mask Keyframe Reveal (clip-path inset with smooth Expo deceleration)
 *
 * Outputs:
 * 1) demo_v2_editorial_alpha_prores4444.mov (1080x1920, 30fps, yuva444p10le true alpha)
 * 2) demo_v2_editorial_preview.mp4 (composited on vertical studio framing guide for review)
 * 3) 3 keyframe PNG screenshots
 */
import { execFileSync, spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const CHROME_BIN = process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const WIDTH = 1080;
const HEIGHT = 1920;
const FPS = 30;
const DURATION_S = 5.0;
const TOTAL_FRAMES = Math.round(DURATION_S * FPS);

const outDir = process.argv[2];
if (!outDir) {
  console.error('Usage: node render_editorial_v2.mjs <output_dir>');
  process.exit(1);
}
const resolvedOut = path.resolve(outDir);
const framesDir = path.join(resolvedOut, '_frames_v2_alpha');
fs.mkdirSync(framesDir, { recursive: true });

const fontHeavy = '/Users/huamingtan/Library/Fonts/SourceHanSerifCN-Heavy-4.otf';
const fontLight = '/Users/huamingtan/Library/Fonts/SourceHanSerifCN-ExtraLight-3.otf';
const fontSans = '/Users/huamingtan/Library/Fonts/SourceHanSansSC-Normal.otf';
for (const f of [fontHeavy, fontLight]) {
  if (!fs.existsSync(f)) throw new Error(`缺少必需字体文件: ${f}`);
}

const fontHeavyUrl = `file://${encodeURI(fontHeavy)}`;
const fontLightUrl = `file://${encodeURI(fontLight)}`;
const fontSansUrl = fs.existsSync(fontSans) ? `file://${encodeURI(fontSans)}` : fontLightUrl;

// 100% transparent background pure-typography HTML driven by deterministic __setTime(t)
const html = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<style>
  @font-face {
    font-family: 'EditorialSerif';
    src: url('${fontHeavyUrl}');
    font-weight: 700 900;
  }
  @font-face {
    font-family: 'EditorialSerif';
    src: url('${fontLightUrl}');
    font-weight: 200 400;
  }
  @font-face {
    font-family: 'EditorialSans';
    src: url('${fontSansUrl}');
    font-weight: 400;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: ${WIDTH}px;
    height: ${HEIGHT}px;
    overflow: hidden;
    background: transparent !important;
    -webkit-font-smoothing: antialiased;
  }
  #stage {
    position: relative;
    width: ${WIDTH}px;
    height: ${HEIGHT}px;
    background: transparent;
  }
  .shot {
    position: absolute;
    inset: 0;
    opacity: 0;
  }
  /* Crisp restrained shadow for legibility over any talking-head footage (zero box) */
  .sh {
    text-shadow:
      0 6px 18px rgba(0, 0, 0, 0.52),
      0 2px 5px rgba(0, 0, 0, 0.42);
  }
  .sh-soft {
    text-shadow: 0 4px 14px rgba(0, 0, 0, 0.36);
  }

  /* ===== SHOT 1 (0.00s - 2.45s): Asymmetric Editorial Number + Mask Reveal ===== */
  .s1-watermark {
    position: absolute;
    left: 72px;
    top: 175px;
    font-family: 'EditorialSerif', serif;
    font-weight: 900;
    font-size: 210px;
    line-height: 1;
    color: rgba(255, 255, 255, 0.13);
    letter-spacing: 0.08em;
    pointer-events: none;
  }
  .s1-grid {
    position: absolute;
    left: 92px;
    top: 255px;
    width: 896px;
    display: flex;
    align-items: center;
    gap: 36px;
  }
  .s1-num-wrap {
    display: flex;
    align-items: baseline;
    flex-shrink: 0;
  }
  .s1-num {
    font-family: 'EditorialSerif', serif;
    font-weight: 900;
    font-size: 216px;
    line-height: 0.88;
    color: #FFF589;
    letter-spacing: -0.04em;
  }
  .s1-unit {
    font-family: 'EditorialSerif', serif;
    font-weight: 300;
    font-size: 46px;
    color: #FFFFFF;
    margin-left: 8px;
    letter-spacing: 0.12em;
  }
  .s1-divider {
    width: 2px;
    height: 158px;
    background: linear-gradient(180deg, rgba(255, 245, 137, 0.1), rgba(255, 245, 137, 0.92), rgba(255, 245, 137, 0.1));
    flex-shrink: 0;
    transform-origin: center top;
  }
  .s1-copy {
    display: flex;
    flex-direction: column;
    gap: 18px;
  }
  .s1-headline {
    font-family: 'EditorialSerif', serif;
    font-weight: 900;
    font-size: 84px;
    line-height: 1.08;
    color: #FFF589;
    letter-spacing: 0.05em;
  }
  .s1-subline {
    font-family: 'EditorialSerif', serif;
    font-weight: 300;
    font-size: 42px;
    line-height: 1.2;
    color: #FFFFFF;
    letter-spacing: 0.24em;
  }

  /* ===== SHOT 2 (2.55s - 5.00s): Vertical + Horizontal Editorial Contrast ===== */
  .s2-wrap {
    position: absolute;
    left: 96px;
    top: 230px;
    width: 888px;
  }
  .s2-vertical {
    position: absolute;
    right: 0;
    top: 12px;
    writing-mode: vertical-rl;
    font-family: 'EditorialSerif', serif;
    font-weight: 300;
    font-size: 36px;
    color: rgba(255, 245, 137, 0.78);
    letter-spacing: 0.38em;
  }
  .s2-primary-row {
    display: flex;
    align-items: baseline;
    gap: 26px;
  }
  .s2-primary {
    font-family: 'EditorialSerif', serif;
    font-weight: 900;
    font-size: 108px;
    line-height: 1.08;
    color: #FFF589;
    letter-spacing: 0.05em;
  }
  .s2-primary-note {
    font-family: 'EditorialSerif', serif;
    font-weight: 300;
    font-size: 40px;
    color: #FFFFFF;
    letter-spacing: 0.16em;
  }
  .s2-rule {
    margin: 28px 0 26px 0;
    width: 680px;
    height: 1.5px;
    background: linear-gradient(90deg, rgba(255, 245, 137, 0.9), rgba(255, 245, 137, 0.12));
    transform-origin: left center;
  }
  .s2-secondary-row {
    display: flex;
    align-items: baseline;
    gap: 28px;
  }
  .s2-secondary {
    font-family: 'EditorialSerif', serif;
    font-weight: 300;
    font-size: 56px;
    line-height: 1.15;
    color: rgba(255, 255, 255, 0.66);
    letter-spacing: 0.08em;
  }
  .s2-secondary-note {
    font-family: 'EditorialSerif', serif;
    font-weight: 300;
    font-size: 36px;
    color: rgba(255, 255, 255, 0.48);
    letter-spacing: 0.14em;
  }
</style>
</head>
<body>
<div id="stage">
  <!-- SHOT 1: 0.00s - 2.45s (10 chars <= 16) -->
  <div class="shot" id="shot1">
    <div class="s1-watermark" id="s1_wm">01</div>
    <div class="s1-grid">
      <div class="s1-num-wrap" id="s1_num">
        <span class="s1-num sh">3</span>
        <span class="s1-unit sh-soft">个月</span>
      </div>
      <div class="s1-divider" id="s1_div"></div>
      <div class="s1-copy">
        <div class="s1-headline sh" id="s1_head">孕前就要补</div>
        <div class="s1-subline sh-soft" id="s1_sub">提前开始</div>
      </div>
    </div>
  </div>

  <!-- SHOT 2: 2.55s - 5.00s (16 chars <= 16) -->
  <div class="shot" id="shot2">
    <div class="s2-wrap">
      <div class="s2-vertical sh-soft" id="s2_vert">选型建议</div>
      <div class="s2-primary-row">
        <div class="s2-primary sh" id="s2_p">普通叶酸</div>
        <div class="s2-primary-note sh-soft" id="s2_pn">多数适用</div>
      </div>
      <div class="s2-rule" id="s2_rule"></div>
      <div class="s2-secondary-row" id="s2_sec">
        <div class="s2-secondary sh-soft">活性叶酸</div>
        <div class="s2-secondary-note sh-soft">代谢障碍</div>
      </div>
    </div>
  </div>
</div>

<script>
  const clamp = (v, lo = 0, hi = 1) => Math.max(lo, Math.min(hi, v));
  const easeOutExpo = (t) => (t >= 1 ? 1 : 1 - Math.pow(2, -10 * t));
  const easeInCubic = (t) => t * t * t;

  function progress(local, start, dur) {
    return easeOutExpo(clamp((local - start) / dur));
  }

  // Linear mask reveal helpers (true clip-path keyframe interpolation)
  function maskFromBottom(el, p, slidePx = 38) {
    const topClip = ((1 - p) * 100).toFixed(2);
    const ty = ((1 - p) * slidePx).toFixed(2);
    el.style.clipPath = 'inset(' + topClip + '% 0% 0% 0%)';
    el.style.transform = 'translate3d(0,' + ty + 'px,0)';
    el.style.opacity = clamp(p * 1.4).toFixed(3);
  }
  function maskFromLeft(el, p, slidePx = 28) {
    const rightClip = ((1 - p) * 100).toFixed(2);
    const tx = (-(1 - p) * slidePx).toFixed(2);
    el.style.clipPath = 'inset(0% ' + rightClip + '% 0% 0%)';
    el.style.transform = 'translate3d(' + tx + 'px,0,0)';
    el.style.opacity = clamp(p * 1.4).toFixed(3);
  }
  function maskFromTop(el, p, slidePx = 26) {
    const bottomClip = ((1 - p) * 100).toFixed(2);
    const ty = (-(1 - p) * slidePx).toFixed(2);
    el.style.clipPath = 'inset(0% 0% ' + bottomClip + '% 0%)';
    el.style.transform = 'translate3d(0,' + ty + 'px,0)';
    el.style.opacity = clamp(p * 1.4).toFixed(3);
  }

  const $ = (id) => document.getElementById(id);

  window.__setTime = function(t) {
    // ---- SHOT 1: 0.00s - 2.45s ----
    const s1 = $('shot1');
    if (t >= 0 && t <= 2.45) {
      const exitP = t > 2.15 ? 1 - easeInCubic(clamp((t - 2.15) / 0.30)) : 1;
      s1.style.opacity = exitP.toFixed(4);
      s1.style.clipPath = t > 2.15 ? 'inset(0% 0% ' + ((1 - exitP) * 100).toFixed(1) + '% 0%)' : 'none';

      const pWm = progress(t, 0.0, 0.55);
      $('s1_wm').style.opacity = (pWm * 0.95).toFixed(3);
      $('s1_wm').style.transform = 'translate3d(0,' + ((1 - pWm) * 20).toFixed(2) + 'px,0)';

      maskFromBottom($('s1_num'), progress(t, 0.05, 0.52), 42);
      const pDiv = progress(t, 0.16, 0.40);
      $('s1_div').style.transform = 'scaleY(' + pDiv.toFixed(4) + ')';
      $('s1_div').style.opacity = pDiv.toFixed(3);

      maskFromLeft($('s1_head'), progress(t, 0.22, 0.50), 30);
      maskFromTop($('s1_sub'), progress(t, 0.40, 0.48), 20);
    } else {
      s1.style.opacity = '0';
    }

    // ---- SHOT 2: 2.55s - 5.00s ----
    const s2 = $('shot2');
    if (t >= 2.55 && t <= 5.00) {
      const local = t - 2.55;
      const exitP = local > 2.15 ? 1 - easeInCubic(clamp((local - 2.15) / 0.30)) : 1;
      s2.style.opacity = exitP.toFixed(4);

      maskFromBottom($('s2_p'), progress(local, 0.02, 0.50), 40);
      maskFromLeft($('s2_pn'), progress(local, 0.18, 0.46), 22);

      const pRule = progress(local, 0.24, 0.44);
      $('s2_rule').style.transform = 'scaleX(' + pRule.toFixed(4) + ')';
      $('s2_rule').style.opacity = pRule.toFixed(3);

      maskFromTop($('s2_sec'), progress(local, 0.46, 0.52), 26);
      maskFromTop($('s2_vert'), progress(local, 0.34, 0.54), 24);
    } else {
      s2.style.opacity = '0';
    }
  };
  window.__setTime(0);
</script>
</body>
</html>`;

const htmlPath = path.join(resolvedOut, 'demo_v2_editorial_alpha.html');
fs.writeFileSync(htmlPath, html, 'utf8');

// Studio framing preview backdrop (dark warm-neutral clinic lighting so #FFF589 & transparent depth shine)
const backdropHtml = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<style>
  @font-face {
    font-family: 'EditorialSerif';
    src: url('${fontHeavyUrl}');
    font-weight: 700 900;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    width: ${WIDTH}px;
    height: ${HEIGHT}px;
    overflow: hidden;
    background: linear-gradient(168deg, #273038 0%, #37434d 42%, #4a5761 75%, #262f37 100%);
    font-family: 'EditorialSerif', serif;
    position: relative;
  }
  .glow {
    position: absolute;
    inset: 0;
    background: radial-gradient(circle at 50% 22%, rgba(255, 245, 224, 0.16), transparent 55%);
  }
  .speaker-head {
    position: absolute;
    left: 375px;
    top: 760px;
    width: 330px;
    height: 410px;
    border-radius: 50% 50% 46% 46%;
    background: linear-gradient(180deg, rgba(226, 194, 174, 0.28), rgba(188, 154, 134, 0.22));
    border: 1.5px dashed rgba(255, 255, 255, 0.14);
  }
  .speaker-body {
    position: absolute;
    left: 190px;
    top: 1185px;
    width: 700px;
    height: 750px;
    border-radius: 260px 260px 0 0;
    background: linear-gradient(180deg, rgba(242, 246, 250, 0.22), rgba(215, 224, 232, 0.16));
    border: 1.5px dashed rgba(255, 255, 255, 0.12);
  }
  .zone-label {
    position: absolute;
    left: 0;
    width: 1080px;
    text-align: center;
    font-family: system-ui, -apple-system, sans-serif;
    font-size: 22px;
    color: rgba(255, 255, 255, 0.28);
    letter-spacing: 0.08em;
  }
  .safe-line {
    position: absolute;
    left: 56px;
    right: 56px;
    top: 1420px;
    border-top: 1.5px dashed rgba(255, 245, 137, 0.24);
  }
  .subtitle {
    position: absolute;
    left: 0;
    top: 1656px;
    width: 1080px;
    text-align: center;
    font-size: 56px;
    font-weight: 700;
    color: #FFFFFF;
    text-shadow: 0 5px 10px rgba(0, 0, 0, 0.55);
  }
</style>
</head>
<body>
  <div class="glow"></div>
  <div class="speaker-head"></div>
  <div class="speaker-body"></div>
  <div class="zone-label" style="top: 945px;">[ 医生人物主体安全避让区 · 透明叠层零遮挡 ]</div>
  <div class="safe-line"></div>
  <div class="zone-label" style="top: 1430px; font-size: 19px; color: rgba(255, 245, 137, 0.42);">安全区底边红线 y = 1420px</div>
  <div class="subtitle" id="sub">不是怀上了再补，而是孕前就要补</div>
</body>
</html>`;
const backdropHtmlPath = path.join(resolvedOut, '_v2_backdrop.html');
fs.writeFileSync(backdropHtmlPath, backdropHtml, 'utf8');

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function getWsUrl(port) {
  for (let i = 0; i < 40; i++) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/json/list`);
      const list = await res.json();
      const page = list.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
      if (page) return page.webSocketDebuggerUrl;
    } catch {}
    await sleep(150);
  }
  throw new Error('Chrome CDP failed to start');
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

async function main() {
  const port = 9243;
  const userDataDir = path.join(resolvedOut, '_chrome_v2');
  fs.mkdirSync(userDataDir, { recursive: true });
  const chrome = spawn(CHROME_BIN, [
    '--headless=new',
    '--disable-gpu',
    '--no-sandbox',
    '--hide-scrollbars',
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${userDataDir}`,
    `--window-size=${WIDTH},${HEIGHT}`,
    'about:blank',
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

    const bg1 = path.join(resolvedOut, '_v2_bg1.png');
    const bg2 = path.join(resolvedOut, '_v2_bg2.png');
    await cdp.send('Page.navigate', { url: `file://${encodeURI(backdropHtmlPath)}` });
    await sleep(450);
    await cdp.send('Runtime.evaluate', { expression: 'document.fonts.ready', awaitPromise: true });
    let cap = await cdp.send('Page.captureScreenshot', { format: 'png' });
    fs.writeFileSync(bg1, Buffer.from(cap.data, 'base64'));
    await cdp.send('Runtime.evaluate', {
      expression: "document.getElementById('sub').textContent = '第二，普通叶酸即可，不是越贵越好';",
    });
    await sleep(80);
    cap = await cdp.send('Page.captureScreenshot', { format: 'png' });
    fs.writeFileSync(bg2, Buffer.from(cap.data, 'base64'));

    await cdp.send('Page.navigate', { url: `file://${encodeURI(htmlPath)}` });
    await sleep(450);
    await cdp.send('Runtime.evaluate', { expression: 'document.fonts.ready', awaitPromise: true });

    for (let f = 0; f < TOTAL_FRAMES; f++) {
      const t = f / FPS;
      await cdp.send('Runtime.evaluate', { expression: `window.__setTime(${t.toFixed(4)})` });
      const res = await cdp.send('Page.captureScreenshot', { format: 'png', omitBackground: true });
      fs.writeFileSync(path.join(framesDir, `frame_${String(f).padStart(4, '0')}.png`), Buffer.from(res.data, 'base64'));
    }
    cdp.close();

    const alphaMov = path.join(resolvedOut, 'demo_v2_editorial_alpha_prores4444.mov');
    execFileSync('ffmpeg', [
      '-y', '-framerate', String(FPS),
      '-i', path.join(framesDir, 'frame_%04d.png'),
      '-c:v', 'prores_ks', '-profile:v', '4444', '-pix_fmt', 'yuva444p10le',
      '-alpha_bits', '16',
      alphaMov,
    ], { stdio: 'inherit' });

    const previewMp4 = path.join(resolvedOut, 'demo_v2_editorial_preview.mp4');
    execFileSync('ffmpeg', [
      '-y',
      '-loop', '1', '-t', '2.5', '-i', bg1,
      '-loop', '1', '-t', '2.5', '-i', bg2,
      '-framerate', String(FPS), '-i', path.join(framesDir, 'frame_%04d.png'),
      '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[bg];[bg][2:v]overlay=0:0:shortest=1,format=yuv420p[v]',
      '-map', '[v]',
      '-c:v', 'libx264', '-crf', '18', '-r', String(FPS),
      previewMp4,
    ], { stdio: 'inherit' });

    const keyframes = [
      ['0.35', 'v2_kf01_mask_reveal_0.35s.png'],
      ['1.10', 'v2_kf02_editorial_hold_1.10s.png'],
      ['3.80', 'v2_kf03_contrast_hold_3.80s.png'],
    ];
    for (const [ts, name] of keyframes) {
      execFileSync('ffmpeg', [
        '-y', '-ss', ts, '-i', previewMp4, '-frames:v', '1',
        path.join(resolvedOut, name),
      ], { stdio: 'inherit' });
    }

    fs.rmSync(framesDir, { recursive: true, force: true });
    fs.rmSync(userDataDir, { recursive: true, force: true });
    fs.rmSync(bg1, { force: true });
    fs.rmSync(bg2, { force: true });
    fs.rmSync(backdropHtmlPath, { force: true });

    console.log('V2_DEMO_OK', JSON.stringify({ alphaMov, previewMp4, keyframes: keyframes.map((k) => k[1]) }));
  } finally {
    chrome.kill('SIGKILL');
  }
}

main().catch((err) => { console.error(err); process.exit(1); });
