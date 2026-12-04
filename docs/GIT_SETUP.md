# 推到 GitHub（私有仓库）

仓库目标：`https://github.com/2026-hjx/paper-reader.git`
本地目录：`<你的本地仓库目录>`（本文以 `paper-reader` 为例）

## 0. 一次性配置身份

```powershell
git config --global user.name  "你的名字"
git config --global user.email "你的GitHub邮箱"
git config --global init.defaultBranch main
# Windows 换行警告可一并关掉
git config --global core.autocrlf true
```

## 1. 初始化并提交

```powershell
cd <你的本地仓库目录>          # 例如 C:\Users\你\Documents\paper-reader

git init
git add .
git status                 # 先看一眼：不应出现 logs/、*.wav、__pycache__、pip-*
git commit -m "feat: offline single-paper reader (Phase 0-4)"
git branch -M main
```

## 2. 关联私有仓库并推送

```powershell
git remote add origin https://github.com/2026-hjx/paper-reader.git
git push -u origin main
```

第一次 `push` 会要求认证。**推荐用 Personal Access Token（PAT）**，见下节。

## 3. 用 Token 推送（推荐）

### 3.1 生成 Token

1. 打开 <https://github.com/settings/tokens> → **Generate new token**
   - 选 **Fine-grained token**（更安全）或 classic token 均可；
   - 权限：**Repository access** 选 `paper-reader` 这一个仓库；
   - **Permissions → Contents: Read and write**（classic token 则勾 `repo`）。
2. 生成后立刻复制（只显示一次），形如 `github_pat_11AB...` 或 `ghp_xxx`。

### 3.2 推送时怎么填

```
Username: 2026-hjx
Password: <粘贴刚才的 Token>          ← 不是 GitHub 登录密码
```

Windows 上 Git 自带凭据管理器（Git Credential Manager），第一次输对之后会记住，
以后 `git push` 不再问。

> 如果弹窗里是 "Sign in with your browser"，可以关掉它，改用上面的用户名 + Token。

### 3.3 让 Git 记住 Token（可选）

```powershell
git config --global credential.helper manager
```

Token 过期或填错时，清掉旧凭据再推：

```powershell
cmdkey /list | findstr github
cmdkey /delete:git:https://github.com
```

## 4. 用 SSH Key 推送（替代方案）

```powershell
ssh-keygen -t ed25519 -C "你的GitHub邮箱" -f "$env:USERPROFILE\.ssh\id_ed25519"
# 一路回车（密码可留空）
Get-Content "$env:USERPROFILE\.ssh\id_ed25519.pub" | Set-Clipboard
```

把公钥粘到 <https://github.com/settings/keys> → **New SSH key**，然后：

```powershell
ssh -T git@github.com        # 看到 "Hi 2026-hjx!" 即成功
git remote set-url origin git@github.com:2026-hjx/paper-reader.git
git push -u origin main
```

## 5. 这次会提交什么

`.gitignore` 已排除：`node_modules/`、`.venv/`、`__pycache__/`、`*.py[cod]`、
`logs/`、`*.log`、`*.wav`（含 Piper 产物）、`pip-*` 临时目录、`.env`、编辑器与系统垃圾文件。

当前实际会提交 **41 个文件、约 6.8 MB**（其中 6.3 MB 是 `samples/sample_paper_scan.pdf`，
扫描件测试用；不想让它占仓库就在提交前删掉，`python scripts/_make_pdf_samples.py` 可重新生成）。

## 6. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| `remote: Support for password authentication was removed` | 用了账号密码 | 改用 Token（§3） |
| `fatal: Authentication failed` 反复出现 | 凭据缓存里存了旧 token | `cmdkey /delete:git:https://github.com` 后重试 |
| `error: failed to push some refs (fetch first)` | 建仓库时勾了 README | `git pull --rebase origin main` 再 push |
| `LF will be replaced by CRLF` | Windows 换行 | 警告可忽略，或设 `core.autocrlf true` |
| 想把本机路径彻底剥离 | — | 代码已用 `${PAPER_READER_*}` 占位符；`docs/PHASE*.md` 是历史记录，保留了当时的绝对路径 |
