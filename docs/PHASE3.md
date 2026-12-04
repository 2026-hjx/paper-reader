# Phase 3 — summarize_for_reading + Piper 朗读

状态：**已注册、已激活、已在真实论文上端到端跑通（摘要 + 关键句 + wav）。**

## 1. 新增代码

```
paper-reader/plugin/lib/summarize.js   # 分段 map-reduce、关键句候选、合并成 300–500 字
paper-reader/plugin/lib/piper.js       # Piper 合成、wav 路径分配、超时/取消
paper-reader/plugin/index.js           # summarize_for_reading 注册 + TTS 后处理钩子
```

## 2. 流程

```
docId ──> 段落数组
   │
   ├─ 选读范围：从 Abstract/1 Introduction 起，到 References/Acknowledgements 止
   ├─ 切块：每块 ≤1200 token（system+指令另计，单次调用始终 ≤2000）
   ├─ Map（每块一次调用，串行）：2–3 条中文要点 + 一个关键句段号
   └─ Reduce（一次调用）：300–500 字导览 + 挑 3–5 个候选编号
          │
          └─> Piper 把摘要合成 wav（只读摘要，不读全文）
```

关键句的 `text` 不是模型复述，而是**从原文段落里取第一句**（`firstSentence()` 截到句号为止），模型只负责选段号，因此不会出现"编造的关键句"。

## 3. 真实论文实测（`1706.03762v7.pdf`，15 页 / 189 段）

| 指标 | 结果 |
|---|---|
| 分段数 | 8（40,364 字正文） |
| 单次提示最大 | **1228 token**（< 2000） |
| 摘要长度 | **490 字**（在 300–500 区间内） |
| 关键句 | 3 条，段号 13 / 30 / 70 |
| 总耗时 | 11.5 s（8 次 map + 1 次 reduce） |
| 音频 | `D:\paper-reader-audio\paper-reader-c813af7a6c33-2026-12-03T13-41-41.wav`，3861 KB |

wav 用 Python `wave` 复核过：**1 声道 / 16-bit / 22050 Hz / 61.2 s**，不是空文件、不是假扩展名。

摘要开头（原文摘录）：

> 研究问题在于提出一种新的序列到序列模型，以解决传统循环和卷积结构在处理长序列时的效率问题。作者提出了一种基于注意力机制的 Transformer 模型，摒弃了循环和卷积结构，仅需 12 小时训练即可达到新的单模型状态最佳 BLEU 分数……

关键句示例（全部是原文完整句子）：

1. （第 13 段）In this work we propose the Transformer, a model architecture eschewing recurrence and instead relying entirely on an attention mechanism to draw global dependencies between input and output.
2. （第 30 段）An attention function can be described as mapping a query and a set of key-value pairs to an output, where the query, keys, values, and output are all vectors.
3. （第 70 段）As noted in Table 1, a self-attention layer connects all positions with a constant number of sequenced operations, whereas a recurrent layer requires O(n) sequential operations.

## 4. 调试中修掉的三个真实缺陷

1. **摘要变成 4 个字「摘要正文」**：第一版让模型输出 `{"summary":"摘要正文","keyIds":[...]}`，7B 把示例里的占位文字原样抄了回来。→ 改成**行式协议**：先写正文，最后另起一行写「关键句编号：1,3,5」；同时加长度校验（<100 字判定失败，回退到用分段要点拼摘要）。
2. **关键句被硬截断**：`slice(0,160)` 会切在单词中间（`depende`、`requi`）。→ 改为取第一句完整句子（`firstSentence()`），实在过长才加省略号。
3. **短文档只有 1 条关键句**：单块文档没有足够候选。→ 当候选 < 3 时，按正文 25%/50%/75% 位置补取首句，保证任何时候都给 3–5 条。

## 5. 顺手修好的性能问题（你批准的那项）

设置前 vs 设置后：

| | 上下文 | 占用 | 计算设备 | 显存 |
|---|---|---|---|---|
| 之前 | 32768 | 6.8 GB | **9% CPU / 91% GPU** | 7610 / 8151 MiB |
| 现在 | **4096** | **4.8 GB** | **100% GPU** | 6053 / 8151 MiB |

过程中发现两件事，值得你知道：

1. **你的模型其实不在 `C:\Users\skk\.ollama\models`，而在 `D:\Ollama`**（blobs/manifests 都在那）。重启时我按默认路径起的进程找不到模型（`/api/tags` 为空），已改用 `OLLAMA_MODELS=D:\Ollama` 并把该变量持久化到用户环境。
2. **Ollama 托盘应用没能自动把服务拉起来**，所以现在监听 11434 的是我直接起的 `ollama serve` 进程（已分离、独立运行）。托盘图标可能显示离线状态，属正常。下次重启电脑后托盘应用会用持久化的环境变量自己起服务，这两个变量都已写入 `HKCU\Environment`：
   - `OLLAMA_MODELS=D:\Ollama`
   - `OLLAMA_CONTEXT_LENGTH=4096`

## 6. 已知局限（v1 有意保留）

- 摘要偶尔会退化成"逐节罗列"，而不是"研究问题→方法→结果→意义"的导览——7B 的能力上限，可通过加强 merge 提示或换 14B（超出约束，不做）改善。
- 摘要到 500 字硬上限会以「……」截断，可能截断在句子中间。
- Piper 只读摘要；不做全文朗读、不做词级高亮对齐（按范围约定）。

## 7. 待确认

用你自己的论文试一遍「摘要 + 听 wav」，确认后进 **Phase 4：断网演练**。
