#!/usr/bin/env node
/**
 * Cross-platform (macOS + Win 11) Multi-Directional Pure Kinetic Typography Renderer (v6).
 * Default output: Lossless Transparent QuickTime PNG MOV (`-c:v png -pix_fmt rgba`).
 *   - 100% native RGBA Straight-Alpha frames (identical decode semantics to transparent PNGs in Jianying Win/Mac)
 *   - Zero ProRes 4444 alpha-premultiply bloat (no solid yellow blobs, no muddy dark halos, no proxy blur)
 *   - Drop straight onto Jianying timeline in Normal blend mode (no manual Screen mode required)
 *   - Optional `--black-mp4` outputs lightweight black-BG H.264 MP4 for Screen blend; `--prores-mov` outputs ProRes 4444.
 *
 * Usage:
 *   node render_kinetic.mjs <plan.json> <output_dir> [--per-beat] [--preview] [--black-mp4] [--prores-mov]
 */
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { pathToFileURL } from 'node:url';

const WIDTH = 1080;
const HEIGHT = 1920;

const args = process.argv.slice(2);
const dependenciesOnly = args.length === 1 && args[0] === '--dependencies';
let wantPreview = false;
let perBeat = false;
let blackMp4Mode = false;
let wantProresMov = false;
let requestedWorkers = null;
let beatCachePath = null;
const positional = [];

for (let i = 0; i < args.length; i++) {
  const arg = args[i];
  if (arg === '--preview') wantPreview = true;
  else if (arg === '--per-beat') perBeat = true;
  else if (arg === '--black-mp4') blackMp4Mode = true;
  else if (arg === '--prores-mov') wantProresMov = true;
  else if (arg === '--beat-cache') {
    beatCachePath = args[++i];
    if (!beatCachePath || beatCachePath.startsWith('--')) {
      console.error('--beat-cache requires a cache index path');
      process.exit(1);
    }
  }
  else if (arg === '--workers') {
    const val = args[++i];
    if (!val || !/^\d+$/.test(val) || Number(val) < 1) {
      console.error(`Invalid --workers value: ${val}`);
      process.exit(1);
    }
    requestedWorkers = Number(val);
  } else if (arg.startsWith('--workers=')) {
    const val = arg.slice('--workers='.length);
    if (!/^\d+$/.test(val) || Number(val) < 1) {
      console.error(`Invalid --workers value: ${val}`);
      process.exit(1);
    }
    requestedWorkers = Number(val);
  } else if (!arg.startsWith('--')) {
    positional.push(arg);
  }
}

const proresMovMode = !blackMp4Mode && wantProresMov;
const alphaMovMode = !blackMp4Mode;
const [planPath, outDir] = positional;

if (!dependenciesOnly && (!planPath || !outDir)) {
  console.error('Usage: node render_kinetic.mjs <plan.json> <output_dir> [--per-beat] [--workers N] [--preview] [--black-mp4] [--prores-mov]');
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

const FFMPEG_BIN = findFfmpegBinary();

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

if (dependenciesOnly) {
  console.log(JSON.stringify({
    files: { browser: findBrowserBinary(), ffmpeg: FFMPEG_BIN, font_heavy: fontHeavy, font_light: fontLight },
    settings: { node: process.version },
  }));
  process.exit(0);
}

const plan = JSON.parse(fs.readFileSync(planPath, 'utf8').replace(/^\uFEFF/, ''));
const beatCache = beatCachePath ? JSON.parse(fs.readFileSync(beatCachePath, 'utf8')) : null;
if (beatCachePath && (!perBeat || !beatCache || !/^[a-f0-9]{64}$/.test(beatCache.scope) || !beatCache.entries)) {
  throw new Error('--beat-cache requires --per-beat and a valid cache index');
}
const FPS = Number(plan.fps || 30);
const ACCENT = String(plan.accent_color || '#FFF589');
// Pace multiplier: default 1.0 = editorial_slow (0.85s-1.18s entrance); >1 even slower
const PACE = Number(plan.pace_multiplier || 1.0);
const resolvedOut = path.resolve(outDir);
fs.mkdirSync(resolvedOut, { recursive: true });

const fontHeavyUrl = pathToFileURL(fontHeavy).href;
const fontLightUrl = pathToFileURL(fontLight).href;

// 10 distinct per-segment animations -> mapped to high-end SFX cues
const ANIM_TO_SFX = {
  scale_stamp_slow: 'low_thud',
  mask_center_out: 'paper_reveal',
  mask_bottom_rise: 'paper_reveal',
  mask_top_drop: 'subtle_click',
  mask_left_wipe: 'paper_reveal',
  mask_right_wipe: 'whoosh_soft',
  tracking_collapse: 'whoosh_soft',
  blur_focus_in: 'shimmer_accent',
  typewriter_cursor: 'subtle_click',
  diagonal_skew_glide: 'whoosh_soft',
};

// Rotated motion choreographies so even beats sharing a spatial layout get DIFFERENT per-segment animations!
const MOTION_PROFILES = {
  cross_overlap: [
    { wm: 'scale_stamp_slow', cross: 'mask_center_out', punch: 'mask_bottom_rise' },
    { wm: 'blur_focus_in', cross: 'diagonal_skew_glide', punch: 'scale_stamp_slow' },
  ],
  staircase_stagger: [
    { bgnum: 'blur_focus_in', vert: 'mask_top_drop', s1: 'mask_left_wipe', s2: 'tracking_collapse' },
    { bgnum: 'scale_stamp_slow', vert: 'mask_bottom_rise', s1: 'diagonal_skew_glide', s2: 'mask_right_wipe' },
  ],
  vertical_edge_split: [
    { left: 'mask_top_drop', cur: 'typewriter_cursor', sub: 'mask_bottom_rise' },
    { left: 'blur_focus_in', cur: 'mask_left_wipe', sub: 'tracking_collapse' },
  ],
  surround_scatter: [
    { wm: 'blur_focus_in', tilt: 'scale_stamp_slow', stat: 'mask_bottom_rise', vert: 'mask_top_drop', lower: 'mask_center_out' },
    { wm: 'mask_center_out', tilt: 'diagonal_skew_glide', stat: 'blur_focus_in', vert: 'mask_bottom_rise', lower: 'tracking_collapse' },
  ],
};

function computeBeatSchedule(beat, variantIdx) {
  const dur = Number(beat.duration_s);
  const profiles = MOTION_PROFILES[beat.layout];
  if (!profiles) throw new Error(`未知版式: ${beat.layout}`);
  const profile = beat.anim_overrides
    ? { ...profiles[variantIdx % profiles.length], ...beat.anim_overrides }
    : profiles[variantIdx % profiles.length];

  // Crisp, speech-synced editorial stagger: all segments unfold within ~0.75s so text hits the exact spoken cue
  const span = Math.min(dur * 0.28, 0.75 * PACE);
  const enter = (base) => Number(Math.min(dur * 0.35, base * PACE).toFixed(3));
  const at = (ratio) => Number((span * ratio).toFixed(3));

  if (beat.layout === 'cross_overlap') {
    return [
      { key: 'wm', anim: profile.wm, delay: at(0.0), enter_dur: enter(0.42), sfx: true },
      { key: 'cross', anim: profile.cross, delay: at(0.32), enter_dur: enter(0.45), sfx: true },
      { key: 'punch', anim: profile.punch, delay: at(0.72), enter_dur: enter(0.42), sfx: true },
    ];
  }
  if (beat.layout === 'staircase_stagger') {
    return [
      { key: 'bgnum', anim: profile.bgnum, delay: at(0.0), enter_dur: enter(0.44), sfx: false },
      { key: 's1', anim: profile.s1, delay: at(0.18), enter_dur: enter(0.42), sfx: true },
      { key: 'vert', anim: profile.vert, delay: at(0.50), enter_dur: enter(0.40), sfx: false },
      { key: 's2', anim: profile.s2, delay: at(0.78), enter_dur: enter(0.46), sfx: true },
    ];
  }
  if (beat.layout === 'vertical_edge_split') {
    return [
      { key: 'left', anim: profile.left, delay: at(0.0), enter_dur: enter(0.44), sfx: true },
      { key: 'cur', anim: profile.cur, delay: at(0.35), enter_dur: enter(0.50), sfx: true },
      { key: 'sub', anim: profile.sub, delay: at(0.75), enter_dur: enter(0.42), sfx: false },
    ];
  }
  if (beat.layout === 'surround_scatter') {
    return [
      { key: 'wm', anim: profile.wm, delay: at(0.0), enter_dur: enter(0.45), sfx: false },
      { key: 'tilt', anim: profile.tilt, delay: at(0.16), enter_dur: enter(0.40), sfx: true },
      { key: 'stat', anim: profile.stat, delay: at(0.44), enter_dur: enter(0.42), sfx: true },
      { key: 'vert', anim: profile.vert, delay: at(0.66), enter_dur: enter(0.40), sfx: false },
      { key: 'lower', anim: profile.lower, delay: at(0.88), enter_dur: enter(0.44), sfx: true },
    ];
  }
  return [];
}

function esc(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function buildBeatMarkup(beat, idx) {
  const id = `beat_${idx}`;
  if (beat.layout === 'cross_overlap') {
    return `
    <div class="beat" id="${id}">
      <div class="co-watermark safe-box" id="${id}_wm">${esc(beat.watermark)}</div>
      <div class="co-cross sh-hard safe-box" id="${id}_cross">${esc(beat.cross_phrase)}</div>
      <div class="co-punch-wrap safe-box" id="${id}_punch">
        <span class="co-punch-pre sh-hard">${esc(beat.punch_prefix)}</span><span class="co-punch-hero sh-hard">${esc(beat.punch_hero)}</span>
      </div>
    </div>`;
  }
  if (beat.layout === 'staircase_stagger') {
    return `
    <div class="beat" id="${id}">
      <div class="ss-bgnum safe-box" id="${id}_bgnum">${esc(beat.bg_num)}</div>
      <div class="ss-vert sh-soft safe-box" id="${id}_vert">${esc(beat.edge_vertical)}</div>
      <div class="ss-step1 safe-box" id="${id}_s1">
        <span class="ss-small sh-hard">${esc(beat.step1_small)}</span><span class="ss-big sh-hard">${esc(beat.step1_big)}</span>
      </div>
      <div class="ss-step2 sh-hard safe-box" id="${id}_s2">${esc(beat.step2_track)}</div>
    </div>`;
  }
  if (beat.layout === 'vertical_edge_split') {
    return `
    <div class="beat" id="${id}">
      <div class="ve-left sh-hard safe-box" id="${id}_left">${esc(beat.left_vertical_hero)}</div>
      <div class="ve-right-box">
        <div class="ve-cursor-row safe-box" id="${id}_cur">
          <span class="ve-cursor-text sh-hard" id="${id}_cur_txt">${esc(beat.cursor_phrase)}</span><span class="ve-cursor-bar" id="${id}_cur_bar"></span>
        </div>
        <div class="ve-sub sh-soft safe-box" id="${id}_sub">${esc(beat.sub_note)}</div>
      </div>
    </div>`;
  }
  if (beat.layout === 'surround_scatter') {
    return `
    <div class="beat" id="${id}">
      <div class="sc-wm safe-box" id="${id}_wm">${esc(beat.bg_watermark)}</div>
      <div class="sc-tilt sh-hard safe-box" id="${id}_tilt">${esc(beat.tilt_punch)}</div>
      <div class="sc-stat-wrap safe-box" id="${id}_stat">
        <span class="sc-num sh-hard">${esc(beat.stat_num)}</span><span class="sc-unit sh-soft">${esc(beat.stat_unit)}</span>
      </div>
      <div class="sc-vert sh-soft safe-box" id="${id}_vert">${esc(beat.side_vertical)}</div>
      <div class="sc-lower sh-hard safe-box" id="${id}_lower">${esc(beat.lower_punch)}</div>
    </div>`;
  }
  throw new Error(`未知版式: ${beat.layout}`);
}

function buildHtml(beatsWithSchedule) {
  const beatsHtml = beatsWithSchedule.map((b, i) => buildBeatMarkup(b, i)).join('\n');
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
    background: ${alphaMovMode ? 'transparent' : '#000000'} !important;
    font-family: 'KineticSerif', serif;
    -webkit-font-smoothing: antialiased;
  }
  #stage { position: relative; width: ${WIDTH}px; height: ${HEIGHT}px; background: ${alphaMovMode ? 'transparent' : '#000000'}; }
  .beat { position: absolute; inset: 0; opacity: 0; }
  .sh-hard { text-shadow: ${alphaMovMode ? '0 2px 6px rgba(0, 0, 0, 0.45)' : 'none'}; }
  .sh-soft { text-shadow: ${alphaMovMode ? '0 2px 4px rgba(0, 0, 0, 0.32)' : 'none'}; }
  /* Generous safe padding box prevents clip-path from EVER slicing descenders (g/μ/y), italic overhang, or drop shadows */
  .safe-box { padding: 28px 52px 40px 28px; margin: -28px -52px -40px -28px; overflow: visible; }

  /* LAYOUT 1: cross_overlap — Clean crisp translucent watermark with ZERO blur halo or dark bleed */
  .co-watermark { position: absolute; left: 64px; top: 195px; font-weight: 900; font-size: 260px; line-height: 1.25; color: rgba(255, 245, 137, 0.32); text-shadow: none; letter-spacing: 0.04em; white-space: nowrap; transform-origin: left center; }
  .co-cross { position: absolute; left: 108px; top: 312px; font-weight: 900; font-size: 74px; line-height: 1.32; color: #FFFFFF; letter-spacing: 0.08em; font-style: italic; white-space: nowrap; }
  .co-punch-wrap { position: absolute; right: 78px; top: 472px; display: flex; align-items: baseline; white-space: nowrap; transform-origin: right center; }
  .co-punch-pre { font-weight: 600; font-size: 56px; line-height: 1.32; color: #FFFFFF; letter-spacing: 0.06em; }
  .co-punch-hero { font-weight: 900; font-size: 138px; line-height: 1.28; color: ${ACCENT}; margin-left: 8px; }

  /* LAYOUT 2: staircase_stagger */
  .ss-bgnum { position: absolute; left: 56px; top: 365px; font-weight: 900; font-size: 270px; line-height: 1.22; color: rgba(255, 255, 255, 0.24); text-shadow: none; font-style: italic; white-space: nowrap; transform-origin: left center; }
  .ss-vert { position: absolute; right: 64px; top: 215px; writing-mode: vertical-rl; font-weight: 300; font-size: 40px; line-height: 1.3; color: ${ACCENT}; letter-spacing: 0.34em; }
  .ss-step1 { position: absolute; left: 82px; top: 235px; display: flex; align-items: baseline; white-space: nowrap; transform-origin: left center; }
  .ss-small { font-weight: 400; font-size: 52px; line-height: 1.32; color: #FFFFFF; letter-spacing: 0.06em; }
  .ss-big { font-weight: 900; font-size: 126px; line-height: 1.32; color: ${ACCENT}; margin-left: 12px; font-style: italic; }
  .ss-step2 { position: absolute; right: 148px; top: 495px; font-weight: 900; font-size: 70px; line-height: 1.32; color: #FFFFFF; white-space: nowrap; }

  /* LAYOUT 3: vertical_edge_split */
  .ve-left { position: absolute; left: 68px; top: 210px; writing-mode: vertical-rl; font-weight: 900; font-size: 126px; line-height: 1.25; color: ${ACCENT}; letter-spacing: 0.10em; transform-origin: center top; }
  .ve-right-box { position: absolute; left: 262px; top: 315px; width: 750px; display: flex; flex-direction: column; align-items: flex-start; gap: 22px; }
  .ve-cursor-row { display: inline-flex; align-items: center; white-space: nowrap; }
  .ve-cursor-text { font-weight: 900; font-size: 82px; line-height: 1.32; color: #FFFFFF; letter-spacing: 0.05em; }
  .ve-cursor-bar { display: inline-block; width: 12px; height: 80px; background: ${ACCENT}; margin-left: 10px; box-shadow: ${alphaMovMode ? '0 2px 6px rgba(0, 0, 0, 0.35)' : 'none'}; }
  .ve-sub { font-weight: 300; font-size: 44px; line-height: 1.32; color: rgba(255, 255, 255, 0.84); letter-spacing: 0.22em; padding-left: 4px; white-space: nowrap; }

  /* LAYOUT 4: surround_scatter */
  .sc-wm { position: absolute; left: 0; top: 205px; width: 1080px; text-align: center; font-weight: 900; font-size: 205px; line-height: 1.25; color: rgba(255, 255, 255, 0.24); text-shadow: none; letter-spacing: 0.08em; white-space: nowrap; transform-origin: center center; }
  .sc-tilt { position: absolute; left: 82px; top: 235px; font-weight: 900; font-size: 94px; line-height: 1.32; color: ${ACCENT}; letter-spacing: 0.04em; transform-origin: left center; white-space: nowrap; }
  .sc-stat-wrap { position: absolute; right: 144px; top: 412px; display: flex; align-items: baseline; white-space: nowrap; transform-origin: right center; }
  .sc-num { font-weight: 900; font-size: 168px; line-height: 1.28; color: ${ACCENT}; letter-spacing: -0.03em; }
  .sc-unit { font-weight: 300; font-size: 54px; line-height: 1.32; color: #FFFFFF; margin-left: 8px; }
  .sc-vert { position: absolute; right: 64px; top: 412px; writing-mode: vertical-rl; font-weight: 300; font-size: 36px; line-height: 1.3; color: rgba(255, 255, 255, 0.85); letter-spacing: 0.28em; }
  .sc-lower { position: absolute; left: 0; top: 1235px; width: 1080px; text-align: center; font-weight: 900; font-size: 76px; line-height: 1.32; color: #FFFFFF; letter-spacing: 0.12em; white-space: nowrap; }
</style>
</head>
<body>
<div id="stage">
${beatsHtml}
</div>
<script>
  const BEATS = ${JSON.stringify(beatsWithSchedule)};
  const clamp = (v, lo = 0, hi = 1) => Math.max(lo, Math.min(hi, v));
  const easeOutCubic = (t) => 1 - Math.pow(1 - t, 3);
  const easeOutQuart = (t) => 1 - Math.pow(1 - t, 4);
  const easeOutQuint = (t) => 1 - Math.pow(1 - t, 5);
  const easeInCubic = (t) => t * t * t;
  const $ = (id) => document.getElementById(id);

  function applySegmentAnim(el, anim, local, delay, enterDur, baseRotateDeg, extraCtx) {
    const raw = clamp((local - delay) / Math.max(0.05, enterDur));
    const rot = baseRotateDeg ? ('rotate(' + baseRotateDeg + 'deg) ') : '';

    // Hide cleanly before segment delay starts
    if (local < delay) {
      el.style.opacity = '0';
      el.style.filter = 'none';
      return;
    }

    el.style.filter = 'none';
    el.style.clipPath = 'none';

    if (anim === 'mask_center_out') {
      const p = easeOutQuart(raw);
      const side = ((1 - p) * 50).toFixed(2);
      el.style.clipPath = raw >= 0.999 ? 'none' : ('inset(0% ' + side + '% 0% ' + side + '%)');
      el.style.transform = rot + 'translate3d(0,0,0)';
      el.style.opacity = clamp(p * 1.45).toFixed(3);
    } else if (anim === 'mask_bottom_rise') {
      const p = easeOutCubic(raw);
      el.style.clipPath = raw >= 0.999 ? 'none' : ('inset(' + ((1 - p) * 100).toFixed(2) + '% 0% 0% 0%)');
      el.style.transform = rot + 'translate3d(0,' + ((1 - p) * 44).toFixed(2) + 'px,0)';
      el.style.opacity = clamp(p * 1.4).toFixed(3);
    } else if (anim === 'mask_top_drop') {
      const p = easeOutCubic(raw);
      el.style.clipPath = raw >= 0.999 ? 'none' : ('inset(0% 0% ' + ((1 - p) * 100).toFixed(2) + '% 0%)');
      el.style.transform = rot + 'translate3d(0,' + (-(1 - p) * 34).toFixed(2) + 'px,0)';
      el.style.opacity = clamp(p * 1.4).toFixed(3);
    } else if (anim === 'mask_left_wipe') {
      const p = easeOutQuart(raw);
      el.style.clipPath = raw >= 0.999 ? 'none' : ('inset(0% ' + ((1 - p) * 100).toFixed(2) + '% 0% 0%)');
      el.style.transform = rot + 'translate3d(' + (-(1 - p) * 40).toFixed(2) + 'px,0,0)';
      el.style.opacity = clamp(p * 1.4).toFixed(3);
    } else if (anim === 'mask_right_wipe') {
      const p = easeOutQuart(raw);
      el.style.clipPath = raw >= 0.999 ? 'none' : ('inset(0% 0% 0% ' + ((1 - p) * 100).toFixed(2) + '%)');
      el.style.transform = rot + 'translate3d(' + ((1 - p) * 40).toFixed(2) + 'px,0,0)';
      el.style.opacity = clamp(p * 1.4).toFixed(3);
    } else if (anim === 'scale_stamp_slow') {
      const p = easeOutQuint(raw);
      const sc = (1.22 - 0.22 * p).toFixed(4);
      el.style.transform = rot + 'scale(' + sc + ')';
      el.style.opacity = clamp(p * 1.35).toFixed(3);
    } else if (anim === 'tracking_collapse') {
      const p = easeOutQuart(raw);
      el.style.letterSpacing = (0.44 - 0.36 * p).toFixed(3) + 'em';
      el.style.transform = rot + 'translate3d(' + ((1 - p) * 24).toFixed(2) + 'px,0,0)';
      el.style.opacity = clamp(p * 1.25).toFixed(3);
    } else if (anim === 'blur_focus_in') {
      const p = easeOutCubic(raw);
      const blurPx = ((1 - p) * 16).toFixed(2);
      const sc = (1.06 - 0.06 * p).toFixed(4);
      el.style.filter = blurPx > 0.1 ? ('blur(' + blurPx + 'px)') : 'none';
      el.style.transform = rot + 'scale(' + sc + ')';
      el.style.opacity = clamp(p * 1.15).toFixed(3);
    } else if (anim === 'diagonal_skew_glide') {
      const p = easeOutQuart(raw);
      const skew = (-(1 - p) * 9).toFixed(2);
      const tx = (-(1 - p) * 52).toFixed(2);
      el.style.clipPath = raw >= 0.999 ? 'none' : ('inset(0% ' + ((1 - p) * 100).toFixed(2) + '% 0% 0%)');
      el.style.transform = rot + 'skewX(' + skew + 'deg) translate3d(' + tx + 'px,0,0)';
      el.style.opacity = clamp(p * 1.4).toFixed(3);
    } else if (anim === 'typewriter_cursor' && extraCtx && extraCtx.txt && extraCtx.bar) {
      el.style.opacity = '1';
      const p = easeOutCubic(raw);
      const chars = Math.max(1, (extraCtx.phrase || '').length);
      const shown = Math.max(1, Math.ceil(p * chars));
      const rightClip = (((chars - shown) / chars) * 100).toFixed(2);
      extraCtx.txt.style.clipPath = raw >= 0.999 ? 'none' : ('inset(0% ' + rightClip + '% 0% 0%)');
      extraCtx.txt.style.opacity = '1';
      const blink = Math.floor(local * 4.5) % 2 === 0 ? 1 : 0.25;
      extraCtx.bar.style.opacity = raw < 1 ? '1' : String(blink);
      const stepPx = Math.round(parseFloat(getComputedStyle(extraCtx.txt).fontSize) * 1.05);
      extraCtx.bar.style.transform = 'translate3d(' + (-Math.round((chars - shown) * stepPx)) + 'px,0,0)';
    } else {
      const p = easeOutCubic(raw);
      el.style.transform = rot + 'translate3d(0,0,0)';
      el.style.opacity = p.toFixed(3);
    }
  }

  // Deterministic auto-fit guard: measures real rendered glyph widths after fonts load and shrinks
  // any wide phrase so ZERO characters ever clip against screen margins or adjacent vertical columns.
  window.__autoFit = function() {
    function fitWidth(el, maxW) {
      if (!el) return;
      const targets = el.children.length > 0 ? Array.from(el.children) : [el];
      for (let step = 0; step < 12; step++) {
        const w = el.scrollWidth - 80; // subtract horizontal safe-box padding (52 + 28)
        if (w <= maxW) break;
        const ratio = Math.max(0.75, (maxW / w) * 0.96);
        for (const t of targets) {
          const cur = parseFloat(getComputedStyle(t).fontSize);
          if (cur > 24) t.style.fontSize = Math.floor(cur * ratio) + 'px';
        }
      }
    }
    BEATS.forEach((beat, idx) => {
      const id = 'beat_' + idx;
      if (beat.layout === 'cross_overlap') {
        fitWidth($(id + '_wm'), 940);
        fitWidth($(id + '_cross'), 890);
        fitWidth($(id + '_punch'), 900);
      } else if (beat.layout === 'staircase_stagger') {
        fitWidth($(id + '_bgnum'), 920);
        fitWidth($(id + '_s1'), 760); // Leave >=140px clean clearance before right vertical edge!
        fitWidth($(id + '_s2'), 740);
      } else if (beat.layout === 'vertical_edge_split') {
        fitWidth($(id + '_cur'), 720);
        fitWidth($(id + '_sub'), 720);
      } else if (beat.layout === 'surround_scatter') {
        fitWidth($(id + '_wm'), 960);
        fitWidth($(id + '_tilt'), 880);
        fitWidth($(id + '_stat'), 760);
        fitWidth($(id + '_lower'), 940);
      }
    });
  };

  window.__setTimeAndKey = function(t) {
    const parts = [];
    BEATS.forEach((beat, idx) => {
      const id = 'beat_' + idx;
      const root = $(id);
      const local = t - beat.start_s;
      const dur = beat.duration_s;
      if (local < 0 || local > dur) { root.style.opacity = '0'; return; }

      // Smooth 0.34s editorial fade-out at end of beat
      const exitDur = Math.min(0.34, dur * 0.14);
      const exitP = local > dur - exitDur ? 1 - easeInCubic(clamp((local - (dur - exitDur)) / exitDur)) : 1;
      const rootOp = exitP.toFixed(4);
      root.style.opacity = rootOp;
      parts.push(idx + ':' + rootOp);

      for (const seg of beat._schedule) {
        const el = $(id + '_' + seg.key);
        if (!el) continue;
        const baseRot = (beat.layout === 'staircase_stagger' && seg.key === 's1') ? -3
                      : (beat.layout === 'surround_scatter' && seg.key === 'tilt') ? -4 : 0;
        const extra = (seg.key === 'cur')
          ? { txt: $(id + '_cur_txt'), bar: $(id + '_cur_bar'), phrase: beat.cursor_phrase }
          : null;
        if (seg.key === 'cur' && seg.anim !== 'typewriter_cursor' && extra && extra.bar) {
          extra.bar.style.opacity = '0';
          extra.txt.style.clipPath = 'none';
        }
        applySegmentAnim(el, seg.anim, local, seg.delay, seg.enter_dur, baseRot, extra);
        parts.push(
          seg.key + '=' + el.style.opacity + '|' + el.style.transform + '|' +
          el.style.clipPath + '|' + el.style.filter + '|' + el.style.letterSpacing +
          (extra ? ('|' + extra.txt.style.clipPath + '|' + extra.bar.style.opacity + '|' + extra.bar.style.transform) : '')
        );
      }
    });
    return parts.length ? parts.join(';') : 'idle';
  };
  window.__setTime = function(t) { window.__setTimeAndKey(t); };
  window.__setTime(0);
</script>
</body>
</html>`;
}

async function getWsUrl(userDataDir, signal) {
  const portFile = path.join(userDataDir, 'DevToolsActivePort');
  for (let i = 0; i < 60; i++) {
    signal.throwIfAborted();
    try {
      const port = fs.readFileSync(portFile, 'utf8').split('\n', 1)[0].trim();
      if (/^\d+$/.test(port) && Number(port) > 0 && Number(port) <= 65535) {
        const address = `127.0.0.1:${port}`;
        const res = await fetch(`http://${address}/json/list`, {
          signal: AbortSignal.any([signal, AbortSignal.timeout(500)]),
        });
        const list = await res.json();
        const page = list.find((t) => t.type === 'page' &&
          t.webSocketDebuggerUrl?.startsWith(`ws://${address}/devtools/page/`));
        if (page) return page.webSocketDebuggerUrl;
      }
    } catch {}
    await sleep(150, undefined, { signal });
  }
  throw new Error(`Browser CDP failed to start for ${userDataDir}`);
}

class CDPClient {
  constructor(wsUrl, signal) {
    this.ws = new WebSocket(wsUrl);
    this.signal = signal;
    this.id = 0;
    this.pending = new Map();
    this.ready = new Promise((resolve, reject) => {
      const fail = (error) => {
        reject(error);
        for (const request of this.pending.values()) request.reject(error);
        this.pending.clear();
      };
      this.ws.addEventListener('open', resolve, { once: true });
      this.ws.addEventListener('error', () => fail(new Error('Browser CDP connection failed')));
      this.ws.addEventListener('close', () => fail(new Error('Browser CDP connection closed')));
      signal.addEventListener('abort', () => fail(signal.reason), { once: true });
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
  async send(method, params = {}, requestSignal) {
    this.signal.throwIfAborted();
    await this.ready;
    this.signal.throwIfAborted();
    requestSignal?.throwIfAborted();
    if (this.ws.readyState !== WebSocket.OPEN) throw new Error('Browser CDP connection closed');
    const id = ++this.id;
    const abortRequest = () => {
      this.pending.get(id)?.reject(requestSignal.reason);
    };
    requestSignal?.addEventListener('abort', abortRequest, { once: true });
    try {
      return await new Promise((resolve, reject) => {
        this.pending.set(id, { resolve, reject });
        this.ws.send(JSON.stringify({ id, method, params }));
      });
    } finally {
      requestSignal?.removeEventListener('abort', abortRequest);
      this.pending.delete(id);
    }
  }
  requestBrowserClose() {
    if (this.ws.readyState !== WebSocket.OPEN) return false;
    this.ws.send(JSON.stringify({ id: ++this.id, method: 'Browser.close' }));
    return true;
  }
  close() { this.ws.close(); }
}

async function removeTempDir(dirPath) {
  await fs.promises.rm(dirPath, { recursive: true, force: true, maxRetries: 8, retryDelay: 125 });
}

async function renderClip(cdp, signal, beatsWithSchedule, durationS, outMovPath, kfPngPath) {
  signal.throwIfAborted();
  const staging = fs.mkdtempSync(path.join(resolvedOut, '_render_tmp_'));
  const htmlFile = path.join(staging, 'render.html');
  const stagedClip = path.join(staging, `clip${path.extname(outMovPath)}`);
  const stagedPreview = path.join(staging, 'preview.png');

  try {
    fs.writeFileSync(htmlFile, buildHtml(beatsWithSchedule), 'utf8');
    await cdp.send('Page.navigate', { url: pathToFileURL(htmlFile).href });
    await sleep(350, undefined, { signal });
    await cdp.send('Runtime.evaluate', { expression: 'document.fonts.ready', awaitPromise: true });
    await cdp.send('Runtime.evaluate', { expression: 'window.__autoFit()' });

    // Ceiling frame count avoids 3-7ms short-clip micro-speedup in Jianying
    const totalFrames = Math.max(1, Math.ceil(durationS * FPS));
    const kfIndex = Math.min(totalFrames - 1, Math.round(Math.min(durationS * 0.72, durationS - 0.5) * FPS));

    // Emit standard Straight Alpha frames directly so Jianying's export encoder
    // does not double-premultiply semi-transparent watermarks/edges into muddy dark tones.
    const outputArgs = blackMp4Mode
      ? [
          '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '18', '-preset', 'veryfast',
          '-color_range', 'tv', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709',
          '-movflags', '+faststart',
          stagedClip,
        ]
      : proresMovMode
        ? [
            '-c:v', 'prores_ks', '-profile:v', '4444', '-vendor', 'apl0',
            '-pix_fmt', 'yuva444p10le', '-alpha_bits', '16', '-qscale:v', '4',
            '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709',
            stagedClip,
          ]
        : [
            '-c:v', 'png', '-compression_level', '1', '-pix_fmt', 'rgba',
            '-movflags', '+faststart',
            stagedClip,
          ];
    const proc = spawn(FFMPEG_BIN, [
      '-y', '-framerate', String(FPS), '-f', 'image2pipe', '-vcodec', 'png', '-i', 'pipe:0',
      ...outputArgs,
    ], { stdio: ['pipe', 'ignore', 'pipe'], signal, killSignal: 'SIGKILL' });
    const pipe = new AbortController();
    let encoderError;
    let stderr = '';
    proc.stderr.setEncoding('utf8');
    proc.stderr.on('data', chunk => { stderr = (stderr + chunk).slice(-8192); });
    const abortPipe = error => {
      encoderError ??= error;
      pipe.abort(error);
    };
    proc.on('error', abortPipe);
    proc.stdin.on('error', abortPipe);
    proc.stdin.once('close', () => pipe.abort(new Error('FFmpeg closed its input')));
    const closed = new Promise(resolve => {
      proc.once('close', (code, signal) => {
        pipe.abort(new Error('FFmpeg closed its input'));
        resolve(code ?? signal);
      });
    });

    try {
      let prevStateKey = null;
      let prevBuf = null;
      for (let f = 0; f < totalFrames; f++) {
        const t = f / FPS;
        const evalRes = await cdp.send('Runtime.evaluate', {
          expression: `window.__setTimeAndKey(${t.toFixed(4)})`,
          returnByValue: true,
        }, pipe.signal);
        const stateKey = evalRes?.result?.value ?? null;
        if (stateKey === null || stateKey !== prevStateKey || prevBuf === null) {
          const res = await cdp.send('Page.captureScreenshot', {
            format: 'png', omitBackground: alphaMovMode, optimizeForSpeed: true,
          }, pipe.signal);
          prevBuf = Buffer.from(res.data, 'base64');
          prevStateKey = stateKey;
        }
        if (kfPngPath && f === kfIndex) {
          fs.writeFileSync(stagedPreview, prevBuf);
        }
        pipe.signal.throwIfAborted();
        if (!proc.stdin.write(prevBuf)) {
          await once(proc.stdin, 'drain', { signal: pipe.signal });
        }
      }
      proc.stdin.end();
      const status = await closed;
      signal.throwIfAborted();
      if (status !== 0 || encoderError) {
        throw new Error(`FFmpeg failed (${encoderError?.message ?? status})\n${stderr.trim()}`);
      }
    } catch (error) {
      const pipeFailed = pipe.signal.aborted && (error === pipe.signal.reason || error.code === 'ABORT_ERR');
      proc.stdin.destroy();
      if (proc.pid && proc.exitCode === null && proc.signalCode === null) {
        proc.kill('SIGKILL');
      }
      const status = await closed;
      signal.throwIfAborted();
      if (pipeFailed) {
        throw new Error(`FFmpeg closed its input early (${encoderError?.message ?? status})\n${stderr.trim()}`, { cause: error });
      }
      throw error;
    }
    fs.renameSync(stagedClip, outMovPath);
    if (kfPngPath && fs.existsSync(stagedPreview)) fs.renameSync(stagedPreview, kfPngPath);
  } finally {
    await removeTempDir(staging);
  }
}

async function withBrowserWorker(workerIdx, batch, fn) {
  batch.signal.throwIfAborted();
  const binary = findBrowserBinary();
  const userDataDir = fs.mkdtempSync(path.join(resolvedOut, `_browser_profile_w${workerIdx}_`));
  const lifetime = new AbortController();
  const signal = AbortSignal.any([batch.signal, lifetime.signal]);
  let browser;
  let closed;
  let cdp = null;
  try {
    browser = spawn(binary, [
      '--headless=new', '--disable-gpu', '--no-sandbox', '--hide-scrollbars',
      '--remote-debugging-port=0', `--user-data-dir=${userDataDir}`,
      `--window-size=${WIDTH},${HEIGHT}`, 'about:blank',
    ], { stdio: 'ignore' });
    browser.on('error', error => lifetime.abort(error));
    closed = new Promise(resolve => {
      browser.once('close', (code, reason) => {
        lifetime.abort(new Error(`Browser exited (${code ?? reason})`));
        resolve();
      });
    });
    const wsUrl = await getWsUrl(userDataDir, signal);
    signal.throwIfAborted();
    cdp = new CDPClient(wsUrl, signal);
    await cdp.send('Page.enable');
    await cdp.send('Emulation.setDeviceMetricsOverride', {
      width: WIDTH, height: HEIGHT, deviceScaleFactor: 1, mobile: false,
    });
    await cdp.send('Emulation.setDefaultBackgroundColorOverride', {
      color: { r: 0, g: 0, b: 0, a: alphaMovMode ? 0 : 1 },
    });
    return await fn(cdp, signal);
  } catch (error) {
    const failure = signal.aborted ? signal.reason : error;
    batch.abort(failure);
    throw failure;
  } finally {
    try {
      // Let Chromium close its own subprocesses before force-stopping this worker's PID.
      if (cdp?.requestBrowserClose()) await Promise.race([closed, sleep(750, undefined, { ref: false })]);
    } finally {
      try {
        cdp?.close();
      } finally {
        if (browser?.pid && browser.exitCode === null && browser.signalCode === null) browser.kill('SIGKILL');
        await closed;
        await removeTempDir(userDataDir);
      }
    }
  }
}

function beatCacheKey(beat) {
  // Include the effective choreography, which can change when same-layout beats move in the plan.
  // The local video begins at zero. Global timeline starts and subtitle references are manifest metadata.
  const inputs = [beatCache.scope, beat.id, beat.layout, beat.duration_s, beat._schedule,
    buildBeatMarkup(beat, 0), WIDTH, HEIGHT, FPS, ACCENT, PACE, alphaMovMode, proresMovMode, wantPreview];
  return createHash('sha256').update(JSON.stringify(inputs)).digest('hex');
}

async function useCachedBeat(cached, clipPath, previewPath) {
  if (!cached) return false;
  const artifacts = [[cached.clip, clipPath]];
  if (previewPath) artifacts.push([cached.preview, previewPath]);
  const copies = [];
  try {
    for (const [asset, target] of artifacts) {
      if (!asset || !path.isAbsolute(asset.path) || !/^[a-f0-9]{64}$/.test(asset.sha256)) {
        throw new Error('Invalid beat cache evidence');
      }
      await fs.promises.copyFile(asset.path, target, fs.constants.COPYFILE_EXCL);
      copies.push(target);
      const hash = createHash('sha256');
      for await (const chunk of fs.createReadStream(target)) hash.update(chunk);
      if (hash.digest('hex') !== asset.sha256) throw new Error('Beat cache media digest mismatch');
    }
    return true;
  } catch (error) {
    for (const copied of copies) await fs.promises.rm(copied, { force: true });
    console.warn(`KINETIC_BEAT_CACHE_MISS ${path.basename(clipPath)}: ${error.message}`);
    return false;
  }
}

async function main() {
  const layoutCounts = {};
  const enrichedBeats = plan.beats.map((beat, idx) => {
    const count = layoutCounts[beat.layout] || 0;
    layoutCounts[beat.layout] = count + 1;
    const schedule = computeBeatSchedule(beat, count);
    return {
      ...beat,
      id: beat.id || `beat-${String(idx + 1).padStart(2, '0')}`,
      _schedule: schedule,
    };
  });

  const ext = alphaMovMode ? '.mov' : '.mp4';
  const batch = new AbortController();
  if (perBeat) {
    const outputKeys = new Set();
    const beatIds = new Set();
    const jobs = [];
    const sfxEvents = [];
    const clips = enrichedBeats.map(beat => {
      if (typeof beat.id !== 'string' || !beat.id.trim() || /[<>:"/\\|?*\u0000-\u001f]/u.test(beat.id)) {
        throw new Error(`Invalid beat id: ${JSON.stringify(beat.id)}`);
      }
      const clipPath = path.join(resolvedOut, `${beat.id}_${beat.layout}${ext}`);
      const key = ['win32', 'darwin'].includes(process.platform) ? clipPath.normalize('NFC').toLowerCase() : clipPath;
      if (outputKeys.has(key)) throw new Error(`Duplicate beat output path: ${clipPath}`);
      outputKeys.add(key);
      if (beatIds.has(beat.id)) throw new Error(`Duplicate beat id: ${beat.id}`);
      beatIds.add(beat.id);

      const previewPath = wantPreview ? clipPath.slice(0, -ext.length) + '_kf.png' : null;
      const segAnims = {};
      for (const seg of beat._schedule) {
        segAnims[seg.key] = { anim: seg.anim, delay_s: seg.delay, enter_dur_s: seg.enter_dur };
        if (seg.sfx) {
          sfxEvents.push({
            beat_id: beat.id,
            segment: seg.key,
            anim: seg.anim,
            sfx_category: ANIM_TO_SFX[seg.anim] || 'paper_reveal',
            time_s: Number((Number(beat.start_s) + seg.delay).toFixed(3)),
          });
        }
      }
      return {
        id: beat.id,
        layout: beat.layout,
        path: clipPath,
        start_s: beat.start_s,
        duration_s: beat.duration_s,
        subtitle_ref: beat.subtitle_ref || '',
        keyframe_png: previewPath,
        segment_animations: segAnims,
        ...(beatCache ? { cache_key: beatCacheKey(beat) } : {}),
      };
    });
    for (const [idx, clip] of clips.entries()) {
      if (beatCache) {
        clip.cache_hit = await useCachedBeat(beatCache.entries[clip.cache_key], clip.path, clip.keyframe_png);
        if (clip.cache_hit) continue;
      }
      jobs.push({ beat: enrichedBeats[idx], clip });
    }
    const defaultWorkers = Math.min(2, os.cpus().length);
    const workerCount = Math.min(jobs.length, requestedWorkers ?? defaultWorkers);
    let nextIdx = 0;

    await Promise.allSettled(
      Array.from({ length: workerCount }, (_, workerIdx) =>
        withBrowserWorker(workerIdx, batch, async (cdp, signal) => {
          while (!signal.aborted) {
            const idx = nextIdx++;
            if (idx >= jobs.length) break;
            const { beat, clip } = jobs[idx];
            const localBeat = { ...beat, start_s: 0.0 };
            await renderClip(cdp, signal, [localBeat], beat.duration_s, clip.path, clip.keyframe_png);
          }
        }).catch(error => {
          batch.abort(error);
          throw error;
        }),
      ),
    );
    batch.signal.throwIfAborted();

    const manifestPath = path.join(resolvedOut, 'kinetic_manifest.json');
    const manifest = {
      schema_version: 6,
      accent_color: ACCENT,
      pace_multiplier: PACE,
      fps: FPS,
      width: WIDTH,
      height: HEIGHT,
      codec: blackMp4Mode ? 'h264' : proresMovMode ? 'prores_4444' : 'png',
      pixel_format: blackMp4Mode ? 'yuv420p' : proresMovMode ? 'yuva444p10le' : 'rgba',
      alpha_mode: blackMp4Mode ? 'none' : 'straight',
      blend_mode: blackMp4Mode ? 'screen' : 'normal',
      clips,
      sfx_events: sfxEvents,
    };
    fs.writeFileSync(manifestPath, JSON.stringify(manifest, null, 2) + '\n', 'utf8');
    console.log('KINETIC_PER_BEAT_OK', manifestPath);
  } else {
    const durationS = Number(plan.duration_s || Math.max(...enrichedBeats.map((b) => b.start_s + b.duration_s)));
    const outFile = path.join(
      resolvedOut,
      blackMp4Mode ? 'kinetic_screen_h264.mp4' : proresMovMode ? 'kinetic_alpha_prores4444.mov' : 'kinetic_alpha_png.mov',
    );
    await withBrowserWorker(0, batch, async (cdp, signal) => {
      await renderClip(cdp, signal, enrichedBeats, durationS, outFile, null);
    });
    console.log('KINETIC_OK', outFile);
  }
}

main().catch((err) => { console.error(err); process.exit(1); });
