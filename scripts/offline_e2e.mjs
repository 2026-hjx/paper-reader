/**
 * Phase 4 — standalone offline drill for the paper-reader pipeline.
 *
 * Runs WITHOUT DeepSeek Harness and WITHOUT any network: it imports the plugin's
 * own modules (bridge, ollama client, summarizer, Piper wrapper), so a pass here
 * proves the shipped code path works with Wi-Fi off.
 *
 *   node offline_e2e.mjs --paper D:\papers\attention.pdf
 */
import { statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

import {
  DEFAULTS,
  TERM_SYSTEM,
  TRANSLATE_SYSTEM,
  buildPrompt,
  stripLabelEcho,
} from '../plugin/index.js';
import { runBridge } from '../plugin/lib/bridge.js';
import { assertLoopback, chat } from '../plugin/lib/ollama.js';
import { reserveAudioPath, synthesize } from '../plugin/lib/piper.js';
import { summarizeDocument } from '../plugin/lib/summarize.js';

const BRIDGE = fileURLToPath(new URL('../plugin/python/omnilector_bridge.py', import.meta.url));

function parseArgs(argv) {
  const args = { paper: '', noTts: false };
  for (let i = 0; i < argv.length; i += 1) {
    const flag = argv[i];
    if (flag === '--paper') args.paper = argv[++i] ?? '';
    else if (flag === '--no-tts') args.noTts = true;
    else if (flag === '--help' || flag === '-h') args.help = true;
  }
  return args;
}

const started = Date.now();
let failures = 0;
const rows = [];

function line(text = '') {
  process.stdout.write(`${text}\n`);
}
function head(text) {
  line('');
  line(`=== ${text} ===`);
}
function ok(step, detail) {
  rows.push({ step, state: 'PASS', detail });
  line(`[PASS] ${step} — ${detail}`);
}
function bad(step, detail) {
  failures += 1;
  rows.push({ step, state: 'FAIL', detail });
  line(`[FAIL] ${step} — ${detail}`);
}
function seconds(ms) {
  return `${(ms / 1000).toFixed(1)}s`;
}

function latinRatio(text) {
  const latin = (text.match(/[A-Za-z]/g) ?? []).length;
  const cjk = (text.match(/[\u3400-\u9fff]/g) ?? []).length;
  return latin / Math.max(1, latin + cjk * 3);
}

function pickParagraph(paragraphs) {
  const pool = paragraphs
    .map((text, index) => ({ text, index }))
    .filter(
      ({ text }) =>
        text.length > 220 &&
        latinRatio(text) > 0.9 &&
        !text.startsWith('#') &&
        !text.startsWith('|') &&
        !/@|∗|†|‡/.test(text),
    );
  if (!pool.length) return null;
  return pool[Math.floor(pool.length * 0.2)] ?? pool[0];
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  if (args.help || !args.paper) {
    line('用法: node offline_e2e.mjs --paper <论文绝对路径> [--no-tts]');
    return args.help ? 0 : 1;
  }

  let stat;
  try {
    stat = statSync(args.paper);
  } catch {
    line(`找不到文件：${args.paper}`);
    return 1;
  }
  if (!stat.isFile()) {
    line(`不是文件：${args.paper}`);
    return 1;
  }

  const cfg = DEFAULTS;

  head('环境（全部本机）');
  line(`论文      : ${args.paper} (${(stat.size / 1024 / 1024).toFixed(1)} MB)`);
  line(`Python    : ${cfg.python}`);
  line(`模型端点  : ${cfg.ollama.baseUrl}`);
  line(`模型      : ${cfg.ollama.model}`);
  line(`Piper     : ${cfg.piper.exe}`);
  line(`Node      : ${process.version}`);
  try {
    assertLoopback(cfg.ollama.baseUrl);
    ok('endpoint 回环校验', 'baseUrl 是 127.0.0.1，未发起任何外部请求');
  } catch (error) {
    bad('endpoint 回环校验', error.message);
    return 1;
  }

  // 1) 解析文档 ------------------------------------------------------------
  head('步骤 1/4  解析论文（omnilector，本机 Python）');
  let doc;
  try {
    const t0 = Date.now();
    doc = await runBridge({
      python: cfg.python,
      script: BRIDGE,
      timeoutMs: cfg.timeoutMs,
      payload: { path: args.paper, languages: cfg.languages, layout: cfg.layout, maxPages: cfg.maxPages },
    });
    const meta = doc.meta ?? {};
    ok(
      'ingest',
      `${doc.title} · ${meta.pages} 页 · ${meta.kind} · ${meta.chars} 字 · ${doc.paragraphs.length} 段 · ${seconds(Date.now() - t0)}`,
    );
  } catch (error) {
    bad('ingest', `${error.code ?? 'ERROR'} ${error.message}`);
    return 1;
  }

  const paragraph = pickParagraph(doc.paragraphs);
  if (!paragraph) {
    bad('选段', '没有找到合适的英文段落，换一篇论文试试');
    return 1;
  }
  line(`选中段落  : 第 ${paragraph.index} 段（${paragraph.text.length} 字）`);

  // 2) 翻译 ----------------------------------------------------------------
  head('步骤 2/4  翻译一段（本地 Ollama）');
  try {
    const built = buildPrompt({
      system: TRANSLATE_SYSTEM,
      lead: '把下面这段英文译成学术中文：',
      body: paragraph.text,
      context: doc.title,
      contextLead: '参考信息（只作背景，不要翻译它）：',
      budget: cfg.ollama.maxPromptTokens,
    });
    const t0 = Date.now();
    const reply = await chat({
      baseUrl: cfg.ollama.baseUrl,
      model: cfg.ollama.model,
      messages: [
        { role: 'system', content: built.system },
        { role: 'user', content: built.content },
      ],
      timeoutMs: cfg.ollama.timeoutMs,
      maxOutputTokens: cfg.ollama.maxOutputTokens,
      temperature: cfg.ollama.temperature,
    });
    const actual = reply.usage?.prompt_tokens ?? null;
    line(`译文      : ${stripLabelEcho(reply.content)}`);
    if (actual !== null && actual > cfg.ollama.maxPromptTokens) {
      bad('translate', `实际 prompt ${actual} token 超过 2000 上限`);
    } else {
      ok(
        'translate',
        `${seconds(Date.now() - t0)} · 估算 ${built.promptTokens} / 实际 ${actual ?? '?'} token · 截断=${built.truncated}`,
      );
    }
  } catch (error) {
    bad('translate', `${error.code ?? 'ERROR'} ${error.message}`);
  }

  // 3) 解释术语 ------------------------------------------------------------
  head('步骤 3/4  解释术语（本地 Ollama）');
  try {
    const term = 'multi-head attention';
    const built = buildPrompt({
      system: TERM_SYSTEM,
      lead: '请解释这个术语：',
      body: `「${term}」`,
      context: paragraph.text,
      contextLead: '参考原文（只作背景，不要翻译它）：',
      budget: cfg.ollama.maxPromptTokens,
    });
    const t0 = Date.now();
    const reply = await chat({
      baseUrl: cfg.ollama.baseUrl,
      model: cfg.ollama.model,
      messages: [
        { role: 'system', content: built.system },
        { role: 'user', content: built.content },
      ],
      timeoutMs: cfg.ollama.timeoutMs,
      maxOutputTokens: cfg.ollama.maxOutputTokens,
      temperature: cfg.ollama.temperature,
    });
    const actual = reply.usage?.prompt_tokens ?? null;
    line(`解释      : ${stripLabelEcho(reply.content)}`);
    if (actual !== null && actual > cfg.ollama.maxPromptTokens) {
      bad('explain', `实际 prompt ${actual} token 超过 2000 上限`);
    } else {
      ok('explain', `${seconds(Date.now() - t0)} · 实际 ${actual ?? '?'} token`);
    }
  } catch (error) {
    bad('explain', `${error.code ?? 'ERROR'} ${error.message}`);
  }

  // 4) 摘要 + 朗读 ---------------------------------------------------------
  head('步骤 4/4  导览摘要 + Piper 朗读');
  let summaryText = '';
  try {
    const t0 = Date.now();
    const result = await summarizeDocument({ paragraphs: doc.paragraphs, ollama: cfg.ollama });
    summaryText = result.summary;
    line('');
    line(`【导览摘要】(${result.summary.length} 字)`);
    line(result.summary);
    line('');
    line('关键句：');
    result.keySentences.forEach((item, i) => line(`${i + 1}. （第 ${item.paraIndex} 段）${item.text}`));
    ok(
      'summarize',
      `${result.chunks} 段 · ${result.summary.length} 字 · 单次提示最大 ${result.promptTokensMax} token · ${seconds(Date.now() - t0)}`,
    );

    if (args.noTts) {
      ok('piper', '--no-tts 已跳过');
    } else {
      const tts0 = Date.now();
      const outPath = await reserveAudioPath(cfg.piper.outputDir, 'offline-drill');
      const audio = await synthesize({
        exe: cfg.piper.exe,
        voice: cfg.piper.voice,
        text: summaryText,
        outPath,
        timeoutMs: cfg.piper.timeoutMs,
      });
      ok('piper', `${(audio.bytes / 1024).toFixed(0)} KB · ${seconds(Date.now() - tts0)} · ${audio.path}`);
    }
  } catch (error) {
    bad('summarize/piper', `${error.code ?? 'ERROR'} ${error.message}`);
  }

  head('结果');
  line('步骤'.padEnd(22) + '状态'.padEnd(8) + '说明');
  for (const row of rows) {
    line(String(row.step).padEnd(20) + row.state.padEnd(8) + row.detail);
  }
  line('');
  line(`总耗时: ${seconds(Date.now() - started)}`);
  if (failures === 0) {
    line('OFFLINE PIPELINE: PASS — 整个流程只用了本机 Python、127.0.0.1:11434 和 piper.exe');
    return 0;
  }
  line(`OFFLINE PIPELINE: FAIL — ${failures} 个步骤失败`);
  return 1;
}

main()
  .then((code) => process.exit(code))
  .catch((error) => {
    line(`未捕获错误: ${error?.stack ?? error}`);
    process.exit(1);
  });
