# Phase 2 — explain_term + translate_to_zh

状态：**两个工具已注册、已激活、已用真实论文段落验证。**

## 1. 新增代码

```
paper-reader/plugin/lib/ollama.js     # 回环校验 + token 预算 + 串行队列 + fetch 客户端
paper-reader/plugin/index.js          # explain_term / translate_to_zh 注册
```

## 2. 硬约束是怎么落地的

| 约束 | 实现 |
|---|---|
| 只走 `127.0.0.1:11434` | `assertLoopback()` 解析 URL，主机名不在 `{127.0.0.1, localhost, ::1}` 直接抛 `NON_LOOPBACK_ENDPOINT`，请求根本发不出去 |
| 单次提示 ≤ 2000 token | `estimateTokens()` 估算 → `clipToTokens()` 先压上下文（≤40% 预算）再压正文；压到 0 就抛 `PROMPT_TOO_LARGE` 让模型分段 |
| 8GB 显存不并发 | `serialized()` 进程级串行队列，同一时刻只允许一个请求打到 7B 模型 |
| 7B / Q4_K_M | 模型名只从 `cordis.patch.yml` 的 `ollama.model` 读取，代码里没有第二个模型 |

## 3. token 预算的真实验证

估算器不能自己说了算，所以用 Ollama 返回的 `usage.prompt_tokens` 对账（`scripts/verify_token_budget.mjs`）：

| 语料 | 原文 | 送审 | 估算 | **实际 prompt_tokens** | 占 2000 预算 |
|---|---|---|---|---|---|
| 英文学术段（5004 字符） | 5004 | 5004（未截断） | 1336 | **1004** | 50% |
| 中文段落（1080 字） | 1080 | 1080（未截断） | 1222 | **847** | 42% |

估算比真实值高约 25–45%，是**故意保守**：宁可少塞一点上下文，也不让真实 tokenizer 冲破 2000。实测结论：**中文/英文两类语料都稳定在 2000 以内**。

估算常数是实测校准出来的，写在注释里：英文学术文本 ≈ 5 字符/token，中文 ≈ 0.75 token/字。

## 4. 实测（真实论文 `1706.03762v7.pdf`）

**`translate_to_zh`**（Abstract 前 3 句，395 字原文，2.0 s）：

> 当前占主导地位的序列转换模型基于复杂的递归或卷积神经网络，包括编码器和解码器。表现最佳的模型还通过注意力机制将编码器和解码器相连。我们提出了一种全新的简单网络架构——Transformer，该架构仅基于注意力机制，完全摒弃了递归和卷积。

**`explain_term`**（`scaled dot-product attention` + 上下文段落，1.3 s）：

> scaled dot-product attention 是一种注意力机制，通过缩放点积方式计算查询与键之间的相似度得分，再进行归一化处理。它允许模型在不同位置同时关注不同表示子空间的信息，解决了单一注意力头因平均操作导致的信息融合不足问题。

## 5. 调试中修掉的三个真实缺陷

1. **上下文被模型"续写"进译文**：原文 prompt 是「正文 + 上下文」，模型把尾部的上下文当成正文继续翻译，译文后面多出 `【上下文】Attention Is All You Need — 摘要`。→ 改成**上下文在前、正文在后**，并在 system 里明确「只翻译用户给出的段落，不要翻译参考信息」。
2. **术语表被当成指令**：我曾在 system 里写 `attention=注意力, recurrence=循环结构…`，7B 模型直接输出英文原句 + 括号注释，完全没翻译。→ 删掉术语表，改成一句自然语言规则「专业术语首次出现时在中文之后用括号标注英文原词」。
3. **小模型复读提示词标签**：输出开头会带 `【术语】` / `「term」`。→ 改用自然语言引导（「请解释这个术语：」），并加 `stripLabelEcho()` 兜底清理标签行。

## 6. 一个需要你决定的性能问题

`ollama ps` 显示当前模型是：

```
qwen2.5:7b  6.8 GB  9%/91% CPU/GPU  CONTEXT 32768
```

**91% 的层在 GPU、9% 在 CPU**，GPU 显存已用到 7610 / 8151 MiB。也就是说默认 32K 上下文的 KV cache 把 8GB 卡压到了临界点，**有 9% 的计算掉到 CPU 上**。我们这套流程单次提示最多 2000 token、输出 500 token，根本不需要 32K。

建议二选一（都能让它 100% 在 GPU 上跑、明显更快）：

- 设 `OLLAMA_CONTEXT_LENGTH=4096` 后重启 Ollama（一行设置，全局生效）；
- 或给 `/v1/chat/completions` 换用 Ollama 原生 `/api/chat` 并传 `options.num_ctx=4096`（但会偏离你要求的 OpenAI 兼容端点）。

我倾向第一种，不动端点协议。**要不要我帮你设？**（需要重启一次 Ollama 进程）

## 7. 待确认

在 DSH 的对话里直接说「解释 multi-head attention」「把这段译成中文」就能用。确认没问题后进 **Phase 3**：`summarize_for_reading`（分段 + 归并，300–500 字）+ Piper 朗读钩子。
