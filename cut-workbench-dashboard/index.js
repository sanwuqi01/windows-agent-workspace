/**
 * Host half of the cut-workbench dashboard bundle.
 * Scans the F:\agent workspace for batch/episode progress and serves it
 * as JSON through the webServer service; the Client half renders the panel.
 */
import fs from 'node:fs';
import { createHash } from 'node:crypto';
import path from 'node:path';

const ROOT = process.env.WORKBENCH_ROOT || 'F:\\agent';

function list(dir, optional = false) {
  try { return fs.readdirSync(dir, { withFileTypes: true }); }
  catch (e) { if (optional && e.code === 'ENOENT') return []; throw e; }
}

function readJson(file) {
  return JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
}

// 文件名含扩展名，逐字匹配。主体和单期编号由交付者登记，不从标题推测。
function loadLedger(dir, batch) {
  let data;
  try { data = readJson(path.join(dir, '交付清单.json')); }
  catch (e) { return { note: e.code === 'ENOENT' ? '待登记' : '清单无法读取' }; }
  if (data?.version !== 1 || data.batch !== batch || !Array.isArray(data.episodes))
    return { note: '清单格式或批次不符' };
  const entries = new Map(), ids = new Set(), conflicts = new Set();
  for (const row of data.episodes) {
    if (!row || ![row.subject, row.episode, row.dst].every(v => typeof v === 'string' && v.trim()))
      return { note: '清单缺少单期身份' };
    const id = JSON.stringify([row.subject, row.episode]);
    if (ids.has(id)) conflicts.add(id);
    ids.add(id);
    entries.set(row.dst, entries.has(row.dst) ? null : { row, id });
  }
  return { entries, conflicts };
}

function filePath(ref, dir) {
  return typeof ref === 'string' && ref.trim() ? path.resolve(dir, ref) : null;
}
function nonempty(ref, dir) {
  const file = filePath(ref, dir);
  if (!file) return false;
  try { const stat = fs.statSync(file); return stat.isFile() && stat.size > 0; }
  catch { return false; }
}
const DIGEST_CACHE = new Map();
const MAX_DIGEST_CACHE = 2000;
const FILE_DIGEST_CACHE = new Map();

function fileDigest(ref, dir, requestCache) {
  const file = filePath(ref, dir);
  if (!file) return {ok:false, reason:'路径未登记', path:String(ref ?? '')};
  if (requestCache.has(file)) return requestCache.get(file);
  let stat;
  try { stat = fs.statSync(file, {bigint:true}); }
  catch { return {ok:false, reason:'素材缺失', path:file}; }
  if (!stat.isFile() || stat.size === 0n) return {ok:false, reason:'素材缺失', path:file};
  const cached = FILE_DIGEST_CACHE.get(file);
  let digest;
  if (cached && cached.ino === stat.ino && cached.size === stat.size &&
      cached.mtimeNs === stat.mtimeNs && cached.ctimeNs === stat.ctimeNs) {
    digest = cached.digest;
    FILE_DIGEST_CACHE.delete(file);
  } else {
    const hash = createHash('sha256');
    const fd = fs.openSync(file, 'r');
    try {
      const chunk = Buffer.allocUnsafe(4 * 1024 * 1024);
      let count;
      while ((count = fs.readSync(fd, chunk, 0, chunk.length, null)) > 0) hash.update(chunk.subarray(0, count));
    } finally { fs.closeSync(fd); }
    digest = hash.digest('hex');
  }
  if (FILE_DIGEST_CACHE.size >= MAX_DIGEST_CACHE) FILE_DIGEST_CACHE.delete(FILE_DIGEST_CACHE.keys().next().value);
  FILE_DIGEST_CACHE.set(file, {ino:stat.ino, size:stat.size, mtimeNs:stat.mtimeNs, ctimeNs:stat.ctimeNs, digest});
  const result = {ok:true, digest, path:file};
  requestCache.set(file, result);
  return result;
}

function checkFiles(items, dir, cache) {
  for (const item of items) {
    if (!item || typeof item.path !== 'string' || !/^[a-f0-9]{64}$/.test(item.sha256 || ''))
      return {ok:false, reason:'签验摘要不完整', path:String(item?.path ?? '')};
    let current;
    try { current = fileDigest(item.path, dir, cache); }
    catch { return {ok:false, reason:'素材无法读取', path:filePath(item.path, dir)}; }
    if (!current.ok) return current;
    if (current.digest !== item.sha256) return {ok:false, reason:'素材已变化', path:current.path};
  }
  return {ok:true};
}

function reviewState(row, digest, dir, cache) {
  const review = row.review;
  if (!review || typeof review.reviewer !== 'string' || !review.reviewer.trim())
    return {current:false, history:!!row.review_history?.length, status:digest ? '已生成·待验收' : '无有效草稿'};
  const history = true;
  if (!digest || review.sha256 !== digest)
    return {current:false, history, status:'草稿已变化·待复核'};
  const semantic = review.semantic;
  if (!Array.isArray(review.media) || !review.media.length || !semantic || review.subject !== row.subject ||
      review.episode !== row.episode || review.dst !== row.dst ||
      typeof semantic.cut_index !== 'number' || semantic.cut_id == null ||
      !Array.isArray(semantic.evidence) || !semantic.evidence.length)
    return {current:false, history, status:'历史签验·待核验'};
  const semanticFiles = [{path:semantic.plan, sha256:semantic.plan_sha256},
    {path:semantic.receipt, sha256:semantic.receipt_sha256}, ...semantic.evidence];
  const semanticCheck = checkFiles(semanticFiles, dir, cache);
  if (!semanticCheck.ok) return {current:false, history, status:'语义证据待核验', detail:semanticCheck};
  const mediaCheck = checkFiles(review.media, dir, cache);
  if (!mediaCheck.ok) return {current:false, history, status:mediaCheck.reason, detail:mediaCheck};
  return {current:true, history, status:'已验收'};
}

function draftDigest(ref, dir, cache) {
  const file = filePath(ref, dir);
  if (!file || path.basename(file) !== 'draft_content.json') return null;
  if (cache.has(file)) return cache.get(file);

  let stat;
  try {
    stat = fs.statSync(file, { bigint: true });
  } catch {
    DIGEST_CACHE.delete(file);
    cache.set(file, null);
    return null;
  }
  if (!stat.isFile()) {
    DIGEST_CACHE.delete(file);
    cache.set(file, null);
    return null;
  }

  const cached = DIGEST_CACHE.get(file);
  if (
    cached &&
    cached.mtimeNs === stat.mtimeNs &&
    cached.ctimeNs === stat.ctimeNs &&
    cached.ino === stat.ino &&
    cached.size === stat.size
  ) {
    // LRU touch
    DIGEST_CACHE.delete(file);
    DIGEST_CACHE.set(file, cached);
    cache.set(file, cached.digest);
    return cached.digest;
  }

  let digest = null;
  try {
    const bytes = fs.readFileSync(file);
    const draft = JSON.parse(bytes.toString('utf8').replace(/^\uFEFF/, ''));
    if (draft.tracks?.some(t => t.type === 'video' && Array.isArray(t.segments) && t.segments.length))
      digest = createHash('sha256').update(bytes).digest('hex');
  } catch { /* 未生成、写入中或不可读：不计交付 */ }

  if (digest !== null) {
    if (DIGEST_CACHE.size >= MAX_DIGEST_CACHE) {
      DIGEST_CACHE.delete(DIGEST_CACHE.keys().next().value);
    }
    DIGEST_CACHE.set(file, {
      mtimeNs: stat.mtimeNs,
      ctimeNs: stat.ctimeNs,
      ino: stat.ino,
      size: stat.size,
      digest,
    });
  } else {
    DIGEST_CACHE.delete(file);
  }
  cache.set(file, digest);
  return digest;
}
const labels = { edit: '口播工程', hl: '重点词', sfx: '音效', overlay: '空镜回填' };
export function buildData(root = ROOT) {
  const tagRoot = path.join(root, '广济医疗-医生IP-打标素材');
  const th = path.join(root, 'talking-head-auot-cut');
  const tasks = list(path.join(th, '任务'), true).filter(e => e.isFile() && /\.md$/i.test(e.name));
  const recycled = list(path.join(th, '运行记录', '剪映草稿回收'), true).filter(e => e.isDirectory()).map(e => e.name);
  const cache = new Map();
  const fileCache = new Map();
  const batches = list(tagRoot).filter(e => e.isDirectory()).map(({name}) => {
    const dir = path.join(tagRoot, name), ledger = loadLedger(dir, name);
    const episodes = list(dir).filter(e => e.isFile() && /\.(mov|mp4)$/i.test(e.name)).map(({name: dst}) => {
      const match = ledger.entries?.get(dst);
      const conflict = match === null || ledger.conflicts?.has(match?.id);
      const row = !conflict && match?.row;
      const note = conflict ? '清单身份冲突' : row ? '' : ledger.note || '待登记';
      const files = row?.files || {};
      const shotFiles = Array.isArray(files.shots) ? files.shots : [];
      const shots = new Set(shotFiles.filter(f => nonempty(f, dir)).map(f => filePath(f, dir))).size;
      const cover = nonempty(files.cover, dir);
      const digest = draftDigest(files.draft, dir, cache);
      const state = row ? reviewState(row, digest, dir, fileCache) :
        {current:false, history:false, status:note || '无有效草稿'};
      const reviewed = state.current;
      const delivery = state.status;
      const steps = [{key:'tag', label:'打标素材', done:true},
        ...Object.entries(labels).map(([key,label]) => ({key,label,done:nonempty(files[key], dir)})),
        {key:'shot', label:'封面/空镜', done:cover && shots > 0},
        {key:'merge', label:'最终草稿', done:!!digest, status:delivery}];
      return {dst, title:dst.replace(/\.(mov|mp4)$/i,'').replace(/_打标$/,''), subject:row?.subject,
        episode:row?.episode, note, steps, shots, cover, generated:!!digest, reviewed,
        reviewHistory:state.history, delivery, deliveryDetail:state.detail || null};
    });
    return {name, videos:episodes.length, episodes};
  });
  return {generatedAt:new Date().toISOString(), root, batches, recycled, stats:{taskFiles:tasks.length,
    hlCount:tasks.filter(e => e.name.startsWith('hl-')).length, sfxCount:tasks.filter(e => e.name.startsWith('sfx-')).length,
    recycledBatches:recycled.length}};
}

export const inject = ['webServer'];

export function apply(ctx) {
  const webServer = ctx.get('webServer');
  if (webServer === undefined) throw new Error('webServer service unavailable');

  let disposer = () => {};
  try {
    disposer = webServer.register({
      kind: 'exact',
      path: '/api/cut-workbench/dashboard-v3',
      handler(req, res) {
        try {
          const data = buildData();
          res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8' });
          res.end(JSON.stringify(data));
        } catch (error) {
          res.writeHead(500, { 'Content-Type': 'application/json; charset=utf-8' });
          res.end(JSON.stringify({ error: String(error?.message ?? error) }));
        }
      },
    });
  } catch (error) {
    // A prior fiber's route may still be mounted after an HMR reload on this
    // Harness build; that instance keeps serving the same handler, so treat a
    // duplicate-route rejection as non-fatal.
    if (!String(error?.message ?? '').includes('duplicate exact route')) throw error;
  }
  return disposer;
}
