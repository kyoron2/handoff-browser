# MCP 工具参考

通过 `handoff mcp-server` 接入后，你的 AI Agent 会同时获得两类能力：

1. **8 个 Handoff 核心工具**：负责多账号发现、独立窗口启停、标签页查看、实时 2FA 动态码获取，以及 Playbooks 操作剧本的读写。
2. **无状态多账号 Playwright 路由工具（`browser_*(account="...")`）**：直接透传官方 `@playwright/mcp` 的全部网页操控能力，按账号自动隔离。

## 账号匹配规则

所有需要传入 `account` 参数的工具，均支持以下任意一种写法（自动智能匹配）：

- **账号 ID**（精确匹配）
- **显示别名（Label）**（如 `"work"`、`"运营号"`，不区分大小写）
- **绑定邮箱**（不区分大小写）
- **唯一前缀**（当 ID 或别名前缀仅匹配到一个账号时自动命中）

## 一、8 个核心工具

### 1. `list_accounts`

列出所有已配置的独立窗口账号，包括实时运行状态、本机 CDP 端口、脱敏后的代理配置及该账号可用的 Playbooks 列表。

- **参数**：无
- **典型返回字段**：`accounts`（含 `id`、`label`、`email`、`tier`、`browser`、`running`、`cdp_port`、`proxy`、`available_playbooks`）、`count`

### 2. `open_account`

按账号启动或复用对应的独立窗口，默认开启仅限本机 `127.0.0.1` 的 CDP 远程调试，并返回 CDP 端点与可用剧本摘要。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| :--- | :--- | :---: | :---: | :--- |
| `account` | `string` | 是 | — | 账号 ID、别名或邮箱 |
| `enable_cdp` | `boolean` | 否 | `true` | 是否开启仅限本机的 CDP 调试端口 |
| `url` | `string` | 否 | — | 启动时直接打开的 `http://` 或 `https://` 网址 |

- **典型返回字段**：`account_id`、`label`、`email`、`reused`、`cdp_http`、`cdp_ws`、`cdp_port`、`proxy`（已脱敏）、`available_playbooks`

### 3. `stop_account`

干净关闭指定账号正在运行的独立窗口进程，并同时释放其关联的 Playwright 代理进程。

| 参数 | 类型 | 必填 | 说明 |
| :--- | :--- | :---: | :--- |
| `account` | `string` | 是 | 账号 ID、别名或邮箱 |

- **典型返回字段**：`ok`、`stopped`、`account_id`、`label`、`email`

### 4. `list_tabs`

通过本机 CDP 接口，列出指定运行中账号独立窗口内所有已打开的页面标签。

| 参数 | 类型 | 必填 | 说明 |
| :--- | :--- | :---: | :--- |
| `account` | `string` | 是 | 账号 ID、别名或邮箱（需先处于开启 CDP 的运行状态） |

- **典型返回字段**：`account_id`、`label`、`cdp_port`、`tabs`（每项包含 `id`、`title`、`url`）

### 5. `open_url_in_account`

确保目标账号的独立窗口处于带 CDP 的运行状态，并在其中打开指定网址（若窗口已运行则新建标签页打开，未运行则直接拉起并打开）。

| 参数 | 类型 | 必填 | 说明 |
| :--- | :--- | :---: | :--- |
| `account` | `string` | 是 | 账号 ID、别名或邮箱 |
| `url` | `string` | 是 | 目标 `http://` 或 `https://` 网址 |

- **典型返回字段**：`account_id`、`label`、`url`、`cdp_port`、`cdp_http`、`method`（`cdp_new_tab` 或 `launch`）

### 6. `get_totp`

获取指定账号当前的实时 6 位 2FA（TOTP）动态码及剩余有效秒数。

| 参数 | 类型 | 必填 | 说明 |
| :--- | :--- | :---: | :--- |
| `account` | `string` | 是 | 账号 ID、别名或邮箱（需在密钥库中配置了 TOTP 密钥） |

- **典型返回字段**：`account_id`、`label`、`email`、`code`（6 位数字）、`remaining`（剩余秒数）、`period`（通常为 `30`）

::: tip 安全边界
`get_totp` **绝不返回**原始 TOTP 密钥、账号密码或备用恢复码，大模型只能看到当前 30 秒内有效的临时 6 位数字。
:::

### 7. `get_playbooks`

读取指定账号或站点下已沉淀的网页操作剧本（Playbooks）。

| 参数 | 类型 | 必填 | 说明 |
| :--- | :--- | :---: | :--- |
| `account` | `string` | 是 | 账号 ID、别名或邮箱 |
| `name` | `string` | 否 | 剧本名称、slug 或 `<site>/<slug>`；**省略时仅返回轻量元数据列表**，传入时返回完整操作步骤 |

- **典型返回字段**：
  - 省略 `name`：`playbooks` 列表（含 `id`、`name`、`description`、`site`、`scope`、`source`、`status`、`warnings`）
  - 传入 `name`：`playbook` 详情（含完整 `content`、`warnings` 与 `security_notice`）

### 8. `save_playbook`

在完成一次可复用的网页操作后，将验证过的步骤沉淀为草稿剧本，供后续会话或其他 AI Agent 直接复用。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| :--- | :--- | :---: | :---: | :--- |
| `account` | `string` | 是 | — | 账号 ID、别名或邮箱 |
| `name` | `string` | 是 | — | 简短清晰的操作标题（如 `"导出创作者昨日数据"`） |
| `description` | `string` | 是 | — | 一句话说明何时使用该剧本 |
| `content` | `string` | 是 | — | Markdown 步骤、目标网址、稳定的角色/文本选择器与可选只读 JS 片段 |
| `site` | `string` | 否 | 自动推断 | 网站域名（如 `douyin.com`、`mail.google.com`） |
| `scope` | `string` | 否 | `"account"` | `"account"`（仅绑定当前账号）或 `"all"`（同站点全部账号共享） |

::: warning 草稿与防篡改保护
Agent 通过 `save_playbook` 写入的剧本**永远标记为 `draft`（未审核草稿）**，且无法覆盖你手动编写或已审核通过（`verified`）的剧本。详见 [Playbooks 操作剧本](/mcp/playbooks)。
:::

## 二、无状态多账号 Playwright 路由（`browser_*(account="...")`）

除了上述 8 个核心工具，`handoff mcp-server` 会自动发现并暴露官方 `@playwright/mcp` 提供的所有网页操控工具，例如：

- `browser_navigate(account="work", url="https://...")`
- `browser_snapshot(account="work")`
- `browser_click(account="work", ...)`
- `browser_type(account="work", ...)`
- `browser_take_screenshot(account="work", ...)`
- `browser_evaluate(account="work", ...)`
- 以及其他全部 `browser_*` 工具

### 路由代理的工作机制

1. **自动注入必填 `account` 参数**：每个透传的 `browser_*` 工具都会增加必填的 `account` 字段，让大模型在每次调用时显式声明要操作哪个账号。
2. **按需懒启动与独立池化**：当你第一次对 `work` 调用 `browser_navigate(account="work", ...)` 时，Handoff 会自动：
   - 确保 `work` 的独立窗口已以本地 CDP 模式运行；
   - 为 `work` 启动专属的 Playwright MCP 工作进程并连接到该账号的本机 CDP 端口；
   - 剥离 `account` 参数后将原始调用转发给该工作进程。
3. **跨账号零污染**：同时操作 `work` 和 `personal` 时，两个账号各自拥有独立的浏览器进程和独立的 Playwright 工作进程，不会发生焦点错乱或 Cookie 串号。
4. **空闲自动回收**：任务结束后，调用 `stop_account`（或在空闲超时后由系统自动回收）即可同时释放独立窗口与对应 Playwright 进程。
