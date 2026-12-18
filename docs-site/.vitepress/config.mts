import { defineConfig } from 'vitepress'

export default defineConfig({
  base: process.env.DOCS_BASE || '/',
  cleanUrls: true,
  lastUpdated: true,

  head: [
    ['link', { rel: 'icon', type: 'image/svg+xml', href: '/favicon.svg' }],
    ['meta', { name: 'theme-color', content: '#2563EB' }],
  ],

  themeConfig: {
    logo: '/favicon.svg',
    siteTitle: 'Handoff',

    socialLinks: [
      { icon: 'github', link: 'https://github.com/kyoron2/handoff-browser' },
    ],

    search: {
      provider: 'local',
      options: {
        locales: {
          root: {
            translations: {
              button: {
                buttonText: '搜索文档',
                buttonAriaLabel: '搜索文档',
              },
              modal: {
                noResultsText: '没有找到相关内容',
                resetButtonTitle: '清除搜索条件',
                displayDetails: '显示详情',
                footer: {
                  selectText: '选择',
                  navigateText: '切换',
                  closeText: '关闭',
                },
              },
            },
          },
        },
      },
    },
  },

  locales: {
    root: {
      label: '简体中文',
      lang: 'zh-CN',
      title: 'Handoff 文档',
      description: '你负责登录，AI 负责干活。为每个账号提供独立、持久化、可随时交接给 AI Agent 的本地独立窗口。',
      themeConfig: {
        nav: [
          { text: '快速上手', link: '/guide/quickstart', activeMatch: '/guide/quickstart' },
          { text: '核心指南', link: '/guide/isolated-window', activeMatch: '/guide/' },
          { text: 'AI Agent / MCP', link: '/mcp/overview', activeMatch: '/mcp/' },
          { text: 'CLI 参考', link: '/reference/cli', activeMatch: '/reference/cli' },
          { text: '安全与排错', link: '/reference/security-model', activeMatch: '/reference/' },
        ],
        sidebar: [
          {
            text: '入门指南',
            items: [
              { text: '快速上手', link: '/guide/quickstart' },
              { text: '什么是「独立窗口」', link: '/guide/isolated-window' },
            ],
          },
          {
            text: '核心功能',
            items: [
              { text: '账号登录与本地克隆', link: '/guide/accounts-and-clone' },
              { text: '本地安全与多端同步', link: '/guide/security-and-sync' },
              { text: '代理配置（HTTP / SOCKS5）', link: '/guide/proxy' },
              { text: '高级预设：FlClash 分流', link: '/guide/proxy-flclash' },
              { text: 'Windows OAuth 链接路由', link: '/guide/oauth-router' },
            ],
          },
          {
            text: 'AI Agent 与 MCP',
            items: [
              { text: '统一 MCP 服务端接入', link: '/mcp/overview' },
              { text: 'MCP 工具与多账号路由', link: '/mcp/tools' },
              { text: 'Playbooks 工作流剧本', link: '/mcp/playbooks' },
              { text: 'Agent Skill 与单账号 CDP', link: '/mcp/skill-and-cdp' },
            ],
          },
          {
            text: '参考与支持',
            items: [
              { text: 'CLI 命令参考', link: '/reference/cli' },
              { text: '常见问题与排错', link: '/reference/troubleshooting' },
              { text: '安全模型', link: '/reference/security-model' },
              { text: '更新日志', link: '/reference/changelog' },
            ],
          },
        ],
        outline: {
          label: '本页目录',
          level: [2, 3],
        },
        docFooter: {
          prev: '上一页',
          next: '下一页',
        },
        lastUpdated: {
          text: '最后更新于',
        },
        darkModeSwitchLabel: '外观',
        lightModeSwitchTitle: '切换到浅色模式',
        darkModeSwitchTitle: '切换到深色模式',
        sidebarMenuLabel: '菜单',
        returnToTopLabel: '返回顶部',
        langMenuLabel: '切换语言',
        footer: {
          message: '基于 MIT 协议开源 · 100% 本地运行 · 友链：<a href="https://linux.do/" target="_blank" rel="noopener">LINUX DO</a>',
          copyright: 'Copyright © Handoff Browser Contributors',
        },
      },
    },

    en: {
      label: 'English',
      lang: 'en-US',
      link: '/en/',
      title: 'Handoff Docs',
      description: 'You log in. Your AI agent drives. Isolated, persistent local browser windows for every account.',
      themeConfig: {
        nav: [
          { text: 'Quickstart', link: '/en/guide/quickstart', activeMatch: '/en/guide/quickstart' },
          { text: 'Guides', link: '/en/guide/isolated-window', activeMatch: '/en/guide/' },
          { text: 'AI Agent / MCP', link: '/en/mcp/overview', activeMatch: '/en/mcp/' },
          { text: 'CLI Reference', link: '/en/reference/cli', activeMatch: '/en/reference/cli' },
          { text: 'Security & FAQ', link: '/en/reference/security-model', activeMatch: '/en/reference/' },
        ],
        sidebar: [
          {
            text: 'Getting Started',
            items: [
              { text: 'Quickstart', link: '/en/guide/quickstart' },
              { text: 'Isolated Windows', link: '/en/guide/isolated-window' },
            ],
          },
          {
            text: 'Core Guides',
            items: [
              { text: 'Sign-In & Local Cloning', link: '/en/guide/accounts-and-clone' },
              { text: 'Local Security & Sync', link: '/en/guide/security-and-sync' },
              { text: 'Proxy Setup (HTTP / SOCKS5)', link: '/en/guide/proxy' },
              { text: 'Advanced Preset: FlClash', link: '/en/guide/proxy-flclash' },
              { text: 'Windows OAuth Router', link: '/en/guide/oauth-router' },
            ],
          },
          {
            text: 'AI Agent & MCP',
            items: [
              { text: 'Unified MCP Server', link: '/en/mcp/overview' },
              { text: 'MCP Tools & Multi-Account Routing', link: '/en/mcp/tools' },
              { text: 'Web Playbooks', link: '/en/mcp/playbooks' },
              { text: 'Agent Skill & Per-Account CDP', link: '/en/mcp/skill-and-cdp' },
            ],
          },
          {
            text: 'Reference & Support',
            items: [
              { text: 'CLI Reference', link: '/en/reference/cli' },
              { text: 'Troubleshooting', link: '/en/reference/troubleshooting' },
              { text: 'Security Model', link: '/en/reference/security-model' },
              { text: 'Changelog', link: '/en/reference/changelog' },
            ],
          },
        ],
        outline: {
          label: 'On this page',
          level: [2, 3],
        },
        footer: {
          message: 'Released under the MIT License · 100% Local · Community: <a href="https://linux.do/" target="_blank" rel="noopener">LINUX DO</a>',
          copyright: 'Copyright © Handoff Browser Contributors',
        },
      },
    },
  },
})
