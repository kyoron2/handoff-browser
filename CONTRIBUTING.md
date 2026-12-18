# Contributing to Handoff (`handoff-browser`)

感谢你考虑为 Handoff 贡献代码、文档或反馈！无论你是提交一个 Bug 报告、改进文档，还是新增功能，都非常欢迎。

---

## 本地开发环境搭建

环境要求：Python 3.10+、Node.js（用于前端语法校验）、Microsoft Edge 或 Google Chrome。

```bash
git clone https://github.com/kyoron2/handoff-browser.git
cd handoff-browser
python -m venv .venv
.\.venv\Scripts\activate      # macOS/Linux: source .venv/bin/activate
pip install -e . --no-build-isolation --no-deps
```

---

## 提交 PR 前必跑检查

在提交任何代码改动前，请确保以下全部检查通过：

```powershell
# Windows PowerShell
.venv\Scripts\python.exe tests\test_hub.py
.venv\Scripts\python.exe tests\test_mcp_and_features.py
node --check web\app.js
```

```bash
# macOS / Linux
.venv/bin/python tests/test_hub.py
.venv/bin/python tests/test_mcp_and_features.py
node --check web/app.js
```

---

## 安全与兼容性红线

1. **绝不修改本地保险库与 `.ghub` 备份的加解密兼容格式**（例如 `hub/dpapi.py` 中的 DPAPI entropy）。
2. **绝不实现跨浏览器 Cookie 提取/解密或密码数据库读取**，所有调试与本地服务端口严格绑定 `127.0.0.1`。
3. **绝不提交本地数据与运行产物**：`data/`、`*.db`、`*.ghub`、`profiles/`、`.venv/`、`dist/`、`build/`。

---

## 提交信息规范

推荐遵循以下简洁格式（总长度 ≤ 50 字）：

```text
<type>[<模块>]:<简明修改说明>
```

其中 `<type>` 可选：`feat`、`fix`、`refactor`、`docs`、`test`、`chore`。
示例：`feat[账号总览]:新增置顶与标签筛选`

---

## 报告安全漏洞

如果你发现了潜在的安全漏洞，请**不要**公开提交 Issue，请通过 GitHub 仓库的 **Private Vulnerability Reporting**（私有安全公告）联系维护者，详情见 [SECURITY.md](./SECURITY.md)。
