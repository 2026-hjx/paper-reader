/**
 * A/B listening tool for the speech layer — no DSH, no model calls.
 *
 *   node tts_preview.mjs --text "要朗读的中文……"
 *   node tts_preview.mjs --file summary.txt --voices huayan,chaowen,xiao_ya
 *   node tts_preview.mjs --file summary.txt --raw        # skip preprocessing
 *
 * Writes one wav per voice into D:\paper-reader-audio\preview-<voice>-<time>.wav
 * and prints the exact text that was sent to Piper.
 */
import { readFileSync } from 'node:fs';
import { basename } from 'node:path';

import { DEFAULTS } from '../plugin/index.js';
import { reserveAudioPath, synthesize } from '../plugin/lib/piper.js';
import { prepareSpeech } from '../plugin/lib/tts-text.js';

const VOICES = {
  huayan: 'zh_CN-huayan-medium.onnx',
  chaowen: 'zh_CN-chaowen-medium.onnx',
  xiao_ya: 'zh_CN-xiao_ya-medium.onnx',
};

function parseArgs(argv) {
  const args = { text: '', file: '', voices: 'huayan', raw: false, lengthScale: null, silence: null };
  for (let i = 0; i < argv.length; i += 1) {
    const flag = argv[i];
    if (flag === '--text') args.text = argv[++i] ?? '';
    else if (flag === '--file') args.file = argv[++i] ?? '';
    else if (flag === '--voices') args.voices = argv[++i] ?? 'huayan';
    else if (flag === '--raw') args.raw = true;
    else if (flag === '--length-scale') args.lengthScale = Number(argv[++i]);
    else if (flag === '--silence') args.silence = Number(argv[++i]);
  }
  return args;
}

/** Duration of a 16-bit PCM wav, from its own header. */
function wavInfo(buffer) {
  if (buffer.toString('ascii', 0, 4) !== 'RIFF') return null;
  let offset = 12;
  let sampleRate = 0;
  let channels = 0;
  let bits = 0;
  let dataSize = 0;
  while (offset + 8 <= buffer.length) {
    const id = buffer.toString('ascii', offset, offset + 4);
    const size = buffer.readUInt32LE(offset + 4);
    if (id === 'fmt ') {
      channels = buffer.readUInt16LE(offset + 10);
      sampleRate = buffer.readUInt32LE(offset + 12);
      bits = buffer.readUInt16LE(offset + 22);
    } else if (id === 'data') {
      dataSize = size;
      break;
    }
    offset += 8 + size + (size % 2);
  }
  if (!sampleRate || !channels || !bits) return null;
  return { sampleRate, channels, bits, seconds: dataSize / (sampleRate * channels * (bits / 8)) };
}

const args = parseArgs(process.argv.slice(2));
if (!args.text && !args.file) {
  console.log('用法: node tts_preview.mjs --text "..." | --file summary.txt [--voices huayan,chaowen,xiao_ya] [--raw]');
  process.exit(1);
}

const source = args.text || readFileSync(args.file, 'utf8');
const cfg = DEFAULTS.piper;
const speech = args.raw
  ? { text: source.trim(), sentences: source.split('\n'), dropped: [] }
  : prepareSpeech(source, { latinPolicy: cfg.latinPolicy, maxChars: cfg.maxChars });

console.log(`输入 ${source.length} 字 -> 朗读 ${speech.text.length} 字 / ${speech.sentences.length} 句`);
if (speech.dropped.length) console.log(`丢弃的英文词: ${speech.dropped.join(', ')}`);
console.log('---- 实际送给 Piper 的文本 ----');
console.log(speech.text);
console.log('------------------------------');

for (const name of args.voices.split(',').map((v) => v.trim()).filter(Boolean)) {
  const file = VOICES[name];
  if (!file) {
    console.log(`[skip] 未知音色 ${name}（可选: ${Object.keys(VOICES).join(', ')}）`);
    continue;
  }
  const voicePath = `${cfg.voice.slice(0, cfg.voice.lastIndexOf('\\'))}\\${file}`;
  const outPath = await reserveAudioPath(cfg.outputDir, `preview-${name}`);
  try {
    const started = Date.now();
    const audio = await synthesize({
      exe: cfg.exe,
      voice: voicePath,
      text: speech.text,
      outPath,
      timeoutMs: cfg.timeoutMs,
      lengthScale: args.lengthScale ?? cfg.lengthScale,
      sentenceSilence: args.silence ?? cfg.sentenceSilence,
      noiseW: cfg.noiseW,
    });
    const info = wavInfo(readFileSync(outPath));
    console.log(
      `[ok] ${name.padEnd(8)} ${(audio.bytes / 1024).toFixed(0).padStart(5)} KB  ` +
        `${info ? info.seconds.toFixed(1) + ' s' : '?'}  ${((Date.now() - started) / 1000).toFixed(1)} s  ${outPath}`,
    );
  } catch (error) {
    console.log(`[fail] ${name}: ${error.code ?? ''} ${error.message}`);
  }
}
