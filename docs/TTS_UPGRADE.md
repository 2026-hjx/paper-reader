# TTS 升级评估与改动记录

日期：2026-12-04　范围：`summarize_for_reading` 的朗读层

## 1. 问题定位

| 现象 | 根因 |
|---|---|
| 机械感重 | `zh_CN-huayan-medium` 是单说话人 VITS；`--length_scale` 默认 1.0、句间停顿只有 0.2 s，长句连着读 |
| 断句怪 | 摘要是一整段，Piper 只按标点切句；没有按"句"送入，停顿全靠模型自己猜 |
| 英文读不好 | zh_CN 音色只训过普通话；拉丁字母被 espeak-ng 按中文音素表逐字拼，`Transformer` 变成怪音 |

## 2. 三个问题的答案

### Q1 能不能在喂给 Piper 前做文本预处理？
**能，而且这是性价比最高的一步，已经做了**（`plugin/lib/tts-text.js`）：

1. **去 Markdown**：`**`、`#`、表格行、链接、反引号；
2. **术语中文化**：内置 26 条词表，`Transformer→变换器`、`attention→注意力`、`BLEU→布鲁`、`dropout→随机失活`…
   表里没有的英文按 `latinPolicy` 处理（默认 `skip` 丢掉，可改 `keep`）；
3. **公式/单位口语化**：`O(n)→线性复杂度`、`O(n^2)→平方复杂度`、`7B→7十亿`、`8GB→8吉字节`、`28.4%→百分之28.4`、希腊字母→中文读音；
4. **按句切分**：每个句号一行，Piper 才会在句间插入停顿；
5. **长度上限** 900 字，超出按句截断（避免一次生成 3 分钟音频）。

效果（同一段摘要）：

```
输入：Transformer模型通过自注意力机制…BLEU 分数达到 28.4 和 41.8。
送给 Piper：变换器模型通过自注意力机制…
            布鲁分数达到 28.4和 41.8。
```

### Q2 不换引擎，有没有更好的中文音色？
上游只有 4 个中文音色：

| 音色 | 质量 | 大小 | 现状 |
|---|---|---|---|
| `zh_CN-huayan-medium` | medium | 60.3 MB | 当前在用，可用 |
| `zh_CN-chaowen-medium` | medium | 60.3 MB | 已下载到 `D:\piper_windows_amd64\piper`，**当前引擎跑不了** |
| `zh_CN-xiao_ya-medium` | medium | 60.3 MB | 同上 |
| `zh_CN-huayan-x_low` | x_low | 19.7 MB | 更差，不建议 |

已实测把 chaowen / xiao_ya 下载并加载，旧版 `piper.exe` 直接崩：

```
[piper] [error] "ai" is not a single codepoint (ids=30,)
退出码 3221226505 (0xC0000409)
```

原因：新音色配置里有**多字符音素**（`ai` 这类拼音音节），旧二进制只支持单码位音素。
**结论：想换音色必须先升级 Piper 引擎**（见 §4）。升级后可以直接改 `piper.voice` 指向 chaowen / xiao_ya 试听。

### Q3 换 Windows 原生 TTS 或 ChatTTS，成本多高？

| 方案 | 成本 | 结论 |
|---|---|---|
| **Windows SAPI（Huihui）** | 低：一个 ~80 行 ps1（已写好 `scripts/preview_windows_tts.ps1`），零下载 | 可作对照：合成 0.3 s、81.5 s 音频；**能读英文词**，但音质是 2013 年的水平，机械感不亚于 Piper |
| **ChatTTS** | 高：torch + 1–2 GB 模型；8 GB 显存已被 7B 占 4.8 GB，容易 OOM；CPU 推理 RTF>1；许可证 CC BY-NC（非商用） | 不建议进 v1 |
| 其它本地 TTS（CosyVoice / GPT-SoVITS） | 很高：需要 GPU 常驻、模型 2 GB+、还要单独服务 | 超出"最轻量"范畴 |

## 3. 已落地的改动（本次）

| 文件 | 改动 |
|---|---|
| `plugin/lib/tts-text.js` | 新增：Markdown 清理、术语词表、公式/单位口语化、按句切分、长度上限 |
| `plugin/lib/piper.js` | `synthesize()` 支持 `lengthScale` / `sentenceSilence` / `noiseW` 三个参数 |
| `plugin/index.js` | 朗读前先过 `prepareSpeech()`；默认 `lengthScale=1.02`、`sentenceSilence=0.35`；返回值新增 `spokenText`（实际朗读的文本，便于排查） |
| `cordis.patch.yml` / `DEFAULTS.piper` | 新增上述参数、`latinPolicy`、`maxChars`、`glossary`（可自定义词表） |
| `scripts/tts_preview.mjs` | 新增：不跑模型/不跑 DSH，单独试听某个音色 + 预处理效果 |
| `scripts/preview_windows_tts.ps1` | 新增：用 Windows SAPI 合成同一段文字，做 A/B |
| `scripts/fetch_voices.py` | 新增：下载中文音色（走 HF 镜像，带进度） |

## 4. 想进一步换音色时怎么做（需要联网，一次性）

```powershell
# 1) 升级引擎（piper1-gpl 1.8，自带 espeak-ng + onnxruntime）
D:\python\python.exe -m pip install piper-tts

# 2) 确认新 CLI 与参数（新旧 CLI 参数名可能不同）
D:\python\Scripts\piper.exe --help

# 3) 用新引擎试听 chaowen / xiao_ya
python scripts\tts_preview.mjs --file samples\summary_sample.txt --voices chaowen,xiao_ya
```

如果新 CLI 的参数名是 `--length-scale`（连字符）而不是 `--length_scale`，把 `cordis.patch.yml` 里的
`lengthScale` / `sentenceSilence` 设为 `null`（代码只在这些值为数字时才追加参数），
然后只改 `piper.exe` 指向新二进制即可。

> 本次尝试下载 `piper_tts-1.8.0` 时，GitHub 与代理都在传输阶段卡在 0 字节，故未完成升级；
> 旧引擎 + 预处理已经是当前网络条件下最轻量的方案。

## 5. 试听对比（同一段 339 字摘要）

| 文件 | 说明 | 时长 |
|---|---|---|
| `paper-reader-offline-drill-2026-12-03T14-09-32.wav` | **改造前**：原始摘要 + 默认参数 | 61.2 s（更早一次） |
| `paper-reader-preview-huayan-2026-12-03T16-19-34.wav` | **改造后**：预处理 + 1.02 语速 + 0.35 s 句间停顿 | 70.4 s |
| `windows-sapi-MicrosoftHuihuiDesktop-20261204-001140.wav` | Windows 原生 SAPI 对照 | 81.5 s |

三个文件都在 `D:\paper-reader-audio\`。改造后更慢是因为句间停顿变长、不再抢读。

## 6. 已知残留

- huayan 音色本身的上限改不了：音色偏"播报"，情绪平淡。
- 词表外的英文会被**丢弃**（默认策略）。想保留就设 `latinPolicy: keep`（会读得怪）或往 `glossary` 里加词。
- 数字读法依赖音色自带规则，`28.4` 可能读成"二十八点四"或"二八点四"，未做数字转汉字。
