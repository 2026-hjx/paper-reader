import { createHash } from 'node:crypto';
import { extname } from 'node:path';
import { stat } from 'node:fs/promises';
import { homedir } from 'node:os';
import { fileURLToPath } from 'node:url';

import { BridgeError, runBridge } from './lib/bridge.js';
import { recallDocument, rememberDocument } from './lib/doc-cache.js';
import { OllamaError, chat, clipToTokens, estimateTokens, serialized } from './lib/ollama.js';
import { reserveAudioPath, synthesize } from './lib/piper.js';
import { summarizeDocument } from './lib/summarize.js';
import { prepareSpeech } from './lib/tts-text.js';

export const name = 'paper-reader';
export const inject = ['tools'];

/**
 * Defaults chosen for one 8 GB laptop GPU and a fully offline workstation.
 *
 * Every machine-specific path comes from an environment variable first, so a
 * clone on another computer only needs those variables (or a config override)
 * instead of editing source. The literals are the fallback for this machine.
 */
const envOr = (name, fallback) => (process.env[name]?.trim() ? process.env[name].trim() : fallback);

export const DEFAULTS = {
  /** Interpreter that has omnilector installed. */
  python: envOr('PAPER_READER_PYTHON', 'D:\\python\\python.exe'),
  /** OCR language pack; Chinese papers with English terms are handled by "zh". */
  languages: 'zh',
  /** Ask omnilector for layout/table analysis (works offline from the packaged models). */
  layout: true,
  /** Guard against handing a whole book to a CPU OCR pass. */
  maxPages: 80,
  /** OCR on CPU needs room: ~8 s per scanned page in the reference run. */
  timeoutMs: 600000,
  /** Characters of Markdown shown to the model before truncation. */
  previewHead: 6000,
  previewTail: 1200,
  /** Hard cap on paragraphs returned in the canonical value. */
  maxParagraphs: 600,
  /** Local model provider: loopback only, 7B Q4_K_M, 2000-token prompt ceiling. */
  ollama: {
    baseUrl: 'http://127.0.0.1:11434/v1',
    model: 'qwen2.5:7b',
    maxPromptTokens: 2000,
    temperature: 0.2,
    timeoutMs: 180000,
    maxOutputTokens: 500,
  },
  /** Local Piper voice for the spoken reading guide. */
  piper: {
    exe: envOr('PAPER_READER_PIPER_EXE', 'D:\\piper_windows_amd64\\piper\\piper.exe'),
    voice: envOr('PAPER_READER_PIPER_VOICE', 'D:\\piper_windows_amd64\\piper\\zh_CN-huayan-medium.onnx'),
    outputDir: envOr('PAPER_READER_AUDIO_DIR', 'D:\\paper-reader-audio'),
    timeoutMs: 120000,
    /** Slightly slower than native speed reads better for technical prose. */
    lengthScale: 1.02,
    /** Longer pause between sentences keeps the summary from running together. */
    sentenceSilence: 0.35,
    noiseW: 0.8,
    /** Unmapped English words are dropped: the Mandarin voice cannot say them. */
    latinPolicy: 'skip',
    maxChars: 900,
    glossary: {},
  },
};

const BRIDGE_SCRIPT = fileURLToPath(new URL('./python/omnilector_bridge.py', import.meta.url));
const SUPPORTED_EXTENSIONS = new Set(['.pdf', '.docx', '.doc', '.png', '.jpg', '.jpeg', '.webp', '.tif', '.tiff']);

/**
 * Expand `${VAR}`, `%VAR%` and a leading `~` in a configured path.
 * An unset variable collapses to an empty string, so the default applies.
 */
export function expandPath(value, fallback) {
  if (typeof value !== 'string' || !value.trim()) return fallback;
  const expanded = value
    .replace(/\$\{([A-Za-z_][A-Za-z0-9_]*)\}/g, (_match, name) => process.env[name] ?? '')
    .replace(/%([A-Za-z_][A-Za-z0-9_]*)%/g, (_match, name) => process.env[name] ?? '')
    .replace(/^~(?=$|[\\/])/, homedir());
  const trimmed = expanded.trim();
  return trimmed || fallback;
}

function resolveConfig(config) {
  const given = config ?? {};
  const givenPiper = given.piper ?? {};
  return {
    ...DEFAULTS,
    ...given,
    python: expandPath(given.python, DEFAULTS.python),
    ollama: { ...DEFAULTS.ollama, ...(given.ollama ?? {}) },
    piper: {
      ...DEFAULTS.piper,
      ...givenPiper,
      exe: expandPath(givenPiper.exe, DEFAULTS.piper.exe),
      voice: expandPath(givenPiper.voice, DEFAULTS.piper.voice),
      outputDir: expandPath(givenPiper.outputDir, DEFAULTS.piper.outputDir),
    },
  };
}

function docIdFor(absPath, info) {
  return createHash('sha1')
    .update(`${absPath.toLowerCase()}|${info.size}|${Math.floor(info.mtimeMs)}`)
    .digest('hex')
    .slice(0, 12);
}

function truncate(text, head, tail) {
  if (text.length <= head + tail) return { text, truncated: false };
  const omitted = text.length - head - tail;
  return {
    text: `${text.slice(0, head)}\n\n……（此处省略 ${omitted.toLocaleString('zh-CN')} 字，完整正文已按 docId 缓存）……\n\n${text.slice(-tail)}`,
    truncated: true,
  };
}

function describeStats(stats) {
  const parts = [String(stats.kind).toUpperCase(), `${stats.pages} 页`];
  if (stats.methods.length) parts.push(stats.methods.join('/'));
  parts.push(`${stats.chars.toLocaleString('zh-CN')} 字`);
  parts.push(`${(stats.elapsedMs / 1000).toFixed(1)} s`);
  return parts.join(' · ');
}

const OUTPUT_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    docId: { type: 'string' },
    title: { type: 'string' },
    path: { type: 'string' },
    markdown: { type: 'string' },
    paragraphs: { type: 'array', items: { type: 'string' } },
    paragraphCount: { type: 'integer' },
    paragraphsTruncated: { type: 'boolean' },
    stats: {
      type: 'object',
      additionalProperties: false,
      properties: {
        kind: { type: 'string' },
        pages: { type: 'integer' },
        methods: { type: 'array', items: { type: 'string' } },
        engines: { type: 'array', items: { type: 'string' } },
        chars: { type: 'integer' },
        elapsedMs: { type: 'integer' },
        warnings: { type: 'array', items: { type: 'string' } },
      },
      required: ['kind', 'pages', 'methods', 'engines', 'chars', 'elapsedMs', 'warnings'],
    },
  },
  required: [
    'docId',
    'title',
    'path',
    'markdown',
    'paragraphs',
    'paragraphCount',
    'paragraphsTruncated',
    'stats',
  ],
};

/**
 * Assemble one prompt under the configured token ceiling.
 * The term/text is never dropped; context and body are clipped first.
 */
export function buildPrompt({ system, lead, body, context, budget, contextLead = '【上下文】' }) {
  const fixed = estimateTokens(system) + estimateTokens(lead) + 16;
  let remaining = budget - fixed;
  if (remaining <= 0) {
    throw new OllamaError('PROMPT_TOO_LARGE', `系统提示已用尽 ${budget} token 预算`);
  }

  let usedContext = '';
  if (context && context.trim()) {
    const contextBudget = Math.max(60, Math.floor(remaining * 0.4));
    usedContext = clipToTokens(context.trim(), contextBudget);
    remaining -= estimateTokens(usedContext) + 8;
  }
  if (remaining <= 0) {
    throw new OllamaError('PROMPT_TOO_LARGE', '上下文过长，压缩后已没有正文预算');
  }

  const usedBody = clipToTokens(body.trim(), remaining);
  if (!usedBody.trim()) {
    throw new OllamaError('PROMPT_TOO_LARGE', `内容无法压缩到 ${budget} token 以内，请分段调用`);
  }

  // The payload goes last: a trailing context block invites the model to "continue" it.
  const content = usedContext
    ? `${contextLead}\n${usedContext}\n\n${lead}\n${usedBody}`
    : `${lead}\n${usedBody}`;

  return {
    system,
    content,
    promptTokens: estimateTokens(system) + estimateTokens(content) + 8,
    truncated: usedBody.trim() !== body.trim(),
  };
}

const MAX_TRANSLATE_CHARS = 6000;

/** System prompt shared by the tool registration and the standalone offline drill. */
export const TERM_SYSTEM =
  '你是论文精读助手。用户会给出一个术语，可能还附上它所在的原文。只解释这个术语，不要翻译或复述原文。' +
  '你先用一句话给出准确定义（直接开始解释，不要重复术语本身），再说明它在这篇论文里起什么作用、解决了什么问题。' +
  '不要编造论文里没有的结论，控制在 250 字以内。';

export const TRANSLATE_SYSTEM =
  '你是学术翻译，把用户给出的英文论文段落译成规范的学术中文。只翻译该段落，不要翻译或复述参考信息。' +
  '模型名、方法名（如 Transformer）保留英文；专业术语首次出现时在中文之后用括号标注英文原词，例如“注意力机制（attention）”。' +
  '保留公式、符号与引用编号。不要添加解释、总结或英文原文，只输出中文译文。';

/** Small models sometimes replay the prompt's label line; drop it from the answer. */
export function stripLabelEcho(text) {
  const cleaned = text
    .trim()
    .replace(/^(?:【[^】\n]{1,10}】[^\n]*\n+)+/u, '')
    .replace(/^(?:原文|译文|术语|解释|翻译)\s*[：:]\s*/u, '')
    .trim();
  return cleaned || text.trim();
}

function registerLlmTools(ctx, config) {
  const { baseUrl, model, maxPromptTokens, temperature, timeoutMs, maxOutputTokens } = config.ollama;

  const runLocal = (messages, exec) =>
    serialized(() =>
      chat({
        baseUrl,
        model,
        messages,
        signal: exec.signal,
        timeoutMs,
        maxOutputTokens,
        temperature,
      }),
    );

  ctx.tools.register({
    name: 'explain_term',
    description:
      '用本地模型（qwen2.5:7b）解释论文里的一个术语：一句话定义 + 它在这篇论文语境中的作用。' +
      '可附上该术语所在的段落作为 context，解释会更贴合原文。全程离线。',
    parameters: {
      type: 'object',
      additionalProperties: false,
      properties: {
        term: { type: 'string', description: '要解释的术语或短语，例如 self-attention、BLEU' },
        context: { type: 'string', description: '可选：术语所在的原文段落（中英文均可）' },
      },
      required: ['term'],
    },
    output: {
      schema: {
        type: 'object',
        additionalProperties: false,
        properties: {
          term: { type: 'string' },
          explanation: { type: 'string' },
          model: { type: 'string' },
          promptTokens: { type: 'integer' },
          elapsedMs: { type: 'integer' },
          truncated: { type: 'boolean' },
        },
        required: ['term', 'explanation', 'model', 'promptTokens', 'elapsedMs', 'truncated'],
      },
      render: (_args, value) => [
        {
          type: 'text',
          text: `**${value.term}**\n\n${value.explanation}\n\n— 本地 ${value.model} · 约 ${value.promptTokens} token 提示 · ${(value.elapsedMs / 1000).toFixed(1)} s`,
        },
      ],
    },
    async execute(args, exec) {
      const term = typeof args?.term === 'string' ? args.term.trim() : '';
      if (!term) throw new OllamaError('INVALID_ARGS', 'term 不能为空');
      if (term.length > 300) throw new OllamaError('INVALID_ARGS', 'term 太长，请只给术语本身');

      const built = buildPrompt({
        system: TERM_SYSTEM,
        lead: '请解释这个术语：',
        body: `「${term}」`,
        context: args.context,
        contextLead: '参考原文（只作背景，不要翻译它）：',
        budget: maxPromptTokens,
      });

      const reply = await runLocal(
        [
          { role: 'system', content: built.system },
          { role: 'user', content: built.content },
        ],
        exec,
      );

      return {
        term,
        explanation: stripLabelEcho(reply.content),
        model: reply.model,
        promptTokens: built.promptTokens,
        elapsedMs: reply.elapsedMs,
        truncated: built.truncated,
      };
    },
  });

  ctx.tools.register({
    name: 'translate_to_zh',
    description:
      '用本地模型把一段英文（或其它语言）论文内容译成学术中文，保留术语英文原词与公式、引用编号。' +
      '一次调用只处理一段（建议 ≤1500 字），长文请按段落多次调用。全程离线。',
    parameters: {
      type: 'object',
      additionalProperties: false,
      properties: {
        text: { type: 'string', description: '要翻译的段落原文' },
        context: { type: 'string', description: '可选：论文标题或小节名，帮助统一术语译法' },
      },
      required: ['text'],
    },
    output: {
      schema: {
        type: 'object',
        additionalProperties: false,
        properties: {
          translation: { type: 'string' },
          model: { type: 'string' },
          sourceChars: { type: 'integer' },
          promptTokens: { type: 'integer' },
          elapsedMs: { type: 'integer' },
          truncated: { type: 'boolean' },
        },
        required: ['translation', 'model', 'sourceChars', 'promptTokens', 'elapsedMs', 'truncated'],
      },
      render: (_args, value) => [
        {
          type: 'text',
          text: `${value.translation}\n\n— 本地 ${value.model} · ${value.sourceChars} 字原文 · 约 ${value.promptTokens} token 提示 · ${(value.elapsedMs / 1000).toFixed(1)} s`,
        },
      ],
    },
    async execute(args, exec) {
      const text = typeof args?.text === 'string' ? args.text.trim() : '';
      if (!text) throw new OllamaError('INVALID_ARGS', 'text 不能为空');
      if (text.length > MAX_TRANSLATE_CHARS) {
        throw new OllamaError(
          'PROMPT_TOO_LARGE',
          `一次最多翻译 ${MAX_TRANSLATE_CHARS} 字，当前 ${text.length} 字；请按段落分段调用`,
        );
      }

      const built = buildPrompt({
        system: TRANSLATE_SYSTEM,
        lead: '把下面这段英文译成学术中文：',
        body: text,
        context: args.context,
        contextLead: '参考信息（只作背景，不要翻译它）：',
        budget: maxPromptTokens,
      });

      const reply = await runLocal(
        [
          { role: 'system', content: built.system },
          { role: 'user', content: built.content },
        ],
        exec,
      );

      return {
        translation: stripLabelEcho(reply.content),
        model: reply.model,
        sourceChars: text.length,
        promptTokens: built.promptTokens,
        elapsedMs: reply.elapsedMs,
        truncated: built.truncated,
      };
    },
  });
}

/** Fallback paragraph split when the caller supplies raw Markdown instead of a docId. */
function paragraphsFromMarkdown(markdown) {
  return markdown
    .split(/\n\s*\n/)
    .map((block) => block.trim())
    .filter((block) => block && !block.startsWith('|'));
}

function registerSummaryTool(ctx, config) {
  ctx.tools.register({
    name: 'summarize_for_reading',
    description:
      '为一整篇论文生成 300–500 字的中文前文导览摘要，并返回 3–5 个关键句及其段落索引（paraIndex）。' +
      '把 ingest_document 返回的 docId 传进来最省事；也可以用 markdown 直接给全文。' +
      '摘要生成后会自动用本机 Piper 合成一段 wav（只朗读摘要，不读全文）。全程离线。',
    parameters: {
      type: 'object',
      additionalProperties: false,
      properties: {
        docId: { type: 'string', description: 'ingest_document 返回的 docId（推荐）' },
        markdown: { type: 'string', description: '或者直接给出论文的 Markdown 全文' },
      },
    },
    output: {
      schema: {
        type: 'object',
        additionalProperties: false,
        properties: {
          summary: { type: 'string' },
          summaryChars: { type: 'integer' },
          keySentences: {
            type: 'array',
            items: {
              type: 'object',
              additionalProperties: false,
              properties: {
                text: { type: 'string' },
                paraIndex: { type: 'integer' },
              },
              required: ['text', 'paraIndex'],
            },
          },
          audioPath: { type: 'string' },
          audioBytes: { type: 'integer' },
          audioError: { type: 'string' },
          spokenText: { type: 'string' },
          model: { type: 'string' },
          chunks: { type: 'integer' },
          promptTokensMax: { type: 'integer' },
          elapsedMs: { type: 'integer' },
        },
        required: [
          'summary',
          'summaryChars',
          'keySentences',
          'audioPath',
          'audioBytes',
          'audioError',
          'spokenText',
          'model',
          'chunks',
          'promptTokensMax',
          'elapsedMs',
        ],
      },
      render: (_args, value) => {
        const lines = [`【导览摘要】(${value.summaryChars} 字)`, value.summary, '', '关键句：'];
        value.keySentences.forEach((item, i) => {
          lines.push(`${i + 1}. （第 ${item.paraIndex} 段）${item.text}`);
        });
        lines.push('');
        if (value.audioPath) {
          const spoken = value.spokenText.replace(/\n/g, ' ');
          lines.push(`朗读文本：${spoken.slice(0, 80)}${spoken.length > 80 ? '…' : ''}`);
          lines.push(`🔊 朗读已生成：${value.audioPath}（${(value.audioBytes / 1024).toFixed(0)} KB）`);
        } else {
          lines.push(`🔇 朗读未生成：${value.audioError || '未配置 Piper'}`);
        }
        lines.push(
          `— 本地 ${value.model} · ${value.chunks} 个分段 · 单次提示最大 ${value.promptTokensMax} token · ${(value.elapsedMs / 1000).toFixed(1)} s`,
        );
        return [{ type: 'text', text: lines.join('\n') }];
      },
    },
    async execute(args, exec) {
      const docId = typeof args?.docId === 'string' ? args.docId.trim() : '';
      const markdown = typeof args?.markdown === 'string' ? args.markdown : '';

      let source;
      if (docId) {
        source = recallDocument(docId);
        if (!source) {
          throw new OllamaError(
            'DOC_NOT_CACHED',
            `docId ${docId} 已不在缓存里（最多保留 8 篇），请重新调用 ingest_document 后再摘要`,
          );
        }
      } else if (markdown.trim()) {
        source = {
          docId: `md-${createHash('sha1').update(markdown).digest('hex').slice(0, 8)}`,
          title: '',
          markdown,
          paragraphs: paragraphsFromMarkdown(markdown),
        };
      } else {
        throw new OllamaError('INVALID_ARGS', '需要 docId 或 markdown 其中之一');
      }

      if (!source.paragraphs?.length) {
        throw new OllamaError('NO_TEXT', '这篇文档没有可供摘要的正文段落');
      }

      const result = await summarizeDocument({
        paragraphs: source.paragraphs,
        ollama: config.ollama,
        signal: exec.signal,
      });

      // TTS post-processing hook: the guide is spoken, the paper is not.
      const speech = prepareSpeech(result.summary, {
        glossary: config.piper.glossary,
        latinPolicy: config.piper.latinPolicy,
        maxChars: config.piper.maxChars,
      });
      let audioPath = '';
      let audioBytes = 0;
      let audioError = '';
      try {
        const outPath = await reserveAudioPath(config.piper.outputDir, source.docId);
        const audio = await synthesize({
          exe: config.piper.exe,
          voice: config.piper.voice,
          text: speech.text,
          outPath,
          signal: exec.signal,
          timeoutMs: config.piper.timeoutMs,
          lengthScale: config.piper.lengthScale,
          sentenceSilence: config.piper.sentenceSilence,
          noiseW: config.piper.noiseW,
        });
        audioPath = audio.path;
        audioBytes = audio.bytes;
      } catch (error) {
        if (error?.name === 'AbortError') throw error;
        audioError = `${error?.code ?? 'TTS_FAILED'}: ${error?.message ?? String(error)}`;
      }

      return {
        summary: result.summary,
        summaryChars: result.summary.length,
        keySentences: result.keySentences,
        audioPath,
        audioBytes,
        audioError,
        spokenText: speech.text,
        model: config.ollama.model,
        chunks: result.chunks,
        promptTokensMax: result.promptTokensMax,
        elapsedMs: result.elapsedMs,
      };
    },
  });
}

export function apply(ctx, configInput) {
  const config = resolveConfig(configInput);

  ctx.tools.register({
    name: 'ingest_document',
    description:
      '把一个本地文档（Word .docx、文字版 PDF、扫描版 PDF、图片 .jpg/.png）转换成带结构标记的 Markdown 和段落数组。' +
      '全部在本机 omnilector 上离线完成，不联网；扫描件逐页 OCR 需要数秒到数十秒。' +
      '返回的 docId 可交给 summarize_for_reading 复用完整正文。',
    parameters: {
      type: 'object',
      additionalProperties: false,
      properties: {
        path: {
          type: 'string',
          description: '文档的绝对路径，例如 D:\\papers\\attention.pdf',
        },
      },
      required: ['path'],
    },
    output: {
      schema: OUTPUT_SCHEMA,
      render: (_args, value) => {
        const preview = truncate(value.markdown, config.previewHead, config.previewTail);
        const lines = [
          `# ${value.title}`,
          `docId: ${value.docId} · ${describeStats(value.stats)} · ${value.paragraphCount} 段`,
        ];
        if (value.stats.warnings.length) lines.push(`提示: ${value.stats.warnings.join('; ')}`);
        if (value.paragraphsTruncated) lines.push(`注意: 只保留了前 ${value.paragraphCount} 段。`);
        lines.push('', preview.text);
        return [{ type: 'text', text: lines.join('\n') }];
      },
    },
    presentCall: (args) => ({
      card: 'generic',
      title: '解析文档',
      kind: 'read',
      rawInput: args?.path,
      locations: args?.path ? [{ path: args.path }] : undefined,
    }),
    async execute(args, exec) {
      const target = typeof args?.path === 'string' ? args.path.trim() : '';
      if (!target) {
        throw new BridgeError('INVALID_ARGS', 'path 不能为空');
      }
      if (!/^[a-zA-Z]:[\\/]/.test(target) && !target.startsWith('\\\\')) {
        throw new BridgeError('INVALID_ARGS', 'path 必须是绝对路径');
      }

      let info;
      try {
        info = await stat(target);
      } catch {
        throw new BridgeError('FILE_NOT_FOUND', `找不到文件：${target}`);
      }
      if (!info.isFile()) {
        throw new BridgeError('NOT_A_FILE', `不是文件：${target}`);
      }
      const ext = extname(target).toLowerCase();
      if (!SUPPORTED_EXTENSIONS.has(ext)) {
        throw new BridgeError(
          'UNSUPPORTED_FORMAT',
          `暂不支持 ${ext || '无扩展名'}；支持 .docx / .pdf / .png / .jpg / .webp / .tif`,
        );
      }

      const reply = await runBridge({
        python: config.python,
        script: BRIDGE_SCRIPT,
        signal: exec.signal,
        timeoutMs: config.timeoutMs,
        payload: {
          path: target,
          languages: config.languages,
          layout: config.layout,
          maxPages: config.maxPages,
        },
      });

      const allParagraphs = Array.isArray(reply.paragraphs) ? reply.paragraphs : [];
      const docId = docIdFor(target, info);
      rememberDocument({
        docId,
        path: target,
        title: reply.title ?? '',
        markdown: reply.markdown ?? '',
        paragraphs: allParagraphs,
        stats: reply.meta ?? {},
      });

      return {
        docId,
        title: reply.title ?? '',
        path: target,
        markdown: reply.markdown ?? '',
        paragraphs: allParagraphs.slice(0, config.maxParagraphs),
        paragraphCount: allParagraphs.length,
        paragraphsTruncated: allParagraphs.length > config.maxParagraphs,
        stats: {
          kind: String(reply.meta?.kind ?? 'unknown'),
          pages: Number(reply.meta?.pages ?? 0),
          methods: (reply.meta?.methods ?? []).map(String),
          engines: (reply.meta?.engines ?? []).map(String),
          chars: Number(reply.meta?.chars ?? (reply.markdown ?? '').length),
          elapsedMs: Number(reply.meta?.elapsedMs ?? 0),
          warnings: (reply.meta?.warnings ?? []).map(String),
        },
      };
    },
  });

  // Phase 3 will read the full document back from this cache by docId.
  void recallDocument;

  registerLlmTools(ctx, config);
  registerSummaryTool(ctx, config);
}
