/**
 * Piper (local neural TTS) wrapper: one summary in, one .wav out.
 * The binary and the zh_CN voice are local files; nothing leaves the machine.
 */
import { spawn } from 'node:child_process';
import { mkdir, stat } from 'node:fs/promises';
import { dirname } from 'node:path';

export class PiperError extends Error {
  constructor(code, message, detail) {
    super(`${code}: ${message}`);
    this.name = 'PiperError';
    this.code = code;
    this.detail = detail;
  }
}

/**
 * @param {object} options
 * @param {string} options.exe absolute path of piper.exe
 * @param {string} options.voice absolute path of the .onnx voice
 * @param {string} options.text UTF-8 text to speak
 * @param {string} options.outPath absolute .wav destination
 * @param {number} [options.lengthScale] slower (>1) or faster (<1) speech
 * @param {number} [options.sentenceSilence] seconds of silence between sentences
 * @param {number} [options.noiseW] phoneme width noise
 * @param {AbortSignal} [options.signal]
 * @param {number} [options.timeoutMs]
 * @returns {Promise<{path: string, bytes: number, elapsedMs: number}>}
 */
export function synthesize({
  exe,
  voice,
  text,
  outPath,
  lengthScale,
  sentenceSilence,
  noiseW,
  signal,
  timeoutMs = 120000,
}) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      const error = new Error('朗读已取消');
      error.name = 'AbortError';
      reject(error);
      return;
    }

    const args = ['-m', voice, '-f', outPath];
    if (Number.isFinite(lengthScale)) args.push('--length_scale', String(lengthScale));
    if (Number.isFinite(sentenceSilence)) args.push('--sentence_silence', String(sentenceSilence));
    if (Number.isFinite(noiseW)) args.push('--noise_w', String(noiseW));

    const started = Date.now();
    let settled = false;
    let stderr = '';
    let timer = null;

    const child = spawn(exe, args, {
      windowsHide: true,
      stdio: ['pipe', 'ignore', 'pipe'],
    });

    const cleanup = () => {
      if (timer) clearTimeout(timer);
      signal?.removeEventListener('abort', onAbort);
    };
    const settle = (fn, value) => {
      if (settled) return;
      settled = true;
      cleanup();
      fn(value);
    };
    const onAbort = () => {
      child.kill();
      const error = new Error('朗读已取消');
      error.name = 'AbortError';
      settle(reject, error);
    };
    signal?.addEventListener('abort', onAbort, { once: true });

    timer = setTimeout(() => {
      child.kill();
      settle(reject, new PiperError('PIPER_TIMEOUT', `Piper 在 ${Math.round(timeoutMs / 1000)}s 内没有完成`));
    }, timeoutMs);

    child.stderr.setEncoding('utf8');
    child.stderr.on('data', (chunk) => {
      stderr = (stderr + chunk).slice(-4000);
    });
    child.on('error', (error) => {
      settle(reject, new PiperError('PIPER_UNAVAILABLE', `无法启动 Piper：${exe}`, String(error?.message ?? error)));
    });

    child.on('close', async (code) => {
      if (settled) return;
      if (code !== 0) {
        settle(reject, new PiperError('PIPER_FAILED', `Piper 退出码 ${code}`, stderr.slice(-600)));
        return;
      }
      try {
        const info = await stat(outPath);
        if (info.size < 1000) {
          settle(reject, new PiperError('PIPER_EMPTY', 'Piper 生成的音频为空', stderr.slice(-400)));
          return;
        }
        settle(resolve, { path: outPath, bytes: info.size, elapsedMs: Date.now() - started });
      } catch (error) {
        settle(reject, new PiperError('PIPER_NO_OUTPUT', 'Piper 没有生成音频文件', String(error?.message ?? error)));
      }
    });

    child.stdin.on('error', () => {
      /* the child may exit before stdin flushes */
    });
    child.stdin.end(text, 'utf8');
  });
}

/** Build the wav path for one document, creating the directory when missing. */
export async function reserveAudioPath(outputDir, docId) {
  await mkdir(outputDir, { recursive: true });
  const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
  const safeId = (docId || 'doc').replace(/[^a-zA-Z0-9_-]/g, '').slice(0, 24) || 'doc';
  const path = `${outputDir}\\paper-reader-${safeId}-${stamp}.wav`;
  await mkdir(dirname(path), { recursive: true });
  return path;
}
