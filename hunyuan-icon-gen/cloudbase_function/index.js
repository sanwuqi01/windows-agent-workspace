// CloudBase 云函数：generateImage（腾讯混元 hy-image-v3.5-preview · 锁定 frosted_3d）
// 建议由小程序「开发版/体验版」（仅管理员可见，不上架正式版）或 CloudBase 控制台触发：
// - 100% 合规走成长计划 10 万张赠送额度，不触发线上小程序审核风险
// - 12 小时过期前自动下载并转存云存储 `kinetic-icons/frosted_3d/`
// - 同时返回永久 fileID 与下载 URL，便于 Win 11 零凭据按需拉取至当期外部缓存目录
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

exports.main = async (event) => {
  const prompt = String(event.prompt || '').trim();
  if (!prompt) {
    return { error: 'Prompt is required' };
  }
  const size = ALLOWED_SIZES.includes(event.size) ? event.size : '1024x1024';
  const seed = Number.isInteger(event.seed) ? event.seed : undefined;
  const conceptId = String(event.conceptId || event.iconId || `icon_${Date.now()}`)
    .replace(/[^a-zA-Z0-9_-]/g, '');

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
    conceptId,
    style: 'frosted_3d',
    fileID: uploadRes.fileID,
    cloudPath,
    tempFileURL,
    width: image.width,
    height: image.height,
  };
};
