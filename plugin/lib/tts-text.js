/**
 * Turn a Chinese reading guide into something a Mandarin-only Piper voice can
 * say well.
 *
 * The zh_CN voices are trained on Mandarin; Latin letters come out as garbled
 * spellings and dense punctuation makes the prosody lurch. So we: strip Markdown,
 * speak common technical terms with their established Chinese names, drop what is
 * left of the Latin script, and feed Piper short sentences with a real pause
 * between them.
 */

/** Technical terms whose Chinese names are unambiguous enough to speak. */
export const DEFAULT_GLOSSARY = {
  transformer: '变换器',
  'self-attention': '自注意力',
  'multi-head': '多头',
  attention: '注意力',
  bleu: '布鲁',
  rnn: '循环神经网络',
  lstm: '长短期记忆网络',
  cnn: '卷积神经网络',
  gpu: '显卡',
  cpu: '处理器',
  api: '接口',
  dropout: '随机失活',
  softmax: '归一化指数',
  embedding: '词嵌入',
  embeddings: '词嵌入',
  token: '词元',
  tokens: '词元',
  'beam search': '束搜索',
  'label smoothing': '标签平滑',
  'fine-tuning': '微调',
  baseline: '基线',
  encoder: '编码器',
  decoder: '解码器',
  sota: '最先进水平',
  adam: '亚当优化器',
  'o(n)': '时间复杂度 n',
  qwen: '通义千问',
};

const GREEK = {
  α: '阿尔法', β: '贝塔', γ: '伽马', δ: '德尔塔', ε: '艾普西龙',
  λ: '拉姆达', θ: '西塔', σ: '西格玛', μ: '缪', π: '派', Δ: '德尔塔',
};

function stripMarkup(text) {
  return text
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/`([^`]*)`/g, '$1')
    .replace(/\|.*\|/g, ' ') // table rows
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/https?:\/\/\S+/g, ' ')
    .replace(/^[ \t]*#{1,6}[ \t]*/gm, '')
    .replace(/^[ \t]*[-*+][ \t]+/gm, '')
    .replace(/^[ \t]*\d+[.)][ \t]+/gm, '')
    .replace(/[*_~]{1,3}/g, '')
    .replace(/[ \t]+/g, ' ');
}

function mathToWords(text) {
  return text
    .replace(/O\(\s*n\s*log\s*n\s*\)/gi, '线性对数复杂度')
    .replace(/O\(\s*n\s*\^\s*2\s*\)/gi, '平方复杂度')
    .replace(/O\(\s*n\s*²\s*\)/gi, '平方复杂度')
    .replace(/O\(\s*n\s*\)/gi, '线性复杂度')
    .replace(/O\(\s*1\s*\)/gi, '常数复杂度')
    .replace(/O\(([^()]{1,16})\)/gi, '复杂度 $1')
    .replace(/\^2/g, '平方')
    .replace(/\^3/g, '立方')
    .replace(/[\u2264\u2265]/g, '不等号');
}

/** Number+unit pairs that would otherwise lose their unit to the Latin filter. */
function unitsToWords(text) {
  return text
    .replace(/(\d+(?:\.\d+)?)\s*B\b/g, '$1十亿')
    .replace(/(\d+(?:\.\d+)?)\s*GB\b/gi, '$1吉字节')
    .replace(/(\d+(?:\.\d+)?)\s*MB\b/gi, '$1兆字节')
    .replace(/(\d+(?:\.\d+)?)\s*KB\b/gi, '$1千字节')
    .replace(/(\d+(?:\.\d+)?)\s*ms\b/gi, '$1毫秒')
    .replace(/(\d+(?:\.\d+)?)\s*s\b(?![\w])/gi, '$1秒')
    .replace(/(\d+(?:\.\d+)?)\s*%/g, '百分之$1');
}

function applyGlossary(text, glossary) {
  let result = text;
  const keys = Object.keys(glossary).sort((a, b) => b.length - a.length);
  for (const key of keys) {
    // Latin terms: whole-word, case-insensitive. CJK keys: plain substring.
    const pattern = /^[a-z0-9 ().-]+$/i.test(key)
      ? new RegExp(`\\b${key.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\b`, 'gi')
      : new RegExp(key.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'g');
    result = result.replace(pattern, glossary[key]);
  }
  return result;
}

function replaceGreek(text) {
  let result = text;
  for (const [symbol, name] of Object.entries(GREEK)) {
    result = result.split(symbol).join(name);
  }
  return result;
}

/**
 * @param {string} raw summary or any prose
 * @param {object} [options]
 * @param {Record<string,string>} [options.glossary]
 * @param {'skip'|'keep'} [options.latinPolicy] what to do with unmapped Latin words
 * @param {number} [options.maxChars] hard cap on spoken characters
 * @returns {{text: string, sentences: string[], dropped: string[]}}
 */
export function prepareSpeech(raw, options = {}) {
  const glossary = { ...DEFAULT_GLOSSARY, ...(options.glossary ?? {}) };
  const latinPolicy = options.latinPolicy ?? 'skip';
  const maxChars = options.maxChars ?? 900;

  let text = stripMarkup(String(raw ?? ''));
  text = mathToWords(text);
  text = unitsToWords(text);
  text = replaceGreek(text);
  text = applyGlossary(text, glossary);

  const dropped = [];
  if (latinPolicy === 'skip') {
    text = text.replace(/[A-Za-z][A-Za-z0-9'’.-]*/g, (match) => {
      if (match.length > 1) dropped.push(match);
      return ' ';
    });
  }

  text = text
    .replace(/[（）()]/g, ' ') // parentheses only held the English term
    .replace(/[【】\[\]{}<>]/g, ' ')
    .replace(/[、，,]+\s*/g, '，')
    .replace(/[。；;]+\s*/g, '。')
    .replace(/\s*([，。！？])\s*/g, '$1')
    .replace(/\.\s+/g, '。')
    .replace(/([。！？])(?=[^。！？])/g, '$1\n') // one sentence per line
    .replace(/(?<=[\u3400-\u9fff])[ \t]+(?=[\u3400-\u9fff])/g, '') // no spaces inside Chinese
    .replace(/(?<=\d)[ \t]+(?=[\u3400-\u9fff])/g, '') // "7 模型" -> "7模型"
    .replace(/[ \t]+/g, ' ')
    .replace(/\n{2,}/g, '\n')
    .trim();

  if (text.length > maxChars) {
    const cut = text.slice(0, maxChars);
    const stop = Math.max(cut.lastIndexOf('。'), cut.lastIndexOf('\n'));
    text = stop > maxChars * 0.5 ? cut.slice(0, stop + 1) : cut;
  }

  // Keep lines long enough to carry a melody; merge orphans into the next line.
  const raw_sentences = text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);
  const sentences = [];
  for (const line of raw_sentences) {
    if (sentences.length && (line.length < 6 || sentences[sentences.length - 1].length < 6)) {
      sentences[sentences.length - 1] = `${sentences[sentences.length - 1]}${line}`;
    } else {
      sentences.push(line);
    }
  }

  return {
    text: sentences.join('\n'),
    sentences,
    dropped: [...new Set(dropped)].slice(0, 20),
  };
}
