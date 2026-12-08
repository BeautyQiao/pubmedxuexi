# PubMed 每日精选摘要 Telegram 推送

每天定时从 **PubMed 官方 E-utilities**（只使用 `esearch` + `efetch` XML，不抓网页、不爬 HTML）按本地 `journals.yaml` 勾选的期刊抓取最新生物医学文章，选出最多 5 篇，调用 **DeepSeek `deepseek-chat`** 分段翻译摘要，再通过 **Telegram Bot 私聊**逐篇推送。

项目是纯 Python + GitHub Actions，不需要自己买服务器。所有密钥都放在 GitHub Secrets / 本地环境变量里，**不要把长期凭证写进仓库**。

> 推荐先在 GitHub Actions 里用 `dry_run` 跑通，再开启每日定时。

---

## 0. 默认值与假设（信息不足处）

需求中没有提供的值，本仓库按下面默认值实现；需要修改时改 `config.yaml` 或 `journals.yaml`。

| 项目 | 默认值 | 说明 |
|---|---|---|
| 时区 | `Asia/Shanghai` | 用于“当天 0 点”和日期边界 |
| 每日推送数量 | 5 篇 | `max_articles: 5` |
| 正常窗口 | 最近 48 小时 | 带 48 小时重叠，依靠 `state/sent.json` 去重 |
| 放宽窗口 | 最多 7 天 | 不足 5 篇时自动放宽 |
| 定时 | 每天 08:07 北京时间 | cron `7 0 * * *`，UTC 00:07；GitHub 可能延迟 |
| 翻译模型 | `deepseek-chat` | `base_url: https://api.deepseek.com` |
| 翻译温度 | 0.2 | 低温度，`response_format: json_object` |
| 期刊库 | 45 本，分 10 组 | 默认只勾选 5 本跨领域旗舰刊 |
| NCBI 请求间隔 | 0.12 秒 | 约 8.3 次/秒，低于有 key 的 10 次/秒上限 |
| 单个请求重试 | NCBI 4 次、LLM 2 次、Telegram 2 次 | 均为“首次之外的额外次数” |
| 状态文件 | `state/sent.json`、`state/last_run.json` | 由 Actions 自动 commit |
| NCBI 联系邮箱 | 占位符 | **必须改成真实邮箱，否则脚本拒绝启动** |
| 首次运行 | 正常 48 小时窗口 | 只有上一次 `was_enabled: false` 才从当天 0 点开始 |
| 开关变量 | `PUSH_ENABLED` | 未设置或空字符串按 `true` 处理；建议显式设为 `true`/`false` |

---

## 1. 它每天做什么

```text
GitHub Actions（08:07 北京时间）
        │
        ├─ PUSH_ENABLED=false ──> 只写 last_run.json，退出
        │
        └─ PUSH_ENABLED=true
              │
              ├─ 对每个 enabled 期刊：esearch（ISSN[IS] + EDAT + hasabstract[text]）
              ├─ efetch XML（只有摘要和元数据，不抓网页）
              ├─ round_robin 按 priority 选最多 5 篇
              ├─ DeepSeek 分段翻译（JSON，失败标注后继续）
              ├─ Telegram 逐篇发送（超过 4096 截断并附原文链接）
              └─ 写 sent.json / last_run.json，Actions 自动 commit
```

### 1.1 只用官方 E-utilities

- 期刊检索使用 `esearch.fcgi`，`db=pubmed`，只请求 JSON。
- 文章元数据和摘要使用 `efetch.fcgi`，`retmode=xml`。
- 每个请求都带：
  - `tool`（`config.yaml` 的 `ncbi.tool`）
  - `email`（`config.yaml` 的 `ncbi.email`）
  - `api_key`（环境变量 `NCBI_API_KEY`）
- 不会请求 `pubmed.ncbi.nlm.nih.gov` 的文章 HTML 页面，也不解析网页。
- 不读取、不计算、不展示影响因子。

实际生成的检索式示例：

```text
("0028-4793"[IS] OR "1533-4406"[IS])
AND 2026/12/05:2026/12/07[EDAT]
AND hasabstract[text]
```

> **EDAT 是日期粒度**。PubMed E-utilities 的 `EDAT` 检索不支持小时，所以本项目用 `Asia/Shanghai` 的日历日期计算窗口。48 小时窗口在实际覆盖上不会少于 48 小时，跨日时可能略多；7 天窗口同理。这是 E-utilities 的接口限制，不是漏抓。

### 1.2 时间窗口与“重新开启不补发”

窗口规则在 `pubmed_digest/windows.py`：

| 场景 | `window_start`（绝对下限） | 初始窗口 | 不足 5 篇时放宽到 |
|---|---|---|---|
| 正常开启 | `now - 7 天` | `now - 48 小时` | `now - 7 天` |
| `PUSH_ENABLED` 由 false 变 true | **Asia/Shanghai 当天 00:00** | `max(now - 48h, 当天 00:00)` | `max(now - 7d, 当天 00:00)`，不会早于当天 0 点 |
| 首次运行（没有 last_run） | `now - 7 天` | `now - 48 小时` | `now - 7 天` |
| `PUSH_ENABLED=false` | 不计算、不检索 | — | — |

要点：

- **正常开启**：每天都会看最近 48 小时，所以和前一天有重叠；重叠部分靠 `state/sent.json` 的 PMID 去重，不会重复推送。
- **重新开启**：脚本读取到 `last_run.json` 里 `was_enabled: false`，就把下限锁死为北京时间当天 0 点。**关闭期间的文章不会补发**。
- 首次部署、没有历史状态时按正常 48 小时处理；只有明确记录过“上次是关闭”才触发当天 0 点规则。
- 如果某天不足 5 篇：先把窗口从 48 小时放宽到 7 天；仍不足就“有多少发多少”，并在第一条消息最前面写 `今日 N 篇`（`N < 5`）。0 篇时不会发空消息，只在日志里记录。
- **Actions 页面的 Disable workflow 不算“关闭开关”**，原因见 [12.2](#122-为什么不能用-actions-页面的-disable-workflow)。

### 1.3 round_robin 选文

- `journals.yaml` 每本期刊有 `priority`，**数字越小越优先**。
- 按 `(priority, 刊名)` 排序后，每轮从每本期刊取“最新 1 篇”，循环直到取满 5 篇。
- 如果启用的期刊不足 5 本，后面的轮次会从同一本期刊取次新的文章。
- 已出现在 `sent.json` 的 PMID 会跳过。
- 同一篇文章如果被多个期刊命中，按 PMID 去重。
- “最新”按 XML 中的 PubMed entrez 日期/出版日期排序。

示例：启用 A、B 两本刊，各 3 篇，取 5 篇时顺序是 `A1, B1, A2, B2, A3`。

### 1.4 摘要解析与翻译

- 从 `efetch` 的 `<AbstractText Label="...">` 逐段解析。
- 若没有 `Label` 但有 `NlmCategory`（且不是 `UNASSIGNED`），用 `NlmCategory` 作为分段标签回退；两者都没有时保留为空标签，不凭空造标签。
- 每篇文章一次 DeepSeek 请求，一次返回标题和全部分段译文，JSON 结构固定：

```json
{
  "title_zh": "中文标题",
  "sections": [
    {"label": "BACKGROUND", "text": "中文译文"},
    {"label": "METHODS", "text": "中文译文"}
  ]
}
```

- 标签必须和原文完全一致（包括空标签），数量、顺序一致；数量或标签不对会重试，最终失败则该篇标记“翻译失败，见原文”并继续。
- 提示词要求：不补数据、不改结论、数字/单位/P 值原样、基因/蛋白大小写不动、英文术语保留原词。
- 温度 0.2；请求 `response_format={"type":"json_object"}`。
- 超时、429、5xx、JSON 不合法都会重试；单篇最终失败不会中断整批。

### 1.5 消息和去重

每篇单独一条 Telegram 消息，纯文本（不使用 HTML/Markdown 解析，避免截断破坏标签），包含：

- 中文标题
- 英文标题
- 期刊
- 日期（在线发表 / 期刊日期）
- DOI（没有则写“无”）
- PMID
- 中文摘要（按标签分段）
- 原文链接：优先 `https://doi.org/{DOI}`，没有 DOI 用 `https://pubmed.ncbi.nlm.nih.gov/{PMID}/`

超过 `telegram.max_message_chars`（默认 4096）时，正文截断，末尾追加：

```text
…（内容已截断，完整摘要见原文）
原文：<链接>
```

发送失败会重试 2 次；仍失败就记录日志、继续下一篇，并且**不写 sent.json**，下一轮在窗口内还会尝试。成功发送后才写入 `sent.json`。

---

## 2. 目录结构

```text
.
├── .github/
│   └── workflows/
│       └── daily.yml          # schedule + workflow_dispatch + 自动 commit 状态
├── config.yaml                # 时区、窗口、NCBI/DeepSeek/Telegram、路径
├── journals.yaml              # 45 本期刊，分 10 组，含两个 ISSN/enabled/priority
├── requirements.txt           # PyYAML + tzdata
├── README.md
├── pubmed_digest/
│   ├── __main__.py            # python -m pubmed_digest
│   ├── cli.py                 # --dry-run / --config / --journals
│   ├── config.py              # 配置校验
│   ├── journals.py            # journals.yaml 校验
│   ├── pubmed.py              # esearch + efetch XML 解析
│   ├── select.py              # round_robin
│   ├── translate.py           # DeepSeek JSON 翻译
│   ├── telegram.py            # 发送 + 重试
│   ├── message.py             # 单篇消息 + 4096 截断
│   ├── state.py               # sent.json / last_run.json
│   ├── windows.py             # 48h / 7d / 重新开启窗口
│   ├── digest.py              # 主流程
│   └── net.py                 # HTTP、限速、重试、脱敏
├── state/
│   ├── sent.json
│   └── last_run.json
└── tests/                     # 单元测试（全部 mock，不访问真实 API）
```

---

## 3. 前置准备

### 3.1 你需要

1. 一个 GitHub 账号。
2. 一个 Telegram 账号。
3. 一个 DeepSeek API Key（用于 `deepseek-chat`）。
4. 一个 NCBI API Key（E-utilities 使用；有 key 时限速 10 次/秒）。
5. 可选：本地 Python 3.10+，用于不上传代码先测试。推荐 3.12。

### 3.2 本地环境（可选）

```bash
python -m venv .venv
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
# macOS / Linux
# source .venv/bin/activate

python -m pip install -r requirements.txt
```

Windows 需要 `tzdata` 包（已在 `requirements.txt` 中），否则 `ZoneInfo("Asia/Shanghai")` 可能找不到时区。

---

## 4. 创建 Telegram Bot 并获取 chat_id

### 4.1 用 BotFather 创建 bot

1. 在 Telegram 搜索 **@BotFather**，打开官方 bot。
2. 发送 `/newbot`。
3. 输入一个显示名，例如 `My PubMed Digest`。
4. 输入一个以 `bot` 结尾的唯一用户名，例如 `my_pubmed_digest_bot`。
5. BotFather 返回类似：

```text
Use this token to access the HTTP API:
123456789:AAExampleTokenDoNotUseThis
```

这个就是 `TELEGRAM_BOT_TOKEN`。**不要发给别人，不要提交到仓库。**

### 4.2 让 bot 能给你发私聊

1. 点击 BotFather 给的 `t.me/your_bot` 链接。
2. 点击 **Start**。
3. 给 bot 随便发一条消息（例如 `hello`）。如果没发过消息，Telegram 不允许 bot 主动私聊你。

### 4.3 获取 chat_id（私聊）

在浏览器打开（把 `<TOKEN>` 换成你的 bot token）：

```text
https://api.telegram.org/bot<TOKEN>/getUpdates
```

在返回 JSON 中找到：

```json
{
  "ok": true,
  "result": [
    {
      "message": {
        "chat": {
          "id": 123456789,
          "first_name": "...",
          "type": "private"
        }
      }
    }
  ]
}
```

- 私聊的 `chat.id` 是**正整数**，例如 `123456789`。
- 把纯数字放进 `TELEGRAM_CHAT_ID`，不要加引号、不要加 `@`。
- 如果 `result` 是空数组：
  1. 确认使用同一个 bot token；
  2. 再给 bot 发一条消息；
  3. 刷新 `getUpdates`；
  4. 如果配置过 webhook，先 `deleteWebhook`，否则 `getUpdates` 可能没有结果。
- 如果 `type` 是 `group` / `supergroup` 或 `id` 是负数，本项目会拒绝，因为要求是**私聊**。请私聊 bot，不要拉群。

> chat_id 本身不是密钥，但也不要公开。真正的密钥是 bot token。

---

## 5. 申请 NCBI API Key

1. 登录 NCBI 账号（没有就注册）。
2. 打开 **Account Settings**。
3. 找到 **API Key Management**，创建 API key。
4. 复制 key，放到 GitHub Secret `NCBI_API_KEY`。

E-utilities 还要求提供 `tool` 和 `email`：

- `config.yaml` → `ncbi.tool`：工具名，默认 `pubmed-daily-digest`。
- `config.yaml` → `ncbi.email`：**你的真实邮箱**。仓库里的默认值是占位符，脚本检测到 `example.com` / `example.org` / `example.net` 或其他占位符会直接报错退出。

没有 API key 时 NCBI 限速更低，而且本项目的代码明确要求 `NCBI_API_KEY` 非空，所以必须申请。

---

## 6. 创建 / 导入 GitHub 仓库

### 6.1 方式 A：网页创建并上传

1. GitHub 右上角 **+ → New repository**。
2. 填仓库名，例如 `pubmed-daily-digest`。
3. 选择 Public 或 Private。
   - Public：Actions 分钟数通常免费，但 `config.yaml` 里的邮箱、`state/sent.json` 里的 PMID 会公开。
   - Private：更注重隐私，但注意 Actions 分钟数配额。
4. 创建后，把本项目所有文件上传。
   - **注意 `.github/workflows/daily.yml` 要保留目录结构**。网页上传时可以直接拖整个文件夹，或者用 Git 命令。
5. 确认默认分支是 `main`（或你自己的工作流所在分支）。

### 6.2 方式 B：本地 Git 命令

```bash
git init
git add .
git commit -m "Initial PubMed daily digest"
git branch -M main
git remote add origin https://github.com/<你的用户名>/<仓库名>.git
git push -u origin main
```

### 6.3 检查

- 仓库首页能看到 `config.yaml`、`journals.yaml`、`.github/workflows/daily.yml`。
- 进入 **Actions** 标签，能看到 `PubMed Daily Digest` 工作流。
- 如果 Actions 被禁用，到 **Settings → Actions → General** 允许。

---

## 7. 配置 GitHub Secrets 和 Variables

进入仓库：**Settings → Secrets and variables → Actions**。

### 7.1 Repository secrets（四个）

逐个点 **New repository secret**，名称必须完全一致：

| Secret 名称 | 内容 |
|---|---|
| `TELEGRAM_BOT_TOKEN` | BotFather 返回的 token，形如 `123456:AA...` |
| `TELEGRAM_CHAT_ID` | 私聊数字 ID，例如 `123456789` |
| `LLM_API_KEY` | DeepSeek API Key |
| `NCBI_API_KEY` | NCBI API Key |

注意：

- 不要给值加引号；GitHub Secret 输入框里的内容会原样作为环境变量。
- Secret 一旦保存不能查看原值，只能更新。
- 不要把这些值写进 `config.yaml`、`.env`、README 或 commit。

### 7.2 Repository variable（一个）

切到 **Variables** 标签，点 **New repository variable**：

| Variable 名称 | 值 |
|---|---|
| `PUSH_ENABLED` | `true`（启用）或 `false`（暂停） |

`PUSH_ENABLED` 是**变量**，不是 Secret。工作流通过 `${{ vars.PUSH_ENABLED }}` 传给脚本，脚本内部判断；**不要在 job 上加 `if` 跳过**。

未设置或空字符串时，脚本按 `true` 处理；为了避免误解，建议一开始就显式设置。

### 7.3 允许工作流写仓库

工作流需要自动 commit `state/sent.json` 和 `state/last_run.json`：

1. **Settings → Actions → General → Workflow permissions**。
2. 选择 **Read and write permissions**。
3. 保存。
4. 如果默认分支有分支保护规则，确保 GitHub Actions bot 可以 push，或者为状态提交放行。
5. 工作流本身也已声明：

```yaml
permissions:
  contents: write
```

如果这里没权限，日志会出现 `403` / `Resource not accessible by integration`，见 [14.5](#145-contents-write-权限错误)。

---

## 8. 编辑 `config.yaml`

最少要改一项：**`ncbi.email` 改成你的真实邮箱**，否则脚本拒绝启动。

```yaml
timezone: Asia/Shanghai
max_articles: 5
initial_window_hours: 48
max_window_days: 7

ncbi:
  tool: "pubmed-daily-digest"
  email: "你的邮箱@your-hospital.org"   # 必须真实，不能保留 replace-with...
  retmax_per_journal: 20
  min_interval_seconds: 0.12
  timeout_seconds: 30
  max_retries: 4
```

其他常用项：

| 字段 | 作用 |
|---|---|
| `timezone` | 决定“当天 0 点”和日期边界，默认 `Asia/Shanghai` |
| `max_articles` | 每日最多几篇，默认 5 |
| `initial_window_hours` | 正常先查多少小时，默认 48 |
| `max_window_days` | 不足时最多放宽到几天，默认 7 |
| `ncbi.retmax_per_journal` | 每刊每轮最多取多少 PMID；20 足够选 5 篇 |
| `ncbi.min_interval_seconds` | NCBI 请求最小间隔；429 时可调大到 0.35 |
| `ncbi.max_retries` | NCBI 网络/429/5xx 的额外重试次数 |
| `llm.model` | 默认 `deepseek-chat`，需求指定这个模型 |
| `llm.temperature` | 默认 0.2 |
| `llm.max_retries` | 单篇翻译的额外重试次数 |
| `telegram.max_message_chars` | 默认 4096；一般不用改 |
| `paths.*` | 期刊和状态文件路径 |

注意：

- `initial_window_hours` 不能大于 `max_window_days × 24`。
- 不要把 API key 写进配置文件；API key 只从环境变量读取。
- `config.yaml` 里的邮箱会随仓库公开（如果仓库是 Public）。介意的话用 Private 仓库或专用邮箱。

---

## 9. 编辑 `journals.yaml`

### 9.1 结构

```yaml
groups:
  - name: 综合医学与顶刊
    journals:
      - name: "The New England Journal of Medicine"
        print_issn: "0028-4793"
        electronic_issn: "1533-4406"
        enabled: true
        priority: 1
```

- 共 10 组、45 本常见生物医学期刊。
- 每本都含：刊名、印刷版 ISSN、电子版 ISSN、`enabled`、`priority`。
- 默认只勾选 5 本，正好覆盖 5 个不同方向：

```text
The New England Journal of Medicine   priority 1
Cancer Cell                           priority 2
Circulation                           priority 3
The Lancet Infectious Diseases        priority 4
American Journal of Respiratory and Critical Care Medicine  priority 5
```

### 9.2 勾选和优先级

- `enabled: true`：参与抓取。
- `enabled: false`：不参与。
- **`priority` 越小越优先**，按 `(priority, 刊名)` 排序。
- 因为每天最多 5 篇，如果启用了超过 5 本，通常优先取 `priority` 最小的 5 本；只有前面的刊当天没有新文章时，后面的刊才会补位。
- 默认正好启用 5 本，所以每天 5 篇各来自一本。想要更多方向，可以：
  1. 关掉不想要的 5 本中的一本；
  2. 把新刊改成 `enabled: true`；
  3. 按希望的出现顺序调整 `priority`。
- 如果一本都不启用，脚本会报错；**暂停推送请用 `PUSH_ENABLED=false`，不要把所有期刊关掉**。

### 9.3 增加期刊

复制一个条目，填：

- `name`：显示名，可自由写。
- `print_issn`：印刷版 ISSN，格式 `1234-5678` 或 `1234-567X`。
- `electronic_issn`：电子版 ISSN。
- `enabled` / `priority`。

ISSN 可在以下地方核对：

- ISSN Portal：<https://portal.issn.org/>
- NLM Catalog：<https://www.ncbi.nlm.nih.gov/nlmcatalog/>

本项目不读取影响因子，期刊选择完全由你本地勾选决定。

### 9.4 YAML 常见错误

- `enabled: "false"` 是字符串，不是布尔值，脚本会报错；写成 `enabled: false`。
- ISSN 不要漏前导零；必须保留 `0028-4793` 这种 4+4 格式。
- 中文组名、英文刊名都可以；冒号、`#` 等特殊字符多时建议加双引号。
- 缩进必须用空格，不要用 Tab。

---

## 10. 手动 dry-run 测试

`--dry-run` 的语义：

- 会请求 PubMed、会调用 DeepSeek 翻译；
- **不会发送 Telegram**；
- **不会写 `state/sent.json`**；
- **不会更新 `state/last_run.json`**；
- 会把每篇最终消息打印到日志/终端。

### 10.1 本地 dry-run（可选，推荐先做）

PowerShell：

```powershell
$env:NCBI_API_KEY = "你的 NCBI key"
$env:LLM_API_KEY = "你的 DeepSeek key"
# dry-run 不需要 Telegram
python -m pubmed_digest --dry-run
```

macOS / Linux：

```bash
export NCBI_API_KEY="你的 NCBI key"
export LLM_API_KEY="你的 DeepSeek key"
python -m pubmed_digest --dry-run
```

如果只想测试 GitHub 上的完整环境，跳到 10.2。

本地检查点：

- 日志应显示 `DRY RUN：PUSH_ENABLED=true...`；
- 每个期刊的命中数量；
- 最多 5 篇预览；
- 消息里有中文标题、英文标题、期刊、日期、DOI、PMID、中文摘要、原文链接；
- 没有 Telegram 发送日志；
- `state/sent.json` 和 `state/last_run.json` 没有被修改。

如果输出 0 篇：

- 确认 `journals.yaml` 里至少 5 本（或任意一本）`enabled: true`；
- 确认所选日期窗口内确实有新文章；
- 检查期刊 ISSN 是否正确；
- `hasabstract[text]` 会排除没有摘要的记录；
- 如果最近运行过，可能都已记录在 `sent.json`。

### 10.2 GitHub Actions 上的 dry-run

1. 进入仓库 **Actions → PubMed Daily Digest**。
2. 点 **Run workflow**。
3. 分支选 `main`。
4. 把 `dry_run` 设为 `true`。
5. 点绿色 **Run workflow**。
6. 打开这次运行，查看 **Run digest** 日志。

预期：

- 日志出现 `DRY RUN`；
- 不发送 Telegram；
- 运行结束后 **没有** 新的状态 commit。

> dry-run 也会消耗 DeepSeek token，因为要真实测试翻译。

### 10.3 跑单元测试（可选）

```bash
python -m unittest discover -s tests -t . -v
```

测试全部使用 mock，不访问 NCBI / Telegram / DeepSeek，也不需要任何 key。

---

## 11. 正式启用定时

### 11.1 先手动实跑一次

1. 确认 `PUSH_ENABLED` 变量为 `true`。
2. Actions → PubMed Daily Digest → Run workflow。
3. `dry_run` 保持 `false`。
4. 运行完成后检查：
   - Telegram 私聊收到最多 5 条消息；
   - 仓库出现一次 `chore: update PubMed digest state [skip ci]` commit；
   - `state/sent.json` 里有本次 PMID；
   - `state/last_run.json` 里 `was_enabled: true`，`last_run_at` 是 UTC 时间。

如果手动实跑失败，先按 [14. 常见错误排查](#14-常见错误排查) 处理，不要急着开定时。

### 11.2 定时规则

`.github/workflows/daily.yml` 中：

```yaml
on:
  schedule:
    # 北京时间 08:07 = UTC 00:07
    # cron 使用 UTC；需求建议 7 0 * * *
    - cron: "7 0 * * *"
  workflow_dispatch:
    inputs:
      dry_run:
        type: boolean
        default: false
```

- `7 0 * * *` 表示 UTC 每天 00:07，即北京时间 08:07（UTC+8）。
- 需求写的“8:00 对应 UTC 0:00，建议 `7 0 * * *`”：本仓库采用 08:07，避开整点。
- GitHub 的 schedule 可能延迟几分钟到几十分钟，不能保证 08:07:00 准点。
- schedule **只会在默认分支上运行**。如果工作流在别的分支，先合并到默认分支。
- 公共仓库的定时工作流如果长期无活动，可能被 GitHub 停用，见 [14.6](#146-schedule-60-天无活动被停用)。

### 11.3 验证定时

- 第二天 08:07 后查看 Actions 运行记录。
- 查看 Telegram 是否收到。
- 查看是否有状态 commit。
- 如果没有按时运行，先看 Actions 页面有没有被禁用，再看默认分支和 cron。

---

## 12. 日常开关与手动补发

### 12.1 暂停 / 恢复（推荐方式）

**暂停：**

1. Settings → Secrets and variables → Actions → Variables。
2. 把 `PUSH_ENABLED` 改为 `false`。
3. 保存。下一次定时运行（或手动 Run workflow）时：
   - 不抓取；
   - 不翻译；
   - 不推送；
   - 只更新 `last_run_at` 和 `was_enabled: false`，并 commit `last_run.json`。

**恢复：**

1. 把 `PUSH_ENABLED` 改为 `true`。
2. 下一次运行时，脚本读到 `was_enabled: false`：
   - 窗口下限 = **Asia/Shanghai 当天 00:00**；
   - **不补发关闭期间的文章**；
   - 只抓当天 0 点以后的新文章。

注意：暂停语义依赖“关闭期间至少跑过一次并写入 `was_enabled: false`”。如果改完变量后工作流一直没运行就改回 true，脚本无法知道中间关闭过。因此：

- 改 `PUSH_ENABLED=false` 后，最好手动 Run workflow 一次，确认 `last_run.json` 已更新；
- 不要用其它方式“假装”关闭。

### 12.2 为什么不能用 Actions 页面的 Disable workflow

**不要用 Actions 页面 Disable workflow 当日常开关，否则会破坏不补发语义。**

原因：

- 在 Actions 页面禁用工作流后，定时任务根本不运行；
- 脚本没有机会写 `last_run_at` 和 `was_enabled: false`；
- 你重新启用时，`last_run.json` 仍可能是 `was_enabled: true`；
- 脚本会按正常 48 小时窗口处理，而不是“当天 0 点”，于是可能把关闭期间的文章补发出来。

Actions 页面的 Disable 只适合“我要彻底停掉这个仓库的 Actions”，不适合日常暂停。日常请用 `PUSH_ENABLED`。

### 12.3 手动补发（推荐先跑 dry-run）

“补发”分几种情况：

**情况 A：某次发送失败，文章还在窗口内**

- 发送失败的 PMID **没有**写入 `sent.json`；
- 直接 Actions → Run workflow（`dry_run: false`），脚本会在 48 小时（不足时 7 天）窗口内重新找到它；
- 已发送的会因 `sent.json` 去重跳过。

**情况 B：想补最近 7 天内、但已经超出 48 小时的文章**

临时把 `config.yaml` 改成：

```yaml
initial_window_hours: 168   # 7 天
max_window_days: 7
```

然后手动 Run workflow 一次，最后恢复 `48`。这只是改变本次窗口，不会关闭去重；已发送的仍然跳过。

**情况 C：想补更早的文章（超出 7 天）**

这是有意的例外，不是默认语义。可以临时改大：

```yaml
initial_window_hours: 168
max_window_days: 14
```

运行一次后恢复默认。注意这会扩大抓取/翻译成本，也可能抓到你不想要的老文章。**不要**通过 `PUSH_ENABLED=false → true` 来尝试补发，那会明确从当天 0 点开始，不会补。

**情况 D：想重发一篇已经发过的文章**

1. 打开 `state/sent.json`；
2. 删除对应 PMID 的键（先备份）；
3. commit 这次修改；
4. 在文章仍处于当前窗口时手动运行；
5. 如果不确定，先 `dry_run: true` 预览。

### 12.4 开关和补发的边界

- `PUSH_ENABLED=false` 不会“记住”关闭期间的文章队列，所以恢复后不补。
- 手动 run 是正常窗口逻辑，不是无限历史回填。
- `--dry-run` 不写状态，所以反复 dry-run 不会导致正式运行漏发。
- 任何手动改窗口/状态的操作，建议先 dry-run，再正式 run。

---

## 13. 状态文件

### 13.1 `state/sent.json`

```json
{
  "version": 1,
  "sent": {
    "39740051": {
      "sent_at": "2026-12-07T00:12:34Z",
      "journal": "The New England Journal of Medicine"
    }
  }
}
```

- 键是 PMID；有记录就表示“已成功发送”，后续跳过。
- 只有 Telegram 返回成功后才写入。
- 发送失败不写，下一轮可重试。
- 文件由脚本原子写入（先写 `.tmp` 再替换），正常情况下不会写坏。
- 如果手工编辑，保持 JSON 合法；不确定就恢复 Git 历史版本。

### 13.2 `state/last_run.json`

```json
{
  "last_run_at": "2026-12-07T00:12:40Z",
  "was_enabled": true
}
```

- `last_run_at`：UTC ISO 时间，每次正常/关闭运行后更新。
- `was_enabled`：
  - `true`：上次是开启运行；
  - `false`：上次是关闭运行（或明确关闭）；
  - `null` / 文件缺失：没有历史，首次按正常 48 小时处理。
- 重新开启的“当天 0 点、不补发”就是靠 `was_enabled: false` 判断的。

### 13.3 注意

- `dry_run` 不写这两个文件。
- `PUSH_ENABLED=false` 只写 `last_run.json`。
- Actions 每天自动 commit 这两个文件；不要把它们放进 `.gitignore`。
- 如果状态文件损坏，脚本会**报错退出**，不会冒险继续导致重复推送；从 Git 历史恢复即可。

---

## 14. 常见错误排查

### 14.1 `chat_id` 为空 / chat not found / bot blocked

**现象：**

```text
TELEGRAM_CHAT_ID 为空...
400 Bad Request: chat not found
403 Forbidden: bot was blocked by the user
```

**排查：**

1. 是否真的给 bot 发过消息？只点 Start 不够，发一句 `hello`。
2. 是否用同一个 bot 的 token 调 `getUpdates`？
3. `getUpdates` 是否返回 `{"ok":true,"result":[]}`？再发消息并刷新。
4. 是否用了群组/频道的负数 ID？本项目只允许私聊正整数。
5. 是否把 `@username` 填进 chat_id？不行，必须数字 ID。
6. 是否在 Telegram 里把 bot 拉黑了？解除后重新 Start。
7. 配置过 webhook 时，`getUpdates` 会为空；先删除 webhook。
8. Secret 里是否多了空格/换行？脚本会 strip，但最好重新粘贴纯数字。

### 14.2 Telegram 截断 / 400 message is too long

**现象：**

```text
Bad Request: message is too long
```

**排查：**

- 单条上限 4096；代码已经按 UTF-16 长度截断，并追加原文链接。
- 如果是自己改过 `telegram.max_message_chars`，确认它不超过 4096；可以先调到 3900。
- 消息里不要自行加入超长 Markdown/HTML；本项目使用纯文本。
- 看日志里是否出现 `内容已截断`；如果链接本身都放不下，会抛错（正常 DOI/PubMed 链接不会）。

### 14.3 NCBI 429 / rate limit

**现象：**

```text
HTTP 429
```

**排查：**

1. `NCBI_API_KEY` 是否正确、是否过期；没有 key 时限速更低。
2. `ncbi.email` / `ncbi.tool` 是否真实、非空。
3. 是否多个任务共用同一个 key/IP 同时跑；本工作流有 `concurrency` 防止自身重叠，但别的项目也可能占用配额。
4. 把 `ncbi.min_interval_seconds` 从 `0.12` 调到 `0.35` 或 `1.0`。
5. 降低 `retmax_per_journal`（20 → 10）或减少启用期刊。
6. 脚本会按 `Retry-After` 和指数退避重试；429 持续时先等待，不要连续手动触发。

### 14.4 DeepSeek JSON 解析失败

**现象：**

```text
模型 JSON 解析失败
模型返回的分段数量与原文不一致
第 N 段标签变了
DeepSeek 未返回 choices
```

**排查：**

- 检查 `llm.base_url` 是否为 `https://api.deepseek.com`，`llm.model` 是否为 `deepseek-chat`。
- 检查 `LLM_API_KEY` 是否有效、余额是否充足（401/402 不会无限重试）。
- 代码会重试 2 次；仍失败时该篇显示“翻译失败，见原文”，不会中断整批。
- 如果模型偶尔不遵守标签，可在 `pubmed_digest/translate.py` 的提示词中加强约束；不要改成“让模型自由发挥”。
- 解析失败不会补数据或改结论，只会标注失败，符合“不伪造内容”的要求。
- 若日志显示 429/超时，按网络/配额处理，不是 JSON 本身的问题。

### 14.5 `contents write` 权限错误

**现象：**

```text
remote: Permission to ... denied
Resource not accessible by integration
403
```

**排查：**

1. Settings → Actions → General → Workflow permissions → **Read and write**。
2. `.github/workflows/daily.yml` 是否有：
   ```yaml
   permissions:
     contents: write
   ```
3. 默认分支是否被保护，是否禁止 GitHub Actions bot push。
4. 是否有其他人同时改了仓库，导致 `git push` 冲突；工作流会自动 `git pull --rebase` 重试 3 次，仍失败就手动重跑。
5. 如果是 fork 仓库，Actions 默认可能没有写权限；在自己的仓库运行。

### 14.6 `schedule` 60 天无活动被停用

GitHub 对公共仓库的定时工作流有“长期无活动自动停用”的策略（常见说法是 60 天）。表现是：Actions 里工作流被标为 disabled，定时不再触发。

处理：

1. 打开 **Actions**，选择 `PubMed Daily Digest`；
2. 点 **Enable workflow**（如果显示 disabled）；
3. 手动 **Run workflow** 一次；
4. 之后保持仓库有活动。每天自动 commit 状态通常就算活动，但 GitHub 策略可能调整，以页面提示为准；
5. 如果长时间不推送，建议定期看一次 Actions 是否仍启用。

**再次强调：不要把 Disable workflow 当日常暂停开关**；日常暂停用 `PUSH_ENABLED=false`。如果确实用 Disable 停了很久，重新启用后请检查 `last_run.json`，并理解这一次可能按正常窗口处理。

### 14.7 工作流完全不运行

- schedule 只在**默认分支**生效；确认 `.github/workflows/daily.yml` 在默认分支。
- cron 是 UTC；确认没有把北京时间直接写进 cron。
- GitHub Actions 被仓库设置禁用。
- 运行时间可能延迟；不要因为晚几分钟就认为失败。
- 手动 `workflow_dispatch` 是否能跑？如果不能，先看 YAML 语法和 Actions 权限。

### 14.8 0 篇文章

- `journals.yaml` 中启用的期刊在窗口内没有新文章（周末/假期很常见）。
- `hasabstract[text]` 排除了无摘要记录。
- ISSN 填错，命中数为 0。
- 文章都已出现在 `sent.json`。
- 窗口是 EDAT 日期粒度；跨时区边界时以北京时间日期计算。
- 日志会打印每本刊的命中数，先看那里。

### 14.9 配置错误

- `ncbi.email` 仍是 `replace-with-your-email@example.com`：改成真实邮箱。
- `enabled: "false"` 加了引号：去掉引号。
- ISSN 格式错误：必须是 `NNNN-NNNX`。
- YAML 缩进错误：用空格，检查 `groups` / `journals` 层级。
- 所有期刊都 `enabled: false`：脚本会报错；暂停请用 `PUSH_ENABLED=false`。
- `initial_window_hours > max_window_days × 24`：脚本会报错。
- `telegram.max_message_chars > 4096`：脚本会报错。

### 14.10 状态文件损坏

```text
状态文件无法读取...
```

- 不要直接删除后继续跑，否则可能重复推送。
- 从 Git 历史恢复 `state/sent.json` / `state/last_run.json` 的上一个正常版本。
- 如果是第一次部署且没有历史，可以恢复为初始空状态。

### 14.11 翻译/网络超时

- 检查运行环境能否访问 `api.deepseek.com` 和 `eutils.ncbi.nlm.nih.gov`。
- `llm.timeout_seconds` 默认 90 秒；网络慢可以适当调大。
- 单篇失败不会影响其他篇；看日志里的 `翻译失败`。
- 如果 DeepSeek 返回 401/402，先处理 key/余额，重试不会解决。

---

## 15. 成本与安全

### 15.1 成本

- **NCBI E-utilities**：免费，但必须遵守使用政策、限速和 tool/email 要求。
- **Telegram Bot API**：免费。
- **GitHub Actions**：公共仓库通常有免费额度；私有仓库按账户分钟数计费。
- **DeepSeek**：按 token 计费。每天 5 篇、约 150 篇/月；每篇输入包括标题+摘要（通常几千字符），输出是中文译文。实际费用取决于 DeepSeek 当前价格、摘要长度和重试次数。
  - `llm.max_tokens` 限制单篇输出；
  - `--dry-run` **也会**调用 DeepSeek，仍会产生费用；
  - 翻译失败重试会增加调用次数。
  - 价格请以 DeepSeek 官方页面为准，本仓库不写死单价。
- 减少成本的办法：减少启用期刊、降低 `max_articles`、缩短摘要（不建议，可能丢信息）、减少失败重试。

### 15.2 密钥安全

- 四个密钥只通过环境变量/Secrets 注入，不写进代码和配置文件。
- 代码不会把 token/API key 打进日志；HTTP 错误做了脱敏。
- Telegram bot token 等同于 bot 的完全控制权：泄露后别人可以发消息、读更新。泄露后到 BotFather `/revoke` 重新生成。
- DeepSeek key、NCBI key 泄露后立即在对应控制台撤销/轮换。
- 不要把 `.env` 提交到 Git；本项目不依赖 `.env` 文件，直接使用环境变量。
- 不要接受陌生人发来的 token 或“帮你配置”的请求。

### 15.3 仓库隐私

- Public 仓库中 `config.yaml` 的邮箱、`state/sent.json` 的 PMID/期刊/发送时间会公开。
- 介意的话使用 Private 仓库，或用一个专用邮箱。
- 推送内容本身只存在 Telegram，不在仓库里保存全文摘要。
- GitHub Actions 的日志会显示文章标题和部分错误；不要把 PHI/患者数据放进摘要（PubMed 摘要本身是公开文献）。

### 15.4 运行安全

- 工作流只响应 `schedule` 和 `workflow_dispatch`，不响应 `pull_request`，因此 fork PR 不会拿到 Secrets。
- 只使用官方 E-utilities，不访问未知网页，降低注入风险。
- 翻译提示词明确“只翻译、不补数据、不改结论”，但仍建议人工抽查重要结论。
- 本项目不是医疗建议；推送内容仅供科研/阅读参考。

---

## 16. 设计边界（有意不做的事）

- **不抓网页**：只调用 `esearch` 和 `efetch` XML。
- **不计算影响因子**：期刊选择由本地 `journals.yaml` 决定。
- **不补发关闭期间的文章**：`PUSH_ENABLED` 由 false 变 true 时从当天 0 点开始。
- **不在 job 层用 `if` 跳过**：开关交给脚本，确保关闭时仍能写 `was_enabled: false`。
- **不把长文拆成多条**：每篇一条，超过 4096 截断并附原文链接。
- **不伪造翻译**：翻译失败就标注“翻译失败，见原文”，不补数据、不改结论。
- **不在 dry-run 中写状态**：方便反复测试。

---

## 17. 本地开发与测试

```bash
python -m venv .venv
.\.venv\Scripts\Activate.ps1   # Windows
# source .venv/bin/activate    # macOS/Linux
python -m pip install -r requirements.txt
python -m unittest discover -s tests -t . -v
```

测试覆盖：

- PubMed XML 解析、嵌套标签、空标签、DOI/无 DOI；
- round_robin 的优先级、循环、去重；
- 48 小时/7 天窗口、重新开启当天 0 点；
- 消息字段、`今日 N 篇`、4096 截断和链接保留；
- 翻译 JSON 解析、标签校验、超时重试、401 不重试；
- 发送失败不写 sent、翻译失败继续；
- disabled 模式不抓取、不写 sent、只写 last_run；
- dry-run 不发送、不写两个状态文件；
- 工作流 cron、permissions、变量传递。

运行真实 dry-run：

```bash
python -m pubmed_digest --dry-run
```

指定其他配置文件：

```bash
python -m pubmed_digest --config path/to/config.yaml --journals path/to/journals.yaml --dry-run
```

查看帮助：

```bash
python -m pubmed_digest --help
```

---

## 18. 快速检查清单

- [ ] `config.yaml` 的 `ncbi.email` 已改成真实邮箱。
- [ ] 四个 Secrets 名称完全正确：`TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID`、`LLM_API_KEY`、`NCBI_API_KEY`。
- [ ] Repository Variable `PUSH_ENABLED=true`（或明确 false）。
- [ ] `journals.yaml` 至少有一本 `enabled: true`，默认 5 本。
- [ ] Actions 的 Workflow permissions 是 **Read and write**。
- [ ] 手动 `dry_run: true` 成功，且没有状态 commit。
- [ ] 手动 `dry_run: false` 成功，Telegram 收到消息，状态已 commit。
- [ ] 默认分支上有 `.github/workflows/daily.yml`。
- [ ] 知道日常暂停用 `PUSH_ENABLED=false`，不是 Actions Disable。
- [ ] 重新开启不会补发关闭期间文章，这是预期行为。
