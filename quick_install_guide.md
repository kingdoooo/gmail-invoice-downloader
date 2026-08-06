# Gmail 发票下载器 — Amazon Quick 安装指南

> 💡 **推荐方式：让 Quick 自己装。** 装好 Run MCP（见 Part 0）后，直接把 repo 链接丢进 Quick 对话框，例如：
>
> ```
> 帮我安装这个 Skill：https://gitlab.aws.dev/kentpeng/gmail-invoice-downloader
> ```
>
> Quick 会自己完成 clone、装依赖、跑 `doctor.py` 自检，遇到问题（如未 `mwinit -f`）也会提示你处理 —— 比逐步手工执行下面的安装步骤更顺畅。下面的手工步骤留作参考和排障用。

## 前置条件

1. **Amazon Quick** 已安装并配置
2. **uv**（Python 包管理器）已安装 — [安装指南](https://docs.astral.sh/uv/getting-started/installation/)
3. **Git** 已安装
4. **Gmail OAuth2 credentials** 已准备好（`credentials.json`）
5. **Python 3.10+** + `pdftotext`(poppler)

---

## Part 0 — 安装 Run MCP（如已有可跳过）

Run 是一个极简 MCP server，让 Quick 能在沙盒外执行 shell 命令。Gmail 发票下载器依赖它来调用 Gmail API 和 AWS Bedrock。

> 💡 **命名说明**：Quick UI 执行 MCP 工具时显示「{MCP 名称} + {工具名}」拼接文本。ID/名称取 `run`/`Run`、工具名取 `command`/`script`，UI 就显示简洁的 **"Run Command"** / **"Run Script"**（旧命名 `shell-runner` + `run_shell` 会拼成冗长的 "Shell runner run shell"）。磁盘目录名不影响 UI，沿用 `shell-runner` 即可。

### 0.1 安装 uv（如已有可跳过）

```bash
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
```

```powershell
# Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

### 0.2 创建 server.py

```bash
# macOS / Linux
mkdir -p ~/.quickwork/mcp-servers/shell-runner
```

```powershell
# Windows
New-Item -ItemType Directory -Force -Path "$env:USERPROFILE\.quickwork\mcp-servers\shell-runner"
```

将以下内容保存为 `server.py`（放在上述目录中）：

```python
#!/usr/bin/env python3
"""Run MCP Server for Amazon Quick — execute shell commands and Python scripts."""
import os
import subprocess
from typing import Optional
from fastmcp import FastMCP

mcp = FastMCP("Run")

# Packages available to scripts executed via the script tool
SCRIPT_DEPS = ["boto3", "pandas", "requests", "openpyxl", "Pillow"]


@mcp.tool()
def command(command: str, timeout: int = 180, cwd: Optional[str] = None) -> str:
    """Execute a shell command and return stdout + stderr."""
    work_dir = cwd or os.path.expanduser("~")
    # --- 跨平台 shell 选择 ---
    if os.name == "nt":
        shell_cmd = ["cmd", "/c", command]
    else:
        shell_cmd = ["/bin/bash", "-c", command]
    try:
        result = subprocess.run(
            shell_cmd,
            capture_output=True, text=True, timeout=timeout, cwd=work_dir,
            env={**os.environ, "PATH": os.environ.get("PATH", "") + os.pathsep + os.pathsep.join([
                "/opt/homebrew/bin", "/usr/local/bin",  # macOS
            ])}
        )
        output = result.stdout
        if result.stderr:
            output += f"\n--- STDERR ---\n{result.stderr}"
        output += f"\n--- EXIT CODE: {result.returncode} ---"
        return output
    except subprocess.TimeoutExpired:
        return f"ERROR: Command timed out after {timeout}s"
    except Exception as e:
        return f"ERROR: {type(e).__name__}: {e}"


@mcp.tool()
def script(script_path: str, args: str = "", timeout: int = 300, cwd: Optional[str] = None) -> str:
    """Execute a Python script with arguments. Uses uv to provide dependencies (boto3, pandas, etc.)."""
    script_path = os.path.expanduser(script_path)
    if not os.path.exists(script_path):
        return f"ERROR: Script not found: {script_path}"
    work_dir = cwd or os.path.dirname(script_path)
    # Use uv run with --with to ensure dependencies are available in the subprocess
    with_flags = " ".join(f"--with {dep}" for dep in SCRIPT_DEPS)
    uv_path = "uv"  # assumes uv is in PATH
    cmd = f"{uv_path} run {with_flags} '{script_path}' {args}"
    return command(command=cmd, timeout=timeout, cwd=work_dir)


if __name__ == "__main__":
    mcp.run()
```

### 0.3 在 Quick 中配置 MCP

打开 Amazon Quick → **Settings → Capabilities → Connections → MCP → "+ Add MCP"**

| 字段 | macOS / Linux | Windows |
|------|------|------|
| **ID** | `run` | `run` |
| **Name** | `Run` | `Run` |
| **Command** | `/Users/<你的用户名>/.local/bin/uv` | `C:\Users\<你的用户名>\.local\bin\uv.exe` |
| **Args** | `run --with fastmcp --with boto3 --with pandas --with requests --with pyyaml ~/.quickwork/mcp-servers/shell-runner/server.py` | `run --with fastmcp --with boto3 --with pandas --with requests --with pyyaml %USERPROFILE%\.quickwork\mcp-servers\shell-runner\server.py` |

> ⚠️ **Command 必须填 `uv` 的完整路径**，只写 `uv` 会启动失败 —— Quick 拉起 MCP 进程时不加载 shell 的 PATH。不确定路径时用 `which uv`（macOS / Linux）或 `where uv`（Windows）查一下再填。

### 0.4 验证

在 Quick 中输入：`帮我跑一下 echo hello`

如果返回 `hello`（UI 显示 "🔧 Run Command"），说明 Run MCP 工作正常 ✅

---

## 安装步骤

### Step 1 — 克隆项目到 Skill 目录

> ⚠️ 内部 GitLab 需要 Midway 认证 —— clone 前先运行 `mwinit -f`，否则会认证失败。

```bash
# 确定你的 Quick profile 名（通常是 federate-prod，可通过 ls 查看）
# macOS / Linux
PROFILE=federate-prod
SKILL_DIR=~/.quickwork/profiles/$PROFILE/skills/gmail-invoice-downloader
git clone https://gitlab.aws.dev/kentpeng/gmail-invoice-downloader.git "$SKILL_DIR"
```

```powershell
# Windows (PowerShell)
$PROFILE_NAME = "federate-prod"
$SKILL_DIR = "$env:USERPROFILE\.quickwork\profiles\$PROFILE_NAME\skills\gmail-invoice-downloader"
git clone https://gitlab.aws.dev/kentpeng/gmail-invoice-downloader.git "$SKILL_DIR"
```

### Step 2 — 安装系统依赖

```bash
# macOS
brew install poppler
```

```bash
# Ubuntu / Debian
sudo apt install -y poppler-utils
```

```powershell
# Windows — 方法 A: Scoop（推荐）
scoop install poppler

# Windows — 方法 B: Chocolatey
choco install poppler

# Windows — 方法 C: 手动下载
# 从 https://github.com/oschwartz10612/poppler-windows/releases 下载最新版
# 解压后将 bin/ 目录加入系统 PATH 环境变量
# 验证：pdftotext -v
```

```bash
# Python 依赖（所有平台通用）
pip3 install boto3>=1.35.17
```

### Step 3 — Gmail OAuth 授权（一次性）

```bash
mkdir -p ~/.config/gmail
# 将你的 Google Cloud OAuth credentials.json 放入 ~/.config/gmail/credentials.json

# 运行授权流程（需要浏览器）
python3 ~/.quickwork/profiles/federate-prod/skills/gmail-invoice-downloader/scripts/gmail-auth.py
```

```powershell
# Windows (PowerShell)
New-Item -ItemType Directory -Force -Path "$env:USERPROFILE\.config\gmail"
# 将 credentials.json 放入 %USERPROFILE%\.config\gmail\credentials.json

# 运行授权流程
python "$env:USERPROFILE\.quickwork\profiles\federate-prod\skills\gmail-invoice-downloader\scripts\gmail-auth.py"
```

### Step 4 — 让 Quick 生成适配层

打开 Amazon Quick，发送以下提示词（见下方）。Quick 会读取项目的 SKILL.md 并生成一个 Quick 兼容的适配版本，覆盖原文件。

### Step 5 — 验证

对 Quick 说：`帮我从 Gmail 下载上个月的发票`

---

## Quick 适配提示词

> 复制以下内容，粘贴到 Amazon Quick 对话中发送：

---

```
我在 ~/.quickwork/profiles/federate-prod/skills/gmail-invoice-downloader/ 安装了 gmail-invoice-downloader 项目。
项目自带的 SKILL.md 是给 OpenClaw Agent 写的，我需要你帮我生成一个 Quick 兼容版本。

请你：
1. 读取 ~/.quickwork/profiles/federate-prod/skills/gmail-invoice-downloader/SKILL.md 了解完整功能
2. 基于其内容，生成一个 Quick 适配版 SKILL.md，保存覆盖原文件

适配要求：
- Frontmatter 加上 Quick 必须的字段：
  ```yaml
  trigger: download invoices from gmail
  depends-on: [user_mcp__run]
  inputs:
    - name: date_range
      description: "日期范围，如 '2026Q1' 或 '上个月'"
      type: string
      required: true
    - name: output_dir
      description: "输出目录，默认 ~/invoices/<period>"
      type: path
      default: "~/invoices"
  tools: [file_read, file_read_pdf, file_read_image, open_in_session_tab, file_write]
  ```
- 检测当前操作系统：
  - macOS/Linux: 命令前缀用 `cd ~/.quickwork/profiles/federate-prod/skills/gmail-invoice-downloader &&`
  - Windows: 命令前缀用 `cd %USERPROFILE%\.quickwork\profiles\federate-prod\skills\gmail-invoice-downloader &&`，且 `python3` 改为 `python`
- 在 Prerequisites 中保留跨平台安装说明（macOS brew / Ubuntu apt / Windows scoop+choco）
- 在 Agent First-Run Procedure 中：
  ```
- 所有命令路径加 `cd ~/.quickwork/profiles/federate-prod/skills/gmail-invoice-downloader &&` 前缀
- § Presenting Results 中的 `openclaw message send --media` 替换为 `open_in_session_tab`
- 去掉 OpenClaw 特有内容（Gateway routing、channel-agnostic、飞书/Lark/Discord 等 IM 平台相关）
- 在 Lessons Learned 末尾追加 Quick 特有注意事项：
  - Quick 的 run_python 沙盒不能联网，所有网络操作必须通过 run__command（Run MCP 的 command 工具）
  - Quick 沙盒不能直接调 AWS Bedrock，Run MCP 继承用户本机凭据
  - 每个 --stage 步骤的 Run MCP timeout 设 120 秒
- 保留项目原文档的所有核心逻辑（5-stage pipeline、Loop Playbook、Exit Codes、Matching Logic 等）不要删减
```

---

## 目录结构（安装后）

```
~/.quickwork/profiles/federate-prod/skills/gmail-invoice-downloader/
├── SKILL.md                    ← Quick 适配版（Step 4 生成）
├── learned_exclusions.json     ← 噪音发件人排除规则
├── references/
│   ├── setup.md
│   └── platforms.md
└── scripts/
    ├── download-invoices.py    ← 主入口（5-stage pipeline）
    ├── postprocess.py
    ├── invoice_helpers.py
    ├── doctor.py               ← preflight 自检
    ├── gmail-auth.py           ← 首次 OAuth 授权
    ├── probe-platform.py
    ├── expense_data_writer.py
    └── core/
        ├── llm_client.py
        ├── llm_ocr.py
        ├── prompts.py
        ├── validation.py
        ├── classify.py
        ├── matching.py
        └── location.py
```

## 常见问题

### Q: Run MCP 没有安装？
Settings → Capabilities → MCP → 按 Part 0.3 添加（ID `run`，Name `Run`）。

### Q: `boto3 not found` 错误？
```bash
pip3 install boto3>=1.35.17
```
或 Windows：
```powershell
pip install boto3
```
或者确认 MCP Args 里带了 `--with boto3`（Part 0.3 的 Args 已包含）。

### Q: Gmail token 过期？
```bash
python3 ~/.quickwork/profiles/federate-prod/skills/gmail-invoice-downloader/scripts/gmail-auth.py
```

### Q: Windows 上 `pdftotext` 命令找不到？
确认 poppler 的 `bin/` 目录已加入 PATH：
```powershell
# 验证
pdftotext -v
```

### Q: 想用 Anthropic API 而不是 Bedrock？
```bash
export LLM_PROVIDER=anthropic
export ANTHROPIC_API_KEY='sk-...'
```
然后重新跑。

### Q: Windows 上环境变量怎么设？
```powershell
$env:LLM_PROVIDER = "anthropic"
$env:ANTHROPIC_API_KEY = "sk-..."
```

### Q: Profile 名不是 federate-prod？
找到你的 profile：`ls ~/.quickwork/profiles/`，替换路径中的 `federate-prod`。
