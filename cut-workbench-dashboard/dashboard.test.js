import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {buildData} from './index.js';

function setup(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(),'dash-'));
  t.after(() => fs.rmSync(root,{recursive:true, force:true}));
  const dst='早餐_打标.MP4';
  function batch(name,subject) {
    const dir=path.join(root,'广济医疗-医生IP-打标素材',name);
    fs.mkdirSync(dir,{recursive:true}); fs.writeFileSync(path.join(dir,dst),'video');
    const row={subject,episode:'01',dst,files:{draft:'draft_content.json'}};
    const save=(rows=[row]) => fs.writeFileSync(path.join(dir,'交付清单.json'),JSON.stringify({version:1,batch:name,episodes:rows}));
    const write=(file,data) => { const target=path.join(dir,file); fs.mkdirSync(path.dirname(target),{recursive:true}); fs.writeFileSync(target,data); };
    const ep=() => buildData(root).batches.find(b=>b.name===name).episodes[0];
    return {row,save,write,ep,draftPath:path.join(dir,'draft_content.json')};
  }
  return batch;
}
const draft=JSON.stringify({tracks:[{type:'video',segments:[{}]}]});

test('两个主体同名视频绑定各自的批次，近似标题不算命中',t=>{
  const batch=setup(t), a=batch('A','主体甲'), b=batch('B','主体乙');
  a.save(); b.save(); a.write('draft_content.json',draft);
  assert.equal(a.ep().generated,true); assert.equal(b.ep().generated,false);
  a.row.dst='早餐_打标.mov'; a.save(); assert.equal(a.ep().note,'待登记'); assert.equal(a.ep().generated,false);
});

test('前六项齐全仍需真实草稿，生成和人工验收分开',t=>{
  const a=setup(t)('A','甲');
  for(const k of ['edit','hl','sfx','overlay','cover']){a.row.files[k]=k; a.write(k,'x');}
  a.write('成果/镜01.mp4','x'); a.row.files.shots=['成果/镜01.mp4']; a.save();
  assert.ok(a.ep().steps.slice(0,6).every(s=>s.done)); assert.equal(a.ep().generated,false);
  for (const text of ['','{','{"tracks":[]}']) { a.write('draft_content.json',text); assert.equal(a.ep().generated,false); }
  a.write('draft_content.json',draft); assert.equal(a.ep().generated,true); assert.equal(a.ep().reviewed,false);
  a.row.review={reviewer:'验收员',sha256:createHash('sha256').update(draft).digest('hex')}; a.save();
  assert.equal(a.ep().reviewed,false); assert.equal(a.ep().delivery,'历史签验·待核验');
  a.write('draft_content.json',draft+' '); assert.equal(a.ep().reviewed,false);
});

test('旧批次、损坏清单、重复单期和文件冲突都不冒认交付',t=>{
  const a=setup(t)('A','甲'); a.write('draft_content.json',draft);
  assert.equal(a.ep().note,'待登记'); a.write('交付清单.json','{');
  assert.equal(a.ep().note,'清单无法读取');
  for(const other of [{...a.row,dst:'另一条.mov'},{...a.row,subject:'乙'}]){
    a.save([a.row,other]); assert.equal(a.ep().note,'清单身份冲突'); assert.equal(a.ep().generated,false);
  }
});

test('草稿摘要跨请求命中，mtime 单独变化时立即重读', t => {
  const a = setup(t)('A', '甲');
  a.row.review = {reviewer:'验收员', sha256:createHash('sha256').update(draft).digest('hex')};
  a.save();
  a.write('draft_content.json', draft);
  const readFile = fs.readFileSync;
  let reads = 0;
  t.mock.method(fs, 'readFileSync', (file, ...options) => {
    if (file === a.draftPath) reads++;
    return readFile(file, ...options);
  });
  assert.equal(a.ep().generated, true);
  assert.equal(a.ep().generated, true);
  assert.equal(reads, 1);
  const {mtimeMs} = fs.statSync(a.draftPath);
  fs.utimesSync(a.draftPath, new Date(mtimeMs), new Date(mtimeMs + 2000));
  assert.equal(a.ep().generated, true);
  assert.equal(reads, 2);
});

test('等长修改立即使旧验收失效，替换文件即使保留 mtime 也会重读', t => {
  const a = setup(t)('A', '甲');
  const original = draft.replace('{}', '{"id":"a"}');
  const changed = original.replace('"a"', '"b"');
  assert.equal(Buffer.byteLength(original), Buffer.byteLength(changed));
  a.row.review = {reviewer:'验收员', sha256:createHash('sha256').update(original).digest('hex')};
  a.save();
  a.write('draft_content.json', original);
  const fixedTime = new Date('2026-01-01T00:00:00Z');
  fs.utimesSync(a.draftPath, fixedTime, fixedTime);
  assert.equal(a.ep().generated, true);

  a.write('draft_content.json', changed);
  assert.equal(a.ep().reviewed, false);
  a.row.review.sha256 = createHash('sha256').update(changed).digest('hex');
  a.save();
  fs.utimesSync(a.draftPath, fixedTime, fixedTime);
  assert.equal(a.ep().generated, true);
  a.write('replacement.json', original);
  const replacement = path.join(path.dirname(a.draftPath), 'replacement.json');
  fs.utimesSync(replacement, fixedTime, fixedTime);
  fs.renameSync(replacement, a.draftPath);
  assert.equal(fs.statSync(a.draftPath).mtimeMs, fixedTime.getTime());
  assert.equal(a.ep().reviewed, false);
});

test('当前验收区分素材缺失、同名换件和语义证据变化，保留签验历史', t => {
  const a = setup(t)('A', '甲');
  const sha = value => createHash('sha256').update(value).digest('hex');
  a.write('draft_content.json', draft);
  for (const [name, value] of [['media.wav','original'], ['plan.json','plan'],
      ['receipt.json','receipt'], ['asr.txt','asr']]) a.write(name, value);
  a.row.review = {reviewer:'验收员', sha256:sha(draft), subject:'甲', episode:'01', dst:a.row.dst,
    media:[{path:'media.wav', sha256:sha('original')}],
    semantic:{plan:'plan.json', plan_sha256:sha('plan'), receipt:'receipt.json',
      receipt_sha256:sha('receipt'), cut_id:'01', cut_index:0,
      evidence:[{path:'asr.txt',sha256:sha('asr')}]}};
  a.save();
  assert.equal(a.ep().reviewed, true);
  const readSync = fs.readSync;
  let mediaReads = 0;
  const readMock = t.mock.method(fs, 'readSync', (...args) => { mediaReads++; return readSync(...args); });
  assert.equal(a.ep().reviewed, true);
  assert.equal(mediaReads, 0);
  readMock.mock.restore();
  a.write('media.wav','replaced');
  assert.equal(a.ep().reviewed, false);
  assert.equal(a.ep().delivery, '素材已变化');
  assert.match(a.ep().deliveryDetail.path, /media\.wav$/);
  assert.equal(a.ep().reviewHistory, true);
  a.write('media.wav','original');
  assert.equal(a.ep().reviewed, true);
  const existing = path.join(path.dirname(a.draftPath),'media.wav');
  const replacement = path.join(path.dirname(a.draftPath),'replacement.wav');
  a.write('replacement.wav','swapped!');
  const {mtime} = fs.statSync(existing);
  fs.utimesSync(replacement, mtime, mtime);
  fs.renameSync(replacement, existing);
  assert.equal(a.ep().delivery, '素材已变化');
  a.write('media.wav','original');
  fs.unlinkSync(path.join(path.dirname(a.draftPath),'media.wav'));
  assert.equal(a.ep().delivery, '素材缺失');
  a.write('media.wav','original');
  a.write('asr.txt','changed');
  assert.equal(a.ep().delivery, '语义证据待核验');
});

test('写入中的无效 JSON 不会跨请求缓存 null', t => {
  const a = setup(t)('A', '甲');
  a.save();
  a.write('draft_content.json', draft);
  const readFile = fs.readFileSync;
  let reads = 0;
  t.mock.method(fs, 'readFileSync', (file, ...options) => {
    // Simulate observing an incomplete read after stat, with no later metadata change.
    if (file === a.draftPath && ++reads <= 2) return Buffer.from('{');
    return readFile(file, ...options);
  });
  assert.equal(a.ep().generated, false);
  assert.equal(a.ep().generated, false);
  assert.equal(a.ep().generated, true);
  assert.equal(reads, 3);
});
