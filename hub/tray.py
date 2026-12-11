"""Windows System Tray icon with dynamic quick-launch menu for each Google account."""

from __future__ import annotations

import webbrowser
from typing import Callable

import pystray
from PIL import Image, ImageDraw

from hub.launcher import BrowserLauncher
from hub.store import VaultStore


def _create_tray_image(size: int = 64) -> Image.Image:
    # Draw at 4x resolution and downsample with LANCZOS for crisp antialiased edges (modern "H" mark)
    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    pad = int(s * 0.06)
    radius = int(s * 0.24)
    # Blue-indigo gradient background rounded square
    for y in range(pad, s - pad):
        t = (y - pad) / max(1, (s - 2 * pad))
        r = int(59 + (99 - 59) * t)
        g = int(130 + (102 - 130) * t)
        b = int(246 + (241 - 246) * t)
        draw.line([(pad, y), (s - pad, y)], fill=(r, g, b, 255))
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([pad, pad, s - pad, s - pad], radius=radius, fill=255)
    rounded = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    rounded.paste(img, (0, 0), mask)
    draw = ImageDraw.Draw(rounded)
    # Crisp geometric "H" mark
    bar_w = max(4, int(s * 0.12))
    left_x = int(s * 0.27)
    right_x = s - left_x - bar_w
    top_y = int(s * 0.24)
    bot_y = s - top_y
    mid_y = s // 2
    bar_r = max(2, bar_w // 3)
    draw.rounded_rectangle([left_x, top_y, left_x + bar_w, bot_y], radius=bar_r, fill=(255, 255, 255, 255))
    draw.rounded_rectangle([right_x, top_y, right_x + bar_w, bot_y], radius=bar_r, fill=(255, 255, 255, 255))
    draw.rounded_rectangle(
        [left_x, mid_y - bar_w // 2, right_x + bar_w, mid_y + bar_w // 2],
        radius=bar_r,
        fill=(255, 255, 255, 255),
    )
    return rounded.resize((size, size), Image.Resampling.LANCZOS)


class TrayController:
    def __init__(
        self,
        store: VaultStore,
        launcher: BrowserLauncher,
        dashboard_url: str,
        on_quit: Callable[[], None],
        on_open_window: Callable[[], None] | None = None,
    ) -> None:
        self.store = store
        self.launcher = launcher
        self.dashboard_url = dashboard_url
        self.on_quit = on_quit
        self.on_open_window = on_open_window
        self.icon = pystray.Icon(
            "Handoff",
            _create_tray_image(64),
            "Handoff — Isolated Browser & Agent Bridge",
            menu=self._build_menu(),
        )

    def _open_primary(self, _icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        if self.on_open_window is not None:
            self.on_open_window()
        else:
            webbrowser.open(self.dashboard_url)

    def _build_menu(self) -> pystray.Menu:
        items: list[pystray.MenuItem] = [
            pystray.MenuItem("打开主窗口", self._open_primary, default=True),
            pystray.Menu.SEPARATOR,
        ]

        accounts = self.store.list_accounts()
        if accounts:
            for acc in accounts:
                acc_id = acc["id"]
                prefix = "🔥 " if acc["tier"] == "hot" else "❄️ "
                title = f"{prefix}{acc['label']} ({acc['email']})"

                def _make_launch(aid: str):
                    return lambda _i, _m: self.launcher.launch(aid, mode="normal")

                items.append(pystray.MenuItem(title, _make_launch(acc_id)))
            items.append(pystray.Menu.SEPARATOR)

        items.append(pystray.MenuItem("退出", self._handle_quit))
        return pystray.Menu(*items)

    def refresh_menu(self) -> None:
        try:
            self.icon.menu = self._build_menu()
            self.icon.update_menu()
        except Exception:
            pass

    def _handle_quit(self, _icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        try:
            self.icon.stop()
        except Exception:
            pass
        self.on_quit()

    def stop(self) -> None:
        try:
            self.icon.stop()
        except Exception:
            pass

    def run(self) -> None:
        self.icon.run()

    def run_detached(self) -> None:
        self.icon.run_detached()
