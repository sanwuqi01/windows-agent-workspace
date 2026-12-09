import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import fs from 'node:fs';
import { createRequire, syncBuiltinESMExports } from 'node:module';
import os from 'node:os';
import path from 'node:path';
import { PassThrough, Writable } from 'node:stream';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const browsers = new Map();
const encoders = [];
const screenshots = [];
const fetches = [];
const failBeat = process.env.TEST_KINETIC_FAIL === '1';
os.cpus = () => Array(8).fill({});

function closeChild(child, code, signal = null) {
  child.exitCode = code;
  child.signalCode = signal;
  child.emit('close', code, signal);
}

require('node:child_process').spawn = (_binary, args, options) => {
  const child = Object.assign(new EventEmitter(), { pid: 1, exitCode: null, signalCode: null });
  if (args.includes('--headless=new')) {
    assert.ok(args.includes('--remote-debugging-port=0'));
    const profile = args.find(arg => arg.startsWith('--user-data-dir=')).split('=')[1];
    const port = 47200 + browsers.size;
    browsers.set(port, { child, profile });
    child.kill = () => closeChild(child, null, 'SIGKILL');
    fs.writeFileSync(path.join(profile, 'DevToolsActivePort'), `${port}\r\n/devtools/browser/test\r\n`);
    return child;
  }

  const encoder = { child, output: args.at(-1) };
  encoders.push(encoder);
  child.stdin = new Writable({ write(_chunk, _encoding, callback) { callback(); } });
  child.stderr = new PassThrough();
  child.kill = () => {
    child.stdin.destroy();
    closeChild(child, null, 'SIGKILL');
  };
  options.signal.addEventListener('abort', () => {
    if (child.exitCode === null && child.signalCode === null) child.kill();
  }, { once: true });
  if (!failBeat) {
    child.stdin.on('finish', () => {
      fs.writeFileSync(encoder.output, 'encoded clip');
      closeChild(child, 0);
    });
  }
  return child;
};
syncBuiltinESMExports();

globalThis.fetch = async value => {
  const url = new URL(value);
  assert.equal(url.hostname, '127.0.0.1');
  assert.equal(url.pathname, '/json/list');
  assert.ok(browsers.has(Number(url.port)));
  fetches.push(Number(url.port));
  return { json: async () => [
    { type: 'page', webSocketDebuggerUrl: 'ws://127.0.0.1:9222/devtools/page/unrelated' },
    { type: 'page', webSocketDebuggerUrl: `ws://${url.host}/devtools/page/main` },
  ] };
};

globalThis.WebSocket = class extends EventTarget {
  static OPEN = 1;
  readyState = 0;

  constructor(url) {
    super();
    const port = Number(new URL(url).port);
    this.browser = browsers.get(port);
    assert.ok(this.browser, `Unexpected CDP port ${port}`);
    queueMicrotask(() => {
      this.readyState = WebSocket.OPEN;
      this.dispatchEvent(new Event('open'));
    });
  }

  send(raw) {
    const { id, method, params } = JSON.parse(raw);
    if (method === 'Page.navigate') this.browser.staging = path.dirname(fileURLToPath(params.url));
    if (method === 'Browser.close') {
      setTimeout(() => closeChild(this.browser.child, 0), 25);
      return;
    }
    let result = { result: { value: 'static' } };
    if (method === 'Page.captureScreenshot') {
      screenshots.push(params);
      if (failBeat) {
        // One Beat fails after both workers have begun. The peer's pending CDP request must be aborted.
        if (screenshots.length === 2) {
          const { child, output } = encoders.find(encoder => path.dirname(encoder.output) === failBeatPending);
          fs.writeFileSync(output, 'partial clip');
          child.stderr.write('simulated encoder failure');
          child.stdin.destroy();
          closeChild(child, 1);
        } else {
          failBeatPending = this.browser.staging;
        }
        return;
      }
      result = { data: Buffer.from('png').toString('base64') };
    }
    this.reply(id, result);
  }

  reply(id, result) {
    queueMicrotask(() => this.dispatchEvent(new MessageEvent('message', {
      data: JSON.stringify({ id, result }),
    })));
  }

  close() { this.dispatchEvent(new Event('close')); }
};
let failBeatPending;

process.on('exit', () => {
  fs.writeFileSync(process.env.TEST_KINETIC_REPORT, JSON.stringify({
    fetches, screenshots,
    browsers: [...browsers.values()].map(({ child, profile }) => ({
      profile, closed: child.exitCode !== null || child.signalCode !== null,
    })),
    encoders: encoders.map(({ child }) => ({ code: child.exitCode, signal: child.signalCode })),
  }));
});
