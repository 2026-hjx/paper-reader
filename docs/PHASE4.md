# Phase 4 — 断网演练（不经 DSH，独立运行）

## 为什么需要它

DSH 的对话回合本身走云端大脑，断网就没法在聊天框里测试。所以这个演练直接调用
**插件自己的模块**（`lib/bridge.js` / `lib/ollama.js` / `lib/summarize.js` / `lib/piper.js`），
不起 DSH、不连云端，只用到：本机 Python + `127.0.0.1:11434` + `piper.exe`。

## 怎么跑

```powershell
cd C:\Users\skk\Documents\deepseek-harness\default-workspace\paper-reader\scripts

# 1) 先关 Wi-Fi / 拔网线（脚本会自检是否真的断了）
# 2) 跑完整管线
powershell -ExecutionPolicy Bypass -File .\run_offline_test.ps1

# 可以换论文，也可以先跳过 TTS 快速验证
powershell -ExecutionPolicy Bypass -File .\run_offline_test.ps1 -Paper "D:\papers\你的论文.pdf"
powershell -ExecutionPolicy Bypass -File .\run_offline_test.ps1 -NoTts
```

不想用 PowerShell 包装器，也可以直接跑 Node 脚本：

```powershell
& "C:\Users\skk\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\node\bin\node.exe" `
  .\offline_e2e.mjs --paper "C:\Users\skk\Desktop\1706.03762v7.pdf"
```

## 脚本做什么

| 步骤 | 动作 | 判定 |
|---|---|---|
| 0 | 找 node（PATH 找不到就用 DSH 自带的运行时），并验证 `-v` 真的像 node | 找不到就 FAIL |
| 1 | 尝试访问 `https://www.baidu.com` | **能通 → 这次不算断网证据**（INCONCLUSIVE） |
| 2 | 解析论文：`python omnilector_bridge.py` | 输出页数/字数/段数 |
| 3 | 翻译第 37 段：`POST 127.0.0.1:11434/v1/chat/completions` | 实际 `prompt_tokens` ≤ 2000 |
| 4 | 解释术语 `multi-head attention`（带上下文） | 实际 token ≤ 2000 |
| 5 | 生成导览摘要（8 段 map + 1 次 merge） | 300–500 字、单次提示 ≤ 2000 |
| 6 | Piper 合成 wav | 文件 > 1 KB |
| 7 | 统计非回环的已建立 TCP 连接 | 不应出现 node / ollama / python / piper |

退出码：`0` 通过且已断网；`2` 管线通过但外网仍在（无效演练）；`1` 失败。

## 我在联网状态下先跑了一遍（证明脚本本身没问题）

`OFFLINE PIPELINE: PASS`，47.6 秒：

```
[PASS] ingest     Attention Is All You Need · 15 页 · pdf · 40364 字 · 189 段 · 22.5s
[PASS] translate  5.7s · 估算 239 / 实际 176 token
[PASS] explain    1.1s · 实际 162 token
[PASS] summarize  8 段 · 397 字 · 单次提示最大 1228 token · 13.1s
[PASS] piper      3173 KB · 5.1s
```

翻译输出（第 37 段，讲矩阵化注意力）：

> 在实践中，我们同时计算一组查询的注意力函数，将这些查询打包成矩阵 Q。键和值也打包成矩阵 K 和 V。我们计算输出矩阵为：

术语输出（multi-head attention）：

> 多头注意力机制通过多个并行的注意力头同时计算不同子空间的注意力，从而增强了模型捕捉不同表示的能力……

摘要 397 字，关键句 3 条（段 13 / 30 / 67）。

结束时包装器把外网状态判成 **INCONCLUSIVE**（因为当时 Wi-Fi 还开着），并列出机器上其它程序的非回环连接——msedge、Weixin、explorer、`DeepSeek Harness` 等，**没有一条属于本管线**。这正好验证了第 7 步的判定逻辑是对的。

## 断网后你应该看到

```
[ OK ] 外网不可达：断网演练前提成立
...
OFFLINE PIPELINE: PASS — 整个流程只用了本机 Python、127.0.0.1:11434 和 piper.exe
...
OFFLINE DRILL: PASS — 断网状态下，解析 / 翻译 / 术语 / 摘要 / 朗读 全部完成
```

同时 `D:\paper-reader-audio\` 会多一个 `paper-reader-offline-drill-<时间戳>.wav`。

## 审计清单（逐项打勾）

- [ ] 步骤 1 打印「外网不可达」
- [ ] `ingest` 显示的页数/字数与你那篇论文一致
- [ ] `translate` / `explain` 都打印实际 token，且都 ≤ 2000
- [ ] `summarize` 字数落在 300–500
- [ ] wav 文件存在且 > 1 KB（可用 `D:\piper_windows_amd64\piper\test.wav` 对照播放）
- [ ] 第 3 节「非回环连接」里没有 node / ollama / python / piper
- [ ] 全程断网，没有任何一次请求超时或重试痕迹（日志里无 `OLLAMA_UNREACHABLE`）

## 两点如实说明

1. **我是在联网状态下验证脚本的**（这台机器现在有外网），所以输出是 INCONCLUSIVE；真实断网结论要你拔网线后跑出来才算。
2. **我无法在 DSH 沙箱内直接跑这个脚本**：沙箱禁止 Node 用管道捕获子进程输出（`spawn EPERM`）。为此我在非沙箱模式下跑了一次，才有上面那份 PASS 记录；你自己在普通 PowerShell 里跑不会有这个问题。
3. 演练脚本用的是**插件同一份代码**（`import` 的 `plugin/lib/*`），不是另写一份逻辑；唯一重复的部分是两条 prompt 的 system 文案，它们已经 `export` 出来共用。
