#!/usr/bin/env node
/**
 * Render a 5-second 1080x1920 30fps Pure Kinetic Typography Demo:
 * 1) True transparent RGBA PNG sequence via headless Chrome CDP (omitBackground: true)
 * 2) Route B artifact: ProRes 4444 (.mov, yuva444p10le) transparent overlay video
 * 3) Visual review artifact: H.264 preview MP4 composited over a vertical studio backdrop
 *    with r5 bottom subtitle bar (y=1688px) + 3 keyframe PNG screenshots
 *
 * Usage:
 *   node render_alpha_demo.mjs <compiled_bundle.json> <output_dir> [font_path]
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

const [bundlePath, outDir, customFontPath] = process.argv.slice(2);
if (!bundlePath || !outDir) {
  console.error('Usage: node render_alpha_demo.mjs <compiled_bundle.json> <output_dir> [font_path]');
  process.exit(1);
}

const bundle = JSON.parse(fs.readFileSync(bundlePath, 'utf8'));
const resolvedOut = path.resolve(outDir);
const framesDir = path.join(resolvedOut, '_frames_alpha');
fs.mkdirSync(framesDir, { recursive: true });

const defaultFonts = [
  customFontPath,
  '/Users/huamingtan/Library/Fonts/SourceHanSerifCN-Heavy-4.otf',
  '/Users/huamingtan/Library/Fonts/SourceHanSansSC-Normal.otf',
  '/Users/huamingtan/Library/Fonts/HarmonyOS_Sans_SC_Regular.ttf',
].filter(Boolean);

const fontFile = defaultFonts.find((p) => fs.existsSync(p));
if (!fontFile) {
  throw new Error('未找到可用的中文字体文件（思源宋体/思源黑体/HarmonyOS Sans SC）');
}
const fontUrl = `file://${encodeURI(fontFile)}`;

const allLayers = bundle.shots.flatMap((s) => s.layers);

const html = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<style>
  @font-face {
    font-family: 'BundledKineticFont';
    src: url('${fontUrl}');
    font-weight: 100 900;
    font-style: normal;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: ${WIDTH}px;
    height: ${HEIGHT}px;
    overflow: hidden;
    background: transparent !important;
    font-family: 'BundledKineticFont', 'Songti SC', serif;
    -webkit-font-smoothing: antialiased;
  }
  #stage {
    position: relative;
    width: ${WIDTH}px;
    height: ${HEIGHT}px;
    background: transparent;
  }
  .layer {
    position: absolute;
    left: 0;
    width: ${WIDTH}px;
    text-align: center;
    white-space: nowrap;
    line-height: 1.15;
    letter-spacing: 0.04em;
    /* Crisp dark drop shadow matching r5 subtitle spec (zero box, zero card) */
    text-shadow:
      0 6px 14px rgba(0, 0, 0, 0.58),
      0 2px 4px rgba(0, 0, 0, 0.45);
    will-change: transform, opacity;
  }
</style>
</head>
<body>
<div id="stage"></div>
<script>
  const LAYERS = ${JSON.stringify(allLayers)};
  const stage = document.getElementById('stage');
  const nodes = LAYERS.map((layer) => {
    const el = document.createElement('div');
    el.className = 'layer';
    el.textContent = layer.text;
    el.style.top = Math.round(layer.y_px - layer.font_size_px * 0.55) + 'px';
    el.style.fontSize = layer.font_size_px + 'px';
    el.style.fontWeight = String(layer.font_weight);
    el.style.color = layer.color;
    el.style.opacity = '0';
    stage.appendChild(el);
    return { layer, el };
  });

  function easeOutCubic(t) {
    return 1 - Math.pow(1 - t, 3);
  }

  window.__setTime = function(t) {
    for (const { layer, el } of nodes) {
      const local = t - layer.start_s;
      const dur = layer.duration_s;
      if (local < 0 || local > dur) {
        el.style.opacity = '0';
        continue;
      }
      const enterDur = 0.36;
      const exitDur = 0.22;
      let alpha = 1.0;
      let dy = 0;
      let scale = 1.0;

      if (local < enterDur) {
        const p = easeOutCubic(local / enterDur);
        alpha = p;
        if (layer.enter_anim === 'fade_up_soft') {
          dy = (1 - p) * 26;
        } else if (layer.enter_anim === 'scale_pop_subtle') {
          scale = 0.92 + 0.08 * p;
        } else {
          dy = (1 - p) * 12;
        }
      } else if (local > dur - exitDur) {
        const p = Math.max(0, (dur - local) / exitDur);
        alpha = p;
        dy = -(1 - p) * 10;
      }
      el.style.opacity = (alpha * layer.opacity).toFixed(4);
      el.style.transform = 'translate3d(0,' + dy.toFixed(2) + 'px,0) scale(' + scale.toFixed(4) + ')';
    }
  };
  window.__setTime(0);
</script>
</body>
</html>`;

const htmlPath = path.join(resolvedOut, 'demo_alpha.html');
fs.writeFileSync(htmlPath, html, 'utf8');

// Also build a clean 1080x1920 vertical talking-head studio backdrop HTML
// (simulating real clinic/studio wall + doctor framing silhouette + bottom r5 subtitle bar)
const backdropHtml = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<style>
  @font-face {
    font-family: 'BundledKineticFont';
    src: url('${fontUrl}');
    font-weight: 100 900;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    width: ${WIDTH}px;
    height: ${HEIGHT}px;
    overflow: hidden;
    background: linear-gradient(165deg, #3c4a57 0%, #50606e 38%, #6d7b85 72%, #3a4650 100%);
    font-family: 'BundledKineticFont', 'Songti SC', serif;
    position: relative;
  }
  /* Subtle warm clinic depth light */
  .glow {
    position: absolute;
    inset: 0;
    background: radial-gradient(circle at 52% 24%, rgba(255, 245, 228, 0.22), transparent 56%);
  }
  /* Subtle silhouette guide for speaker head/shoulders (y=720..1920) to verify zero face occlusion */
  .speaker-head {
    position: absolute;
    left: 375px;
    top: 760px;
    width: 330px;
    height: 410px;
    border-radius: 50% 50% 46% 46%;
    background: linear-gradient(180deg, rgba(228, 198, 178, 0.34), rgba(196, 162, 142, 0.28));
    border: 2px dashed rgba(255, 255, 255, 0.16);
  }
  .speaker-body {
    position: absolute;
    left: 190px;
    top: 1185px;
    width: 700px;
    height: 750px;
    border-radius: 260px 260px 0 0;
    background: linear-gradient(180deg, rgba(242, 246, 250, 0.30), rgba(215, 224, 232, 0.22));
    border: 2px dashed rgba(255, 255, 255, 0.14);
  }
  .zone-label {
    position: absolute;
    left: 0;
    width: 1080px;
    text-align: center;
    font-family: system-ui, -apple-system, sans-serif;
    font-size: 24px;
    color: rgba(255, 255, 255, 0.32);
    letter-spacing: 0.08em;
  }
  .safe-line {
    position: absolute;
    left: 48px;
    right: 48px;
    top: 1420px;
    border-top: 2px dashed rgba(255, 215, 0, 0.25);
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
  <div class="zone-label" style="top: 940px;">[ 医生人物主体安全避让区 · 实拍叠层零遮挡 ]</div>
  <div class="safe-line"></div>
  <div class="zone-label" style="top: 1430px; font-size: 20px; color: rgba(255, 215, 0, 0.45);">排版安全区底边红线 y = 1420px</div>
  <div class="subtitle" id="sub">不是怀上了再补，而是孕前就要补</div>
</body>
</html>`;
const backdropHtmlPath = path.join(resolvedOut, '_backdrop.html');
fs.writeFileSync(backdropHtmlPath, backdropHtml, 'utf8');

async function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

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
  close() {
    this.ws.close();
  }
}

async function main() {
  const port = 9239;
  const userDataDir = path.join(resolvedOut, '_chrome_profile');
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
      width: WIDTH,
      height: HEIGHT,
      deviceScaleFactor: 1,
      mobile: false,
    });
    await cdp.send('Emulation.setDefaultBackgroundColorOverride', {
      color: { r: 0, g: 0, b: 0, a: 0 },
    });

    // 1. Render backdrop PNG (2 versions for shot 1 and shot 2 subtitles)
    const backdrop1Png = path.join(resolvedOut, '_backdrop_shot1.png');
    const backdrop2Png = path.join(resolvedOut, '_backdrop_shot2.png');
    await cdp.send('Page.navigate', { url: `file://${encodeURI(backdropHtmlPath)}` });
    await sleep(500);
    await cdp.send('Runtime.evaluate', { expression: 'document.fonts.ready', awaitPromise: true });
    let shot = await cdp.send('Page.captureScreenshot', { format: 'png' });
    fs.writeFileSync(backdrop1Png, Buffer.from(shot.data, 'base64'));

    await cdp.send('Runtime.evaluate', {
      expression: "document.getElementById('sub').textContent = '第二，普通叶酸即可，不是越贵越好';",
    });
    await sleep(80);
    shot = await cdp.send('Page.captureScreenshot', { format: 'png' });
    fs.writeFileSync(backdrop2Png, Buffer.from(shot.data, 'base64'));

    // 2. Render 150 true-transparent RGBA PNG frames of Pure Kinetic Typography
    await cdp.send('Page.navigate', { url: `file://${encodeURI(htmlPath)}` });
    await sleep(500);
    await cdp.send('Runtime.evaluate', { expression: 'document.fonts.ready', awaitPromise: true });

    for (let f = 0; f < TOTAL_FRAMES; f++) {
      const t = f / FPS;
      await cdp.send('Runtime.evaluate', { expression: `window.__setTime(${t.toFixed(4)})` });
      const res = await cdp.send('Page.captureScreenshot', {
        format: 'png',
        omitBackground: true,
      });
      const frameFile = path.join(framesDir, `frame_${String(f).padStart(4, '0')}.png`);
      fs.writeFileSync(frameFile, Buffer.from(res.data, 'base64'));
    }
    cdp.close();

    // 3. Encode Route B transparent ProRes 4444 (.mov with yuva444p10le alpha channel)
    const alphaMov = path.join(resolvedOut, 'demo_5s_alpha_prores4444.mov');
    execFileSync('ffmpeg', [
      '-y', '-framerate', String(FPS),
      '-i', path.join(framesDir, 'frame_%04d.png'),
      '-c:v', 'prores_ks', '-profile:v', '4444', '-pix_fmt', 'yuva444p10le',
      '-alpha_bits', '16',
      alphaMov,
    ], { stdio: 'inherit' });

    // 4. Encode visual preview MP4 (composited onto vertical studio backdrop + r5 subtitles)
    const previewMp4 = path.join(resolvedOut, 'demo_5s_preview_overlay.mp4');
    execFileSync('ffmpeg', [
      '-y',
      '-loop', '1', '-t', '2.5', '-i', backdrop1Png,
      '-loop', '1', '-t', '2.5', '-i', backdrop2Png,
      '-framerate', String(FPS), '-i', path.join(framesDir, 'frame_%04d.png'),
      '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[bg];[bg][2:v]overlay=0:0:shortest=1,format=yuv420p[v]',
      '-map', '[v]',
      '-c:v', 'libx264', '-crf', '18', '-r', String(FPS),
      previewMp4,
    ], { stdio: 'inherit' });

    // 5. Extract 3 keyframe PNG screenshots from preview MP4
    const keyframes = [
      ['0.9', 'keyframe_01_headline_0.9s.png'],
      ['3.0', 'keyframe_02_contrast_enter_3.0s.png'],
      ['4.2', 'keyframe_03_contrast_hold_4.2s.png'],
    ];
    for (const [ts, name] of keyframes) {
      execFileSync('ffmpeg', [
        '-y', '-ss', ts, '-i', previewMp4, '-frames:v', '1',
        path.join(resolvedOut, name),
      ], { stdio: 'inherit' });
    }

    // Clean up temporary frame directory & chrome profile
    fs.rmSync(framesDir, { recursive: true, force: true });
    fs.rmSync(userDataDir, { recursive: true, force: true });
    fs.rmSync(backdrop1Png, { force: true });
    fs.rmSync(backdrop2Png, { force: true });
    fs.rmSync(backdropHtmlPath, { force: true });

    console.log('DEMO_OK', JSON.stringify({ alphaMov, previewMp4, keyframes: keyframes.map((k) => k[1]) }));
  } finally {
    chrome.kill('SIGKILL');
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
