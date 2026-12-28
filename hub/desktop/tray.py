"""Windows 系统托盘图标与动态独立窗口快捷启动菜单。"""

from __future__ import annotations

import webbrowser
from typing import Callable

import pystray
from PIL import Image, ImageChops, ImageDraw

from hub.accounts.service import AccountService
from hub.browser.service import BrowserService


def _create_tray_image(size: int = 64) -> Image.Image:
    scale = 4
    s = size * scale
    u = s / 64.0
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    pad = int(round(3 * u))
    rx = int(round(14 * u))
    grad = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grad)
    top_col, bot_col = (30, 58, 95), (15, 29, 54)
    h = max(1, s - 2 * pad)
    for y in range(pad, s - pad):
        t = (y - pad) / h
        gdraw.line(
            [(pad, y), (s - pad, y)],
            fill=(
                int(top_col[0] + (bot_col[0] - top_col[0]) * t),
                int(top_col[1] + (bot_col[1] - top_col[1]) * t),
                int(top_col[2] + (bot_col[2] - top_col[2]) * t),
                255,
            ),
        )
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([pad, pad, s - pad, s - pad], radius=rx, fill=255)
    img.paste(grad, (0, 0), mask)

    w1 = [int(round(12 * u)), int(round(13 * u)), int(round(40 * u)), int(round(37 * u))]
    w2 = [int(round(24 * u)), int(round(27 * u)), int(round(52 * u)), int(round(51 * u))]
    wr = int(round(4.5 * u))
    m1 = Image.new("L", (s, s), 0)
    ImageDraw.Draw(m1).rounded_rectangle(w1, radius=wr, fill=255)
    m2 = Image.new("L", (s, s), 0)
    ImageDraw.Draw(m2).rounded_rectangle(w2, radius=wr, fill=255)

    back = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    back.paste(Image.new("RGBA", (s, s), (248, 250, 252, 255)), (0, 0), m1)
    img = Image.alpha_composite(img, back)

    front = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    front.paste(Image.new("RGBA", (s, s), (37, 99, 235, 72)), (0, 0), m2)
    img = Image.alpha_composite(img, front)

    ov_mask = ImageChops.darker(m1, m2)
    ov = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ov.paste(Image.new("RGBA", (s, s), (56, 189, 248, 255)), (0, 0), ov_mask)
    img = Image.alpha_composite(img, ov)

    stroke = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(stroke).rounded_rectangle(w2, radius=wr, outline=(255, 255, 255, 255), width=max(2, int(round(3.6 * u))))
    img = Image.alpha_composite(img, stroke)
    return img.resize((size, size), Image.Resampling.LANCZOS)


class TrayController:
    """管理系统托盘生命周期与动态账号菜单。"""

    def __init__(
        self,
        accounts: AccountService,
        browser: BrowserService,
        dashboard_url: str,
        on_quit: Callable[[], None],
        on_open_window: Callable[[], None] | None = None,
    ) -> None:
        self.accounts = accounts
        self.browser = browser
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

    def _make_launch_action(self, account_id: str) -> Callable[[pystray.Icon, pystray.MenuItem], None]:
        def _action(_icon: pystray.Icon, _item: pystray.MenuItem) -> None:
            self.browser.launch(account_id, mode="normal", allow_delegate=False)

        return _action

    def _build_menu(self) -> pystray.Menu:
        items: list[pystray.MenuItem] = [
            pystray.MenuItem("打开主窗口", self._open_primary, default=True),
            pystray.Menu.SEPARATOR,
        ]
        for acc in self.accounts.list_accounts():
            acc_id = acc["id"]
            title = f"{acc['label']} ({acc['email']})" if acc["email"] else acc["label"]
            items.append(pystray.MenuItem(title, self._make_launch_action(acc_id)))
        items.extend([pystray.Menu.SEPARATOR, pystray.MenuItem("退出", self._handle_quit)])
        return pystray.Menu(*items)

    def refresh_menu(self) -> None:
        try:
            self.icon.menu = self._build_menu()
            self.icon.update_menu()
        except Exception:
            return

    def _handle_quit(self, _icon: pystray.Icon, _item: pystray.MenuItem) -> None:
        self.stop()
        self.on_quit()

    def stop(self) -> None:
        try:
            self.icon.stop()
        except Exception:
            return

    def run(self) -> None:
        self.icon.run()

    def run_detached(self) -> None:
        self.icon.run_detached()
