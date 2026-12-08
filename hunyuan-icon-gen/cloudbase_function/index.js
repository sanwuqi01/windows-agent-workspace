// CloudBase 云函数：generateImage（腾讯混元 hy-image-v3.5-preview · 锁定 frosted_3d）
// 支持两种触发方式：
// 1) CloudBase HTTP 访问服务（带 X-Icon-Token 口令校验，供 Win 11 DSH 零腾讯云账号全自动拉取）
// 2) 小程序「开发版/体验版」或 CloudBase 控制台直接触发
// - 100% 走成长计划 10 万张赠送额度，不走线上正式版小程序审核
// - 自动转存云存储 `kinetic-icons/frosted_3d/` 并返回 fileID + tempFileURL
const crypto = require('crypto');
const https = require('https');
const cloud = require('wx-server-sdk');

cloud.init({
  env: cloud.DYNAMIC_CURRENT_ENV,
  timeout: 150000,
});

const ALLOWED_SIZES = ['1024x1024', '1280x720', '720x1280', '1280x1280'];

function downloadImage(url) {
  return new Promise((resolve, reject) => {
    https.get(url, (response) => {
      if (response.statusCode && response.statusCode >= 300 && response.statusCode < 400 && response.headers.location) {
        downloadImage(response.headers.location).then(resolve, reject);
        return;
      }
      if (response.statusCode && response.statusCode >= 400) {
        reject(new Error(`HTTP ${response.statusCode}`));
        return;
      }
      const chunks = [];
      response.on('data', (chunk) => chunks.push(chunk));
      response.on('end', () => resolve(Buffer.concat(chunks)));
      response.on('error', reject);
    }).on('error', reject);
  });
}

function isHttpTrigger(event) {
  return Boolean(event && (event.httpMethod || (event.requestContext && event.requestContext.http)));
}

function httpJson(statusCode, obj) {
  return {
    isBase64Encoded: false,
    statusCode,
    headers: { 'Content-Type': 'application/json; charset=utf-8' },
    body: JSON.stringify(obj),
  };
}

function getHeaderCaseInsensitive(headers, target) {
  if (!headers || typeof headers !== 'object') return '';
  const want = target.toLowerCase();
  for (const [k, v] of Object.entries(headers)) {
    if (String(k).toLowerCase() === want) {
      return Array.isArray(v) ? String(v[0] || '') : String(v || '');
    }
  }
  return '';
}

function constantTimeEquals(a, b) {
  const bufA = Buffer.from(String(a || ''), 'utf8');
  const bufB = Buffer.from(String(b || ''), 'utf8');
  if (bufA.length === 0 || bufA.length !== bufB.length) return false;
  return crypto.timingSafeEqual(bufA, bufB);
}

function parseHttpBody(event) {
  if (!event.body) return {};
  if (typeof event.body === 'object') return event.body;
  const raw = event.isBase64Encoded
    ? Buffer.from(String(event.body), 'base64').toString('utf8')
    : String(event.body);
  return JSON.parse(raw || '{}');
}

async function handleGenerate(params) {
  const prompt = String(params.prompt || '').trim();
  if (!prompt) {
    return { ok: false, error: 'Prompt is required' };
  }
  const size = ALLOWED_SIZES.includes(params.size) ? params.size : '1024x1024';
  const seed = Number.isInteger(params.seed) ? params.seed : undefined;
  const conceptId = String(params.conceptId || params.concept_id || params.iconId || `icon_${Date.now()}`)
    .replace(/[^a-zA-Z0-9_-]/g, '') || `icon_${Date.now()}`;

  const imageModel = cloud.ai().createImageModel('cloudbase');
  const payload = {
    model: 'hy-image-v3.5-preview',
    size,
    messages: [{ role: 'user', content: [{ type: 'text', text: prompt }] }],
  };
  if (seed !== undefined) payload.seed = seed;

  const res = await imageModel.generateImage(payload);
  const image = res.choices[0].delta.image;
  const buf = await downloadImage(image.url);

  const cloudPath = `kinetic-icons/frosted_3d/${conceptId}_${Date.now()}.jpg`;
  const uploadRes = await cloud.uploadFile({
    cloudPath,
    fileContent: buf,
  });

  let tempFileURL = '';
  try {
    const urlRes = await cloud.getTempFileURL({ fileList: [uploadRes.fileID] });
    tempFileURL = urlRes.fileList?.[0]?.tempFileURL || '';
  } catch {}

  return {
    ok: true,
    conceptId,
    style: 'frosted_3d',
    model: 'hy-image-v3.5-preview',
    fileID: uploadRes.fileID,
    cloudPath,
    tempFileURL,
    width: image.width,
    height: image.height,
  };
}

exports.main = async (event) => {
  const httpMode = isHttpTrigger(event);
  if (httpMode) {
    const method = String(event.httpMethod || event.requestContext?.http?.method || 'POST').toUpperCase();
    const expectedToken = String(process.env.ICON_API_TOKEN || '').trim();
    if (!expectedToken) {
      return httpJson(503, { ok: false, error: 'ICON_API_TOKEN not configured on cloud function' });
    }
    const providedToken = getHeaderCaseInsensitive(event.headers, 'x-icon-token').trim();
    if (!constantTimeEquals(providedToken, expectedToken)) {
      return httpJson(401, { ok: false, error: 'Unauthorized' });
    }
    if (method === 'GET') {
      return httpJson(200, { ok: true, service: 'generateImage', style: 'frosted_3d', model: 'hy-image-v3.5-preview' });
    }
    if (method !== 'POST') {
      return httpJson(405, { ok: false, error: 'Method Not Allowed' });
    }
    let body;
    try {
      body = parseHttpBody(event);
    } catch {
      return httpJson(400, { ok: false, error: 'Invalid JSON body' });
    }
    try {
      const result = await handleGenerate(body);
      return httpJson(result.ok ? 200 : 400, result);
    } catch (err) {
      return httpJson(500, { ok: false, error: String(err && err.message ? err.message : err) });
    }
  }

  return handleGenerate(event || {});
};
