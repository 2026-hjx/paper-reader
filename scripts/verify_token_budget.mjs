/**
 * Verify the 2000-token prompt ceiling against the real tokenizer.
 * Ollama reports usage.prompt_tokens, so we can compare the estimator + clipper
 * with the provider's own count instead of trusting the estimate.
 */
import { chat, clipToTokens, estimateTokens } from '../plugin/lib/ollama.js';

const baseUrl = 'http://127.0.0.1:11434/v1';
const budget = 2000;
const system =
  '你是学术翻译。把给定段落译成准确、通顺的学术中文：专业术语首次出现时保留英文原词并加括号，保留公式、符号与引用编号，不添加解释或总结。只输出译文。';

const en = (
  'The Transformer follows this overall architecture using stacked self-attention and point-wise, ' +
  'fully connected layers for both the encoder and decoder. Each layer has two sub-layers. The first ' +
  'is a multi-head self-attention mechanism, and the second is a simple, position-wise fully connected ' +
  'feed-forward network. A residual connection is employed around each of the two sub-layers, followed ' +
  'by layer normalization. '
).repeat(12);

const zh = (
  '本文提出了一种完全基于注意力机制的序列转换模型，摒弃了循环与卷积结构。编码器和解码器均由六层堆叠而成，' +
  '每层包含多头自注意力与前馈网络两个子层，并在每个子层后使用残差连接与层归一化。'
).repeat(12);

function assemble(text) {
  const fixed = estimateTokens(system) + estimateTokens('原文：') + 16;
  const remaining = budget - fixed;
  const clipped = clipToTokens(text, remaining);
  return { clipped, total: estimateTokens(system) + estimateTokens(`原文：\n${clipped}`) + 8 };
}

for (const [label, text] of [
  ['英文', en],
  ['中文', zh],
]) {
  const { clipped, total } = assemble(text);
  const reply = await chat({
    baseUrl,
    model: 'qwen2.5:7b',
    messages: [
      { role: 'system', content: system },
      { role: 'user', content: `原文：\n${clipped}` },
    ],
    maxOutputTokens: 160,
  });
  console.log(
    `${label}: 原文 ${text.length} 字 -> 送审 ${clipped.length} 字 | 估算 ${total} token | 实际 ${reply.usage?.prompt_tokens} token | 截断=${clipped !== text} | ${reply.elapsedMs} ms`,
  );
  console.log(`   预算占用 ${((reply.usage?.prompt_tokens ?? 0) / budget * 100).toFixed(0)}%，${reply.usage?.prompt_tokens <= budget ? '在 2000 以内 ✔' : '超限 ✘'}`);
}
