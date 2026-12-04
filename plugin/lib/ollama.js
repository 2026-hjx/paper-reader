/**
 * Minimal OpenAI-compatible client for the local Ollama endpoint.
 *
 * Deliberately narrow: one loopback base URL, one chat-completions call, a hard
 * prompt-token budget, no streaming, no retries beyond the caller's patience.
 */

/** Reject anything that is not a loopback address before a request is built. */
const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '::1', '[::1]']);

export class OllamaError extends Error {
  constructor(code, message, detail) {
    super(`${code}: ${message}`);
    this.name = 'OllamaError';
    this.code = code;
    this.detail = detail;
  }
}

export function assertLoopback(baseUrl) {
  let url;
  try {
    url = new URL(baseUrl);
  } catch {
    throw new OllamaError('BAD_ENDPOINT', `无法解析模型端点：${baseUrl}`);
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') {
    throw new OllamaError('BAD_ENDPOINT', `模型端点必须使用 http(s)：${baseUrl}`);
  }
  if (!LOOPBACK_HOSTS.has(url.hostname)) {
    throw new OllamaError('NON_LOOPBACK_ENDPOINT', `模型端点必须是回环地址，拒绝访问 ${url.hostname}`);
  }
  return url;
}

const CJK = /[\u3400-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]/;

/**
 * Conservative prompt-token estimate: one token per CJK character, ~3.5 Latin
 * characters per token, plus role/format overhead. Deliberately pessimistic so
 * the 2000-token ceiling holds for the real tokenizer too.
 */
export function estimateTokens(text) {
  if (!text) return 0;
  let cjk = 0;
  let other = 0;
  for (const char of text) {
    if (CJK.test(char)) cjk += 1;
    else other += 1;
  }
  // Measured against qwen2.5's tokenizer: academic English ≈ 5 chars/token,
  // Chinese ≈ 0.75 tokens/char. These constants keep a ~25% safety margin.
  return Math.ceil(cjk * 1.1 + other / 4.0);
}

/** Cut text down to a token budget, keeping a visible marker at the cut. */
export function clipToTokens(text, budget) {
  if (budget <= 0) return '';
  if (estimateTokens(text) <= budget) return text;
  let chars = Math.floor(budget * 1.5);
  while (chars > 0 && estimateTokens(text.slice(0, chars)) > budget) {
    chars = Math.floor(chars * 0.8);
  }
  if (chars === 0) return '';
  return `${text.slice(0, chars)}……（上下文过长已截断）`;
}

/** Per-process serialization: one 7B model on 8 GB VRAM must not run two requests at once. */
let chain = Promise.resolve();

export function serialized(task) {
  const run = chain.then(task, task);
  chain = run.then(
    () => undefined,
    () => undefined,
  );
  return run;
}

function linkSignals(externalSignal, timeoutMs) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const onAbort = () => controller.abort();
  externalSignal?.addEventListener('abort', onAbort, { once: true });
  const dispose = () => {
    clearTimeout(timer);
    externalSignal?.removeEventListener('abort', onAbort);
  };
  return { signal: controller.signal, dispose, timedOut: () => !externalSignal?.aborted };
}

/**
 * One chat completion against the local server.
 *
 * @param {object} options
 * @param {string} options.baseUrl e.g. http://127.0.0.1:11434/v1
 * @param {string} options.model
 * @param {{role: string, content: string}[]} options.messages
 * @param {AbortSignal} [options.signal]
 * @param {number} [options.timeoutMs]
 * @param {number} [options.maxOutputTokens]
 * @param {number} [options.temperature]
 * @returns {Promise<{content: string, model: string, usage: object|null, elapsedMs: number}>}
 */
export async function chat({
  baseUrl,
  model,
  messages,
  signal,
  timeoutMs = 180000,
  maxOutputTokens = 400,
  temperature = 0.2,
}) {
  const url = assertLoopback(baseUrl);
  const endpoint = new URL('chat/completions', url.href.replace(/\/?$/, '/')).href;
  const started = Date.now();
  const link = linkSignals(signal, timeoutMs);

  let response;
  try {
    response = await fetch(endpoint, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({
        model,
        messages,
        temperature,
        max_tokens: maxOutputTokens,
        stream: false,
      }),
      signal: link.signal,
    });
  } catch (error) {
    link.dispose();
    if (signal?.aborted) {
      const aborted = new Error('模型调用已取消');
      aborted.name = 'AbortError';
      throw aborted;
    }
    if (link.timedOut() && error?.name === 'AbortError') {
      throw new OllamaError('OLLAMA_TIMEOUT', `本地模型 ${Math.round(timeoutMs / 1000)}s 内没有响应`);
    }
    throw new OllamaError(
      'OLLAMA_UNREACHABLE',
      `连接不上本地模型端点 ${endpoint}（Ollama 是否在运行？）`,
      String(error?.message ?? error),
    );
  }
  link.dispose();

  const raw = await response.text();
  if (!response.ok) {
    throw new OllamaError(
      `OLLAMA_HTTP_${response.status}`,
      `本地模型返回 ${response.status}`,
      raw.slice(0, 400),
    );
  }

  let payload;
  try {
    payload = JSON.parse(raw);
  } catch {
    throw new OllamaError('OLLAMA_BAD_RESPONSE', '本地模型返回的不是 JSON', raw.slice(0, 300));
  }

  const content = payload?.choices?.[0]?.message?.content;
  if (typeof content !== 'string' || !content.trim()) {
    throw new OllamaError('OLLAMA_EMPTY', '本地模型返回了空内容', raw.slice(0, 300));
  }

  return {
    content: content.trim(),
    model: payload.model ?? model,
    usage: payload.usage ?? null,
    elapsedMs: Date.now() - started,
  };
}
