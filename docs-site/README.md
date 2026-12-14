# Handoff 独立文档站（`docs-site/`）

本目录是 **Handoff (`handoff-browser`)** 的独立静态文档站源码，基于 [VitePress](https://vitepress.dev/) 构建：

- **默认语言**：简体中文（根路径 `/`）
- **英文镜像**：English（`/en/`）
- **独立构建**：拥有独立的 `package.json`，不污染主项目 Python 环境，也不进入 `.exe` 或 PyPI 打包产物。

---

## 本地开发与预览

前置要求：**Node.js 18+**（推荐 LTS 版本）。

```bash
cd docs-site

# 1. 安装依赖
npm install

# 2. 启动本地热更新预览（默认 http://localhost:5173）
npm run docs:dev

# 3. 执行生产构建（同时自动检查站内死链）
npm run docs:build

# 4. 本地预览生产构建产物
npm run docs:preview
```

> **提示**：文档站开发端口默认使用 `5173` / `4173`，与 Handoff 桌面端端口无关，互不干扰。

---

## 部署到 Cloudflare Pages 并绑定自定义域名

推荐使用 **Cloudflare Pages** 实现免费、全球加速、推代码即自动部署。

### 1. 创建 Pages 项目

1. 登录 [Cloudflare Dashboard](https://dash.cloudflare.com/)，进入 **Workers & Pages** → **Create** → **Pages** → **Connect to Git**。
2. 选择本仓库 `handoff-browser`。
3. 在构建设置（Build settings）中填写：
   - **Production branch**：`main`
   - **Framework preset**：`VitePress`（或选 `None` 手动填写以下项）
   - **Root directory (advanced)**：`docs-site`
   - **Build command**：`npm run docs:build`
   - **Build output directory**：`.vitepress/dist`
4. 展开 **Environment variables (advanced)**，建议添加：
   - `NODE_VERSION` = `20`
5. 点击 **Save and Deploy**，等待首次构建完成（约 30–60 秒），即可通过 `*.pages.dev` 访问预览。

### 2. 绑定自定义域名

1. 进入刚才创建的 Pages 项目 → 切换到 **Custom domains** 标签页。
2. 点击 **Set up a custom domain**，输入目标域名（例如 `docs.example.com`）。
3. 按页面提示完成 DNS 解析：
   - 如果域名已托管在 Cloudflare DNS：点击 **Activate domain** 自动添加 CNAME 记录并签发 HTTPS 证书。
   - 如果域名托管在第三方 DNS 服务商：在服务商处添加一条 `CNAME` 记录，主机记录填 `docs`（或根域名按服务商指引），记录值指向你的 `<project>.pages.dev`。
4. 等待 SSL 证书生效（通常 1–5 分钟），即可通过自定义域名访问文档站。

> **说明**：`docs-site/.vitepress/config.mts` 已配置 `base: '/'` 与 `cleanUrls: true`，开箱即适配 Cloudflare Pages 自定义域名。

---

## 目录结构

```text
docs-site/
├── package.json
├── .vitepress/
│   ├── config.mts          # 站点配置、中英双语导航与本地搜索
│   └── theme/              # 品牌配色与明暗主题样式
├── public/                 # 站点图标与静态资源
├── index.md                # 中文首页（默认）
├── guide/                  # 中文核心指南
├── mcp/                    # 中文 AI Agent / MCP 指南
├── reference/              # 中文 CLI 参考、排错、安全模型与更新日志
└── en/                     # 与中文完全镜像的英文文档
```
