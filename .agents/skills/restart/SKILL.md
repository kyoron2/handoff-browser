---
name: restart
description: 当用户敲 /restart 或要求重启/查看 Handoff（google_account_hub）桌面版时立即激活。仅精准启停运行本仓 app.py 的 Python 进程，绝不碰用户 Chrome 或其他 Python 进程。
---

# Handoff 桌面版一键重启与状态检查（/restart）

## 常用用法
- **`/restart`**（默认）：精准停止旧的 `google_account_hub/app.py` 进程并用 `.venv\Scripts\pythonw.exe` 重新拉起桌面版。
- **`/restart status`**：仅检查桌面版是否在运行及 PID，不启停。

## 执行命令（在 `E:\Projects-new\google_account_hub` 下）

### 重启桌面版
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\restart.ps1
```

### 仅查状态（`/restart status`）
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\restart.ps1 -StatusOnly
```

## 安全边界
- 严禁按进程名泛杀 `python.exe` / `pythonw.exe` 或 `chrome.exe`，必须通过 `.\scripts\restart.ps1` 精准匹配本仓命令行。
- 完成后只回报新 PID 与运行状态。
