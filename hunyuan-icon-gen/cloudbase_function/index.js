// CloudBase 云函数：generateIcon（腾讯混元 hy-image-v3.5-preview）
// 严格遵循 2026-12-07 Muse 调研的成长计划 10 万张赠送额度规范：
// - 仅由小程序 wx.cloud.callFunction 或 CloudBase 控制台触发（扣赠送额度，不产生按量计费）
// - 模型固定 hy-image-v3.5-preview，provider 固定 cloudbase
// - 临时 URL 仅 12 小时有效，默认立刻下载并转存云存储返回永久 fileID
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
  const saveToStorage = event.save !== false;

  const imageModel = cloud.ai().createImageModel('cloudbase');
  const payload = {
    model: 'hy-image-v3.5-preview',
    size,
    messages: [{ role: 'user', content: [{ type: 'text', text: prompt }] }],
  };
  if (seed !== undefined) payload.seed = seed;

  const res = await imageModel.generateImage(payload);
  const image = res.choices[0].delta.image;

  if (!saveToStorage) {
    return { url: image.url, width: image.width, height: image.height };
  }

  const buf = await downloadImage(image.url);
  const iconId = String(event.iconId || `icon-${Date.now()}`).replace(/[^a-zA-Z0-9_-]/g, '');
  const uploadRes = await cloud.uploadFile({
    cloudPath: `kinetic-icons/${iconId}_${Date.now()}.png`,
    fileContent: buf,
  });
  return {
    fileID: uploadRes.fileID,
    width: image.width,
    height: image.height,
  };
};
