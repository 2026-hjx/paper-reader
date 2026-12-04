/**
 * Map-reduce reading guide for one paper.
 *
 * Every model call stays inside the plugin's prompt budget: the document is cut
 * into paragraph chunks, each chunk yields short notes plus one candidate key
 * sentence, and a final call turns the notes into a 300–500 character guide.
 */
import { chat, clipToTokens, estimateTokens, serialized } from './ollama.js';

/** Prompt tokens of source text per map call (system + instructions need the rest). */
const CHUNK_BUDGET = 1200;
/** Bound the number of map calls so one paper cannot take forever on a laptop GPU. */
const MAX_CHUNKS = 16;
/** Keep one candidate sentence short enough for the merge prompt. */
const CANDIDATE_CHARS = 160;

const MAP_SYSTEM =
  '你是论文速读助手。阅读给定的论文段落，只输出 JSON，不要任何解释。' +
  '格式：{"points":["要点1","要点2"],"keyParaIndex":段号}' +
  ' points 为 2–3 条中文要点，每条不超过 40 字；keyParaIndex 是这些段落中最关键那句话前面的段号（方括号里的数字）。' +
  '只使用段落里出现的信息，不要编造。';

const MERGE_SYSTEM =
  '你是论文导读作者。根据给定的「分段要点」和「候选关键句」写一份中文导览：' +
  '先写一段 300–500 字的连续摘要，按「研究问题 → 方法 → 主要结果 → 意义与局限」组织，' +
  '语言平实，不要分点、不要加标题、不要出现“摘要”二字，只使用给定信息，不要编造。' +
  '然后另起一行写：关键句编号：1,3,5（从候选中挑 3–5 个最能代表全文的编号，用逗号分隔）。' +
  '只输出这两部分，不要输出其它内容。';

function normalizeHeading(text) {
  return text.replace(/^#{1,6}\s*/, '').trim();
}

/** Start at the abstract/introduction, stop before references. */
export function selectReadingRange(paragraphs) {
  let start = 0;
  for (let i = 0; i < paragraphs.length; i += 1) {
    const head = normalizeHeading(paragraphs[i]);
    if (/^(abstract|摘要)\b/i.test(head) || /^1(\.|\s)+introduction\b/i.test(head) || /^引言|^一、引言/.test(head)) {
      start = i;
      break;
    }
  }
  let end = paragraphs.length;
  for (let i = start; i < paragraphs.length; i += 1) {
    const head = normalizeHeading(paragraphs[i]);
    if (/^(references|bibliography|参考文献)\b/i.test(head) || /^acknowledg/i.test(head)) {
      end = i;
      break;
    }
  }
  if (end - start < 3) {
    start = 0;
    end = paragraphs.length;
  }
  return { start, end };
}

export function buildChunks(paragraphs, start, end) {
  const chunks = [];
  let current = [];
  let tokens = 0;
  for (let i = start; i < end; i += 1) {
    const text = paragraphs[i];
    if (!text || !text.trim()) continue;
    const cost = estimateTokens(text) + 8;
    if (current.length && tokens + cost > CHUNK_BUDGET) {
      chunks.push(current);
      current = [];
      tokens = 0;
    }
    current.push({ index: i, text });
    tokens += cost;
    if (chunks.length >= MAX_CHUNKS) break;
  }
  if (current.length && chunks.length < MAX_CHUNKS) chunks.push(current);
  return chunks.slice(0, MAX_CHUNKS);
}

/** Take the first sentence when it fits, so a candidate never ends mid-word. */
function firstSentence(text) {
  const clean = text.replace(/\s+/g, ' ').trim();
  if (clean.length <= CANDIDATE_CHARS) return clean;
  const match = clean.match(/^.{30,240}?[.!?。！？](?=\s|$)/u);
  if (match) return match[0];
  return `${clean.slice(0, CANDIDATE_CHARS)}……`;
}

function parseJsonLoose(text) {
  if (typeof text !== 'string') return null;
  const blocks = [text, ...text.split('```').filter((part) => part.includes('{'))];
  for (const block of blocks) {
    const start = block.indexOf('{');
    const end = block.lastIndexOf('}');
    if (start < 0 || end <= start) continue;
    try {
      return JSON.parse(block.slice(start, end + 1));
    } catch {
      continue;
    }
  }
  return null;
}

function parseMergeReply(text) {
  const idPattern = /关键句(?:编号)?\s*[:：]\s*([0-9,，、\s]+)/;
  const match = text.match(idPattern);
  const ids = match
    ? match[1]
        .split(/[,，、\s]+/)
        .map(Number)
        .filter((value) => Number.isFinite(value))
    : [];
  let body = match ? text.slice(0, match.index) : text;
  body = body
    .replace(/```[a-z]*\s*/gi, '')
    .split('\n')
    .filter((line) => !/^\s*(?:【|#{1,6}\s|摘要[:：]?\s*$|导览摘要)/.test(line))
    .join(' ')
    .replace(/^\s*摘要[:：]\s*/, '')
    .trim();
  return { summary: body, ids };
}

function fitSummary(text) {
  const clean = text.replace(/\s+/g, ' ').trim();
  if (clean.length <= 520) return clean;
  const cut = clean.slice(0, 500);
  const stop = Math.max(cut.lastIndexOf('。'), cut.lastIndexOf('；'), cut.lastIndexOf('. '));
  return `${stop > 200 ? cut.slice(0, stop + 1) : cut}……`;
}

/**
 * @param {object} options
 * @param {string[]} options.paragraphs full paragraph list
 * @param {object} options.ollama provider settings
 * @param {AbortSignal} [options.signal]
 */
export async function summarizeDocument({ paragraphs, ollama, signal }) {
  const started = Date.now();
  const { baseUrl, model, maxPromptTokens, temperature, timeoutMs } = ollama;
  const { start, end } = selectReadingRange(paragraphs);
  const chunks = buildChunks(paragraphs, start, end);
  if (!chunks.length) {
    throw new Error('文档里没有可读的正文段落，无法生成导览摘要');
  }

  let promptTokensMax = 0;
  const notes = [];
  const candidates = [];

  for (const chunk of chunks) {
    const body = chunk.map((p) => `[${p.index}] ${p.text}`).join('\n');
    const user = `段落（每行以 [段号] 开头）：\n${clipToTokens(body, CHUNK_BUDGET)}`;
    const promptTokens = estimateTokens(MAP_SYSTEM) + estimateTokens(user) + 8;
    promptTokensMax = Math.max(promptTokensMax, promptTokens);

    const reply = await serialized(() =>
      chat({
        baseUrl,
        model,
        messages: [
          { role: 'system', content: MAP_SYSTEM },
          { role: 'user', content: user },
        ],
        signal,
        timeoutMs,
        temperature,
        maxOutputTokens: 220,
      }),
    );

    const parsed = parseJsonLoose(reply.content) ?? {};
    const points = Array.isArray(parsed.points)
      ? parsed.points.map((p) => String(p).trim()).filter(Boolean).slice(0, 3)
      : [];
    if (!points.length) {
      points.push(chunk[0].text.slice(0, 120));
    }
    const wanted = Number(parsed.keyParaIndex);
    const hit = chunk.find((p) => p.index === wanted) ?? chunk[0];
    candidates.push({
      id: candidates.length + 1,
      paraIndex: hit.index,
      sentence: firstSentence(hit.text),
    });
    notes.push(`第 ${chunk[0].index}–${chunk[chunk.length - 1].index} 段：${points.join('；')}`);
  }

  const mergeUser = [
    '分段要点：',
    ...notes.map((note) => `- ${note}`),
    '',
    '候选关键句：',
    ...candidates.map((c) => `[${c.id}]（段 ${c.paraIndex}）${c.sentence}`),
  ].join('\n');
  const mergePromptTokens = estimateTokens(MERGE_SYSTEM) + estimateTokens(clipToTokens(mergeUser, 1500)) + 8;
  promptTokensMax = Math.max(promptTokensMax, mergePromptTokens);

  const merged = await serialized(() =>
    chat({
      baseUrl,
      model,
      messages: [
        { role: 'system', content: MERGE_SYSTEM },
        { role: 'user', content: clipToTokens(mergeUser, 1500) },
      ],
      signal,
      timeoutMs,
      temperature,
      maxOutputTokens: 700,
    }),
  );

  const result = parseMergeReply(merged.content);
  let summary = fitSummary(result.summary);
  if (summary.length < 100) {
    // The model failed to produce a usable guide; build one from the chunk notes.
    summary = fitSummary(
      notes.map((note) => note.split('：').slice(1).join('：')).join('；'),
    );
  }

  const wantedIds = result.ids;
  const picked = [];
  for (const id of wantedIds) {
    const candidate = candidates.find((c) => c.id === id);
    if (candidate && !picked.includes(candidate)) picked.push(candidate);
    if (picked.length >= 5) break;
  }
  for (const candidate of candidates) {
    if (picked.length >= 3) break;
    if (!picked.includes(candidate)) picked.push(candidate);
  }

  // Short documents produce few chunks; still give the reader three anchor sentences.
  if (picked.length < 3) {
    const span = Math.max(1, Math.floor((end - start) / 4));
    for (const step of [1, 2, 3]) {
      if (picked.length >= 3) break;
      const index = Math.min(end - 1, start + step * span);
      const text = paragraphs[index];
      if (!text || picked.some((item) => item.paraIndex === index)) continue;
      picked.push({ id: -picked.length, paraIndex: index, sentence: firstSentence(text) });
    }
  }

  return {
    summary,
    keySentences: picked.slice(0, 5).map((c) => ({ text: c.sentence, paraIndex: c.paraIndex })),
    chunks: chunks.length,
    paragraphRange: [start, end - 1],
    promptTokensMax,
    elapsedMs: Date.now() - started,
  };
}
