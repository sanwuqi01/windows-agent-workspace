#!/usr/bin/env node
/**
 * Parameterized Multi-Directional Pure Kinetic Typography Renderer (100% Transparent Background).
 *
 * Reads a declarative JSON plan (beats with 4-6 char spoken keywords + layout preset)
 * and renders deterministic, zero-background editorial typography with 4 distinct layouts
 * and 4 distinct motion mechanics (locked to #FFF589 + #FFFFFF + Source Han Serif Heavy/ExtraLight):
 *
 *   1) cross_overlap       - Giant depth word (scale-lock stamp) + cross-slicing phrase (center-out mask) + mixed-size punch
 *   2) staircase_stagger   - Right vertical edge tag + diagonal staircase + intra-phrase size pop + cinematic tracking collapse
 *   3) vertical_edge_split - Giant vertical left-edge hero (top-down mask) + typewriter-cursor horizontal reveal + subtle sub-note
 *   4) surround_scatter    - Full-width drift watermark + tilted upper-left punch + oversized stat + side vertical + lower-safe anchor
 *
 * Usage:
 *   node render_kinetic.mjs <plan.json> <output_dir> [--preview]
 */
import { execFileSync, spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const CHROME_BIN = process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const WIDTH = 1080;
const HEIGHT = 1920;

const args = process.argv.slice(2);
const wantPreview = args.includes('--preview');
const positional = args.filter((a) => !a.startsWith('--'));
const [planPath, outDir] = positional;

if (!planPath || !outDir) {
  console.error('Usage: node render_kinetic.mjs <plan.json> <output_dir> [--preview]');
  process.exit(1);
}

const plan = JSON.parse(fs.readFileSync(planPath, 'utf8'));
const FPS = Number(plan.fps || 30);
const ACCENT = String(plan.accent_color || '#FFF589');
const DURATION_S = Number(plan.duration_s || Math.max(...plan.beats.map((b) => b.start_s + b.duration_s)));
const TOTAL_FRAMES = Math.round(DURATION_S * FPS);

const resolvedOut = path.resolve(outDir);
const framesDir = path.join(resolvedOut, '_frames_kinetic_alpha');
fs.mkdirSync(framesDir, { recursive: true });

// Resolve bundled/local fonts (Source Han Serif Heavy + ExtraLight + Sans fallback)
const findFont = (candidates) => candidates.find((p) => p && fs.existsSync(p));
const fontHeavy = findFont([
  process.env.KINETIC_FONT_HEAVY,
  '/Users/huamingtan/Library/Fonts/SourceHanSerifCN-Heavy-4.otf',
  'C:/Users/Administrator/AppData/Local/Microsoft/Windows/Fonts/思源宋体 Bold.otf',
]);
const fontLight = findFont([
  process.env.KINETIC_FONT_LIGHT,
  '/Users/huamingtan/Library/Fonts/SourceHanSerifCN-ExtraLight-3.otf',
  fontHeavy,
]);
if (!fontHeavy) {
  throw new Error('未找到思源宋体字体文件，请通过 KINETIC_FONT_HEAVY 指定或安装思源宋体');
}

const fontHeavyUrl = `file://${encodeURI(fontHeavy)}`;
const fontLightUrl = `file://${encodeURI(fontLight)}`;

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

const beatsHtml = plan.beats.map((b, i) => buildBeatMarkup(b, i)).join('\n');

const html = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<style>
  @font-face {
    font-family: 'KineticSerif';
    src: url('${fontHeavyUrl}');
    font-weight: 700 900;
  }
  @font-face {
    font-family: 'KineticSerif';
    src: url('${fontLightUrl}');
    font-weight: 200 400;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: ${WIDTH}px;
    height: ${HEIGHT}px;
    overflow: hidden;
    background: transparent !important;
    font-family: 'KineticSerif', serif;
    -webkit-font-smoothing: antialiased;
  }
  #stage {
    position: relative;
    width: ${WIDTH}px;
    height: ${HEIGHT}px;
    background: transparent;
  }
  .beat {
    position: absolute;
    inset: 0;
    opacity: 0;
  }
  /* High-contrast crisp shadow (editorial, zero background card, zero muddy glow) */
  .sh-hard {
    text-shadow:
      0 6px 18px rgba(0, 0, 0, 0.65),
      0 2px 4px rgba(0, 0, 0, 0.55);
  }
  .sh-soft {
    text-shadow: 0 4px 12px rgba(0, 0, 0, 0.42);
  }

  /* ====== LAYOUT 1: cross_overlap (巨字叠压 + 中心横切 + 词内大字重击) ====== */
  .co-watermark {
    position: absolute;
    left: 64px;
    top: 200px;
    font-weight: 900;
    font-size: 270px;
    line-height: 0.95;
    color: rgba(255, 245, 137, 0.28);
    letter-spacing: 0.04em;
    transform-origin: left center;
  }
  .co-cross {
    position: absolute;
    left: 112px;
    top: 306px;
    font-weight: 900;
    font-size: 74px;
    line-height: 1.1;
    color: #FFFFFF;
    letter-spacing: 0.08em;
    font-style: italic;
  }
  .co-punch-wrap {
    position: absolute;
    right: 84px;
    top: 472px;
    display: flex;
    align-items: baseline;
    white-space: nowrap;
  }
  .co-punch-pre {
    font-weight: 400;
    font-size: 58px;
    color: #FFFFFF;
    letter-spacing: 0.06em;
  }
  .co-punch-hero {
    font-weight: 900;
    font-size: 142px;
    line-height: 0.92;
    color: ${ACCENT};
    margin-left: 8px;
  }

  /* ====== LAYOUT 2: staircase_stagger (右竖排 + 左上到右下阶梯 + 电影字距收拢) ====== */
  .ss-bgnum {
    position: absolute;
    left: 56px;
    top: 380px;
    font-weight: 900;
    font-size: 290px;
    line-height: 0.85;
    color: rgba(255, 255, 255, 0.14);
    font-style: italic;
  }
  .ss-vert {
    position: absolute;
    right: 76px;
    top: 220px;
    writing-mode: vertical-rl;
    font-weight: 300;
    font-size: 40px;
    color: ${ACCENT};
    letter-spacing: 0.36em;
  }
  .ss-step1 {
    position: absolute;
    left: 96px;
    top: 245px;
    display: flex;
    align-items: baseline;
    transform-origin: left center;
  }
  .ss-small {
    font-weight: 400;
    font-size: 56px;
    color: #FFFFFF;
    letter-spacing: 0.06em;
  }
  .ss-big {
    font-weight: 900;
    font-size: 136px;
    line-height: 0.95;
    color: ${ACCENT};
    margin-left: 10px;
    font-style: italic;
  }
  .ss-step2 {
    position: absolute;
    right: 148px;
    top: 495px;
    font-weight: 900;
    font-size: 72px;
    color: #FFFFFF;
    white-space: nowrap;
  }

  /* ====== LAYOUT 3: vertical_edge_split (左侧超大竖排 + 右侧打字机光标横切) ====== */
  .ve-left {
    position: absolute;
    left: 72px;
    top: 215px;
    writing-mode: vertical-rl;
    font-weight: 900;
    font-size: 132px;
    line-height: 1.0;
    color: ${ACCENT};
    letter-spacing: 0.10em;
  }
  .ve-right-box {
    position: absolute;
    left: 266px;
    top: 318px;
    width: 740px;
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 24px;
  }
  .ve-cursor-row {
    display: inline-flex;
    align-items: center;
    white-space: nowrap;
  }
  .ve-cursor-text {
    font-weight: 900;
    font-size: 86px;
    line-height: 1.1;
    color: #FFFFFF;
    letter-spacing: 0.05em;
  }
  .ve-cursor-bar {
    display: inline-block;
    width: 12px;
    height: 82px;
    background: ${ACCENT};
    margin-left: 10px;
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.5);
  }
  .ve-sub {
    font-weight: 300;
    font-size: 46px;
    color: rgba(255, 255, 255, 0.84);
    letter-spacing: 0.22em;
    padding-left: 4px;
  }

  /* ====== LAYOUT 4: surround_scatter (满幅水印 + 斜角重击 + 右侧大数字竖排 + 中下安全区收束) ====== */
  .sc-wm {
    position: absolute;
    left: 0;
    top: 215px;
    width: 1080px;
    text-align: center;
    font-weight: 900;
    font-size: 215px;
    line-height: 1;
    color: rgba(255, 255, 255, 0.13);
    letter-spacing: 0.08em;
    transform-origin: center center;
  }
  .sc-tilt {
    position: absolute;
    left: 86px;
    top: 240px;
    font-weight: 900;
    font-size: 98px;
    line-height: 1.05;
    color: ${ACCENT};
    letter-spacing: 0.04em;
    transform-origin: left center;
  }
  .sc-stat-wrap {
    position: absolute;
    right: 144px;
    top: 418px;
    display: flex;
    align-items: baseline;
    white-space: nowrap;
  }
  .sc-num {
    font-weight: 900;
    font-size: 176px;
    line-height: 0.88;
    color: ${ACCENT};
    letter-spacing: -0.03em;
  }
  .sc-unit {
    font-weight: 300;
    font-size: 56px;
    color: #FFFFFF;
    margin-left: 8px;
  }
  .sc-vert {
    position: absolute;
    right: 68px;
    top: 415px;
    writing-mode: vertical-rl;
    font-weight: 300;
    font-size: 36px;
    color: rgba(255, 255, 255, 0.85);
    letter-spacing: 0.28em;
  }
  /* Positioned strictly inside safe zone (bottom <= 1350px < 1420px) right above subtitles */
  .sc-lower {
    position: absolute;
    left: 0;
    top: 1245px;
    width: 1080px;
    text-align: center;
    font-weight: 900;
    font-size: 80px;
    line-height: 1.1;
    color: #FFFFFF;
    letter-spacing: 0.12em;
  }
</style>
</head>
<body>
<div id="stage">
${beatsHtml}
</div>

<script>
  const BEATS = ${JSON.stringify(plan.beats)};
  const clamp = (v, lo = 0, hi = 1) => Math.max(lo, Math.min(hi, v));
  const easeOutExpo = (t) => (t >= 1 ? 1 : 1 - Math.pow(2, -10 * t));
  const easeOutQuart = (t) => 1 - Math.pow(1 - t, 4);
  const easeInCubic = (t) => t * t * t;
  const $ = (id) => document.getElementById(id);

  function pExpo(local, start, dur) { return easeOutExpo(clamp((local - start) / dur)); }
  function pQuart(local, start, dur) { return easeOutQuart(clamp((local - start) / dur)); }

  window.__setTime = function(t) {
    BEATS.forEach((beat, idx) => {
      const id = 'beat_' + idx;
      const root = $(id);
      const local = t - beat.start_s;
      const dur = beat.duration_s;

      if (local < 0 || local > dur) {
        root.style.opacity = '0';
        return;
      }

      // Snappy editorial cut-out (last 0.14s)
      const exitP = local > dur - 0.14 ? 1 - easeInCubic(clamp((local - (dur - 0.14)) / 0.14)) : 1;
      root.style.opacity = exitP.toFixed(4);

      if (beat.layout === 'cross_overlap') {
        // Motion 1A: Giant background word stamps smoothly down from 1.18 -> 1.0
        const pWm = pQuart(local, 0.0, 0.42);
        const wm = $(id + '_wm');
        wm.style.opacity = clamp(pWm * 1.2).toFixed(3);
        wm.style.transform = 'scale(' + (1.18 - 0.18 * pWm).toFixed(4) + ')';

        // Motion 1B: Cross-slicing phrase reveals from CENTER OUTWARD via clip-path
        const pCr = pExpo(local, 0.12, 0.44);
        const sideClip = ((1 - pCr) * 50).toFixed(2);
        const cr = $(id + '_cross');
        cr.style.clipPath = 'inset(0% ' + sideClip + '% 0% ' + sideClip + '%)';
        cr.style.opacity = clamp(pCr * 1.5).toFixed(3);

        // Motion 1C: Lower-right mixed-size punch drops cleanly from top mask
        const pPu = pExpo(local, 0.34, 0.42);
        const pu = $(id + '_punch');
        pu.style.clipPath = 'inset(0% 0% ' + ((1 - pPu) * 100).toFixed(2) + '% 0%)';
        pu.style.transform = 'translate3d(0,' + (-(1 - pPu) * 32).toFixed(2) + 'px,0)';
        pu.style.opacity = clamp(pPu * 1.5).toFixed(3);
      }

      else if (beat.layout === 'staircase_stagger') {
        // Motion 2A: Background diagonal number glides up slowly
        const pBg = pQuart(local, 0.0, 0.55);
        const bg = $(id + '_bgnum');
        bg.style.opacity = pBg.toFixed(3);
        bg.style.transform = 'translate3d(' + (-(1 - pBg) * 28).toFixed(2) + 'px,' + ((1 - pBg) * 24).toFixed(2) + 'px,0)';

        // Motion 2B: Right vertical edge drops down via linear mask
        const pVt = pExpo(local, 0.08, 0.45);
        const vt = $(id + '_vert');
        vt.style.clipPath = 'inset(0% 0% ' + ((1 - pVt) * 100).toFixed(2) + '% 0%)';
        vt.style.opacity = clamp(pVt * 1.4).toFixed(3);

        // Motion 2C: Step 1 (mixed size + slight -3deg tilt) slices in from left
        const pS1 = pExpo(local, 0.04, 0.44);
        const s1 = $(id + '_s1');
        s1.style.clipPath = 'inset(0% ' + ((1 - pS1) * 100).toFixed(2) + '% 0% 0%)';
        s1.style.transform = 'rotate(-3deg) translate3d(' + (-(1 - pS1) * 46).toFixed(2) + 'px,0,0)';
        s1.style.opacity = clamp(pS1 * 1.4).toFixed(3);

        // Motion 2D: Step 2 uses CINEMATIC TRACKING COLLAPSE (0.36em -> 0.06em) + right slide
        const pS2 = pExpo(local, 0.30, 0.48);
        const s2 = $(id + '_s2');
        s2.style.letterSpacing = (0.36 - 0.30 * pS2).toFixed(3) + 'em';
        s2.style.transform = 'translate3d(' + ((1 - pS2) * 36).toFixed(2) + 'px,0,0)';
        s2.style.opacity = clamp(pS2 * 1.3).toFixed(3);
      }

      else if (beat.layout === 'vertical_edge_split') {
        // Motion 3A: Giant left-edge vertical hero wipes downward (top-to-bottom linear mask)
        const pL = pExpo(local, 0.0, 0.48);
        const l = $(id + '_left');
        l.style.clipPath = 'inset(0% 0% ' + ((1 - pL) * 100).toFixed(2) + '% 0%)';
        l.style.transform = 'translate3d(0,' + (-(1 - pL) * 28).toFixed(2) + 'px,0)';
        l.style.opacity = clamp(pL * 1.4).toFixed(3);

        // Motion 3B: Right phrase reveals with stepped typewriter-cursor mask (homage to ref01 frame 1)
        const txt = $(id + '_cur_txt');
        const bar = $(id + '_cur_bar');
        const pC = clamp((local - 0.18) / 0.42);
        const chars = beat.cursor_phrase.length;
        const shown = Math.max(0, Math.ceil(easeOutQuart(pC) * chars));
        const rightClip = (((chars - shown) / chars) * 100).toFixed(2);
        txt.style.clipPath = 'inset(0% ' + rightClip + '% 0% 0%)';
        txt.style.opacity = local >= 0.18 ? '1' : '0';
        // Cursor bar moves/blinks cleanly
        const blink = Math.floor(local * 6) % 2 === 0 ? 1 : 0.25;
        bar.style.opacity = local >= 0.18 ? (pC < 1 ? '1' : String(blink)) : '0';
        const approxOffset = -Math.round((chars - shown) * 88);
        bar.style.transform = 'translate3d(' + approxOffset + 'px,0,0)';

        // Motion 3C: Sub-note glides gently from bottom mask
        const pSub = pExpo(local, 0.50, 0.42);
        const sub = $(id + '_sub');
        sub.style.clipPath = 'inset(' + ((1 - pSub) * 100).toFixed(2) + '% 0% 0% 0%)';
        sub.style.transform = 'translate3d(0,' + ((1 - pSub) * 18).toFixed(2) + 'px,0)';
        sub.style.opacity = clamp(pSub * 1.3).toFixed(3);
      }

      else if (beat.layout === 'surround_scatter') {
        // Motion 4A: Full-width watermark slowly breathes forward (1.0 -> 1.07)
        const pDrift = clamp(local / dur);
        const wm = $(id + '_wm');
        wm.style.opacity = clamp(local / 0.25).toFixed(3);
        wm.style.transform = 'scale(' + (1.0 + 0.07 * pDrift).toFixed(4) + ')';

        // Motion 4B: Tilted upper-left punch stamps firmly (-4deg, scale 1.24 -> 1.0)
        const pTi = pExpo(local, 0.04, 0.36);
        const ti = $(id + '_tilt');
        ti.style.opacity = clamp(pTi * 1.5).toFixed(3);
        ti.style.transform = 'rotate(-4deg) scale(' + (1.24 - 0.24 * pTi).toFixed(4) + ')';

        // Motion 4C: Right oversized number slides upward from bottom mask
        const pSt = pExpo(local, 0.22, 0.42);
        const st = $(id + '_stat');
        st.style.clipPath = 'inset(' + ((1 - pSt) * 100).toFixed(2) + '% 0% 0% 0%)';
        st.style.transform = 'translate3d(0,' + ((1 - pSt) * 44).toFixed(2) + 'px,0)';
        st.style.opacity = clamp(pSt * 1.4).toFixed(3);

        // Motion 4D: Far-right vertical label wipes top-down
        const pVt = pExpo(local, 0.32, 0.40);
        const vt = $(id + '_vert');
        vt.style.clipPath = 'inset(0% 0% ' + ((1 - pVt) * 100).toFixed(2) + '% 0%)';
        vt.style.opacity = clamp(pVt * 1.3).toFixed(3);

        // Motion 4E: Lower safe-zone anchor opens from center outward
        const pLo = pExpo(local, 0.48, 0.40);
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

const htmlPath = path.join(resolvedOut, 'kinetic_alpha.html');
fs.writeFileSync(htmlPath, html, 'utf8');

const backdropHtml = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<style>
  @font-face {
    font-family: 'KineticSerif';
    src: url('${fontHeavyUrl}');
    font-weight: 700 900;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    width: ${WIDTH}px;
    height: ${HEIGHT}px;
    overflow: hidden;
    background: linear-gradient(168deg, #222a31 0%, #323e47 42%, #44505a 75%, #20282f 100%);
    font-family: 'KineticSerif', serif;
    position: relative;
  }
  .glow { position: absolute; inset: 0; background: radial-gradient(circle at 50% 24%, rgba(255, 245, 224, 0.14), transparent 56%); }
  .speaker-head {
    position: absolute; left: 375px; top: 760px; width: 330px; height: 410px;
    border-radius: 50% 50% 46% 46%;
    background: linear-gradient(180deg, rgba(226, 194, 174, 0.25), rgba(188, 154, 134, 0.18));
    border: 1.5px dashed rgba(255, 255, 255, 0.12);
  }
  .speaker-body {
    position: absolute; left: 190px; top: 1185px; width: 700px; height: 750px;
    border-radius: 260px 260px 0 0;
    background: linear-gradient(180deg, rgba(242, 246, 250, 0.20), rgba(215, 224, 232, 0.14));
    border: 1.5px dashed rgba(255, 255, 255, 0.10);
  }
  .zone-label {
    position: absolute; left: 0; width: 1080px; text-align: center;
    font-family: system-ui, -apple-system, sans-serif; font-size: 21px;
    color: rgba(255, 255, 255, 0.25); letter-spacing: 0.08em;
  }
  .safe-line { position: absolute; left: 56px; right: 56px; top: 1420px; border-top: 1.5px dashed rgba(255, 245, 137, 0.22); }
  .subtitle {
    position: absolute; left: 40px; right: 40px; top: 1656px; text-align: center;
    font-size: 52px; font-weight: 700; color: #FFFFFF;
    text-shadow: 0 5px 10px rgba(0, 0, 0, 0.58);
  }
</style>
</head>
<body>
  <div class="glow"></div>
  <div class="speaker-head"></div>
  <div class="speaker-body"></div>
  <div class="zone-label" style="top: 945px;">[ 医生面部安全避让区 · 透明叠层零遮挡 ]</div>
  <div class="safe-line"></div>
  <div class="zone-label" style="top: 1430px; font-size: 18px; color: rgba(255, 245, 137, 0.38);">安全区底边红线 y = 1420px</div>
  <div class="subtitle" id="sub"></div>
</body>
</html>`;
const backdropHtmlPath = path.join(resolvedOut, '_v3_backdrop.html');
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
  const port = 9247;
  const userDataDir = path.join(resolvedOut, '_chrome_v3');
  fs.mkdirSync(userDataDir, { recursive: true });
  const chrome = spawn(CHROME_BIN, [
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

    const bgFiles = [];
    if (wantPreview) {
      await cdp.send('Page.navigate', { url: `file://${encodeURI(backdropHtmlPath)}` });
      await sleep(400);
      await cdp.send('Runtime.evaluate', { expression: 'document.fonts.ready', awaitPromise: true });
      for (let i = 0; i < plan.beats.length; i++) {
        const b = plan.beats[i];
        await cdp.send('Runtime.evaluate', {
          expression: `document.getElementById('sub').textContent = ${JSON.stringify(b.subtitle_ref || '')};`,
        });
        await sleep(60);
        const cap = await cdp.send('Page.captureScreenshot', { format: 'png' });
        const bgFile = path.join(resolvedOut, `_bg_${i}.png`);
        fs.writeFileSync(bgFile, Buffer.from(cap.data, 'base64'));
        bgFiles.push({ file: bgFile, dur: b.duration_s });
      }
    }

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

    // 1. Always output true-alpha ProRes 4444 .mov (100% transparent background)
    const alphaMov = path.join(resolvedOut, 'kinetic_alpha_prores4444.mov');
    execFileSync('ffmpeg', [
      '-y', '-framerate', String(FPS),
      '-i', path.join(framesDir, 'frame_%04d.png'),
      '-c:v', 'prores_ks', '-profile:v', '4444', '-pix_fmt', 'yuva444p10le',
      '-alpha_bits', '16',
      alphaMov,
    ], { stdio: 'inherit' });

    let previewMp4 = null;
    const keyframes = [];
    if (wantPreview) {
      previewMp4 = path.join(resolvedOut, 'kinetic_preview_overlay.mp4');
      const ffArgs = ['-y'];
      const concatInputs = [];
      bgFiles.forEach((bg, i) => {
        ffArgs.push('-loop', '1', '-t', String(bg.dur), '-i', bg.file);
        concatInputs.push(`[${i}:v]`);
      });
      ffArgs.push('-framerate', String(FPS), '-i', path.join(framesDir, 'frame_%04d.png'));
      const alphaIdx = bgFiles.length;
      const filter = `${concatInputs.join('')}concat=n=${bgFiles.length}:v=1:a=0[bg];[bg][${alphaIdx}:v]overlay=0:0:shortest=1,format=yuv420p[v]`;
      ffArgs.push('-filter_complex', filter, '-map', '[v]', '-c:v', 'libx264', '-crf', '18', '-r', String(FPS), previewMp4);
      execFileSync('ffmpeg', ffArgs, { stdio: 'inherit' });

      // Extract 1 hero keyframe per beat (at start_s + 0.95s)
      for (let i = 0; i < plan.beats.length; i++) {
        const b = plan.beats[i];
        const ts = (b.start_s + Math.min(0.95, b.duration_s * 0.65)).toFixed(2);
        const kfName = `v3_kf0${i + 1}_${b.layout}_${ts}s.png`;
        execFileSync('ffmpeg', [
          '-y', '-ss', ts, '-i', previewMp4, '-frames:v', '1',
          path.join(resolvedOut, kfName),
        ], { stdio: 'inherit' });
        keyframes.push(kfName);
      }
    }

    fs.rmSync(framesDir, { recursive: true, force: true });
    fs.rmSync(userDataDir, { recursive: true, force: true });
    bgFiles.forEach((bg) => fs.rmSync(bg.file, { force: true }));
    fs.rmSync(backdropHtmlPath, { force: true });

    console.log('V3_KINETIC_OK', JSON.stringify({ alphaMov, previewMp4, keyframes }));
  } finally {
    chrome.kill('SIGKILL');
  }
}

main().catch((err) => { console.error(err); process.exit(1); });
