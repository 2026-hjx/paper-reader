# Phase 1 — 插件骨架 + ingest_document

状态：**已安装、已激活、已用真实文档验证。**

## 1. 交付物

```
paper-reader/plugin/                 # bundle 包（已装进 desktop profile）
├── package.json                     # @local/paper-reader 0.1.0，dsh.bundle.patch
├── cordis.patch.yml                 # 插件行 + python/ollama/piper 配置
├── index.js                         # apply(ctx)：注册 ingest_document
├── lib/bridge.js                    # spawn Python、超时、AbortSignal、错误码
├── lib/doc-cache.js                 # docId → 完整正文的进程内缓存（最多 8 篇）
├── python/omnilector_bridge.py      # stdin JSON → omnilector.read() → stdout JSON
├── locale/{zh,en}.json              # 插件页标题/描述
├── docs/DETAIL.md                   # 插件详情页
└── icon.svg
```

## 2. 关键设计

- **Node 不直接调 omnilector**：Node 侧只做参数校验、超时与错误码，真正解析交给 `python/omnilector_bridge.py`，用 stdin/stdout 传 JSON。理由：中文路径、长正文、异常栈都走结构化通道，不碰命令行引号。
- **`{markdown, paragraphs}` 照需求返回**，另加 `docId / title / stats / paragraphCount`：
  - `markdown` 是完整 Markdown（规范值）；
  - 模型可见的渲染内容超长时只显示前 6000 字 + 末 1200 字，并明确标注省略了多少字，完整正文留在 `docId` 缓存里给 Phase 3 用。这是为了守住「单次提示词 2000 tokens」这条硬约束。
- **段落切分**：omnilector 的 docx Markdown 一行一段、PDF 一行一折行。bridge 里做了去折行 + 标题识别（`Abstract / 1 Introduction / 摘要 / 结论 …`），把视觉行还原成逻辑段，得到可直接引用的 `paraIndex`。
- **支持的输入**：`.docx .pdf .png .jpg .jpeg .webp .tif`；`maxPages` 默认 80，防止把整本书丢进 CPU OCR。
- **错误码**：`INVALID_ARGS / FILE_NOT_FOUND / NOT_A_FILE / UNSUPPORTED_FORMAT / OMNILECTOR_MISSING / CONVERSION_FAILED / TIMEOUT / PYTHON_UNAVAILABLE / BAD_OUTPUT`，都以 `CODE: 说明` 形式回到模型，不会中断回合。

## 3. 安装过程中的一个真实故障（已修复）

第一次 `install_bundle` 的 `application` 是 `failed`：

```
paper-reader (@local/paper-reader): failed to import:
Error [ERR_MODULE_NOT_FOUND]: Cannot find package '@deepseek-ai/dsh-tools'
```

原因：profile 里的 bundle 是从 workspace 链接进去的，Node 的模块解析不会回溯到 DSH 安装目录，所以 `import { defineTool } from '@deepseek-ai/dsh-tools'` 解析失败。

修复：改用**原生 JSON Schema 注册**（`ctx.tools.register({name, description, parameters, output, execute})`），与 `dsh-mcp-client` 注册 MCP 工具的方式一致——零依赖、不需要 import 任何 DSH 包。参数校验由我们自己完成（绝对路径、非空、扩展名）。

## 4. 验证记录（本会话实测）

| 用例 | 结果 |
|---|---|
| 重新 `set_bundle` | `application: "applied"`，工具 schema 出现在系统提示词里 |
| Word `.docx` | `DOCX · 1 页 · native · 877 字 · 0.3 s · 9 段`，标题、表格、中英混排都在 |
| 扫描版 PDF | `PDF · 1 页 · ocr · 653 字 · 7.6 s · 6 段`（CPU OCR，离线模型） |
| 图片 `.png` | `IMAGE · 1 页 · ocr · 653 字 · 7.2 s` |
| **真实论文 `1706.03762v7.pdf`** | `PDF · 15 页 · native/hybrid · 40,364 字 · 21.8 s · 189 段`，标题正确识别为 *Attention Is All You Need* |
| 不存在的文件 | `Error: FILE_NOT_FOUND: 找不到文件：…`（回合不中断） |

> 真实论文这一轮暴露并修好了两个标题缺陷：① 页标记 `## Page 1` 被当成标题；② PDF 首页常把「标题+作者+邮箱」抽成一行，启发式误选到图注。现在的规则是：先找真标题式 heading（排除 `Page N` 与 `Abstract/1 Introduction` 这类节名），再在首页前 8 个块里逐行找「标题形状」的行（排除以功能词结尾的折行、含 `@`/`∗` 的行）。

> 扫描件里的 `convoluti`、`networl` 是我用 Pillow 合成的测试图（字体渲染导致的 OCR 误识），不是 omnilector 的模型问题；真实论文 PDF 不会这样。

## 5. 待你确认

1. 用**你自己的一篇论文**（最好是真实的中文/英文 PDF 或扫描件）跑一次 `ingest_document`，看 `paragraphs` 的切分是否符合你的阅读习惯。
2. 确认后进入 **Phase 2**：`explain_term` + `translate_to_zh`，直连 `http://127.0.0.1:11434/v1/chat/completions`，带 2000-token 预算控制与串行限流。
