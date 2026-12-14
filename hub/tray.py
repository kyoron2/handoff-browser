"""Windows System Tray icon with dynamic quick-launch menu for each Google account."""

from __future__ import annotations

import webbrowser
from typing import Callable

import pystray
from PIL import Image, ImageChops, ImageDraw

from hub.launcher import BrowserLauncher
from hub.store import VaultStore


def _create_tray_image(size: int = 64) -> Image.Image:
    # Draw at 4x resolution and downsample with LANCZOS for crisp antialiased edges
    # ("Two Overlapping Windows" Handoff mark in blue palette, legible on light & dark taskbars)
    scale = 4
    s = size * scale
    u = s / 64.0
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))

    # 1. Deep navy-blue squircle baseplate with subtle vertical gradient
    pad = int(round(3 * u))
    rx = int(round(14 * u))
    grad = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grad)
    top_col = (30, 58, 95)   # #1E3A5F
    bot_col = (15, 29, 54)   # #0F1D36
    h = max(1, s - 2 * pad)
    for y in range(pad, s - pad):
        t = (y - pad) / h
        r = int(top_col[0] + (bot_col[0] - top_col[0]) * t)
        g = int(top_col[1] + (bot_col[1] - top_col[1]) * t)
        b = int(top_col[2] + (bot_col[2] - top_col[2]) * t)
        gdraw.line([(pad, y), (s - pad, y)], fill=(r, g, b, 255))

    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([pad, pad, s - pad, s - pad], radius=rx, fill=255)
    img.paste(grad, (0, 0), mask)

    # Subtle blue-300 rim so the dark squircle remains crisp on dark Windows taskbars
    rim_layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(rim_layer).rounded_rectangle(
        [pad, pad, s - pad, s - pad],
        radius=rx,
        outline=(147, 197, 253, 72),
        width=max(1, int(round(1.3 * u))),
    )
    img = Image.alpha_composite(img, rim_layer)

    # Symmetric two overlapping rounded windows
    small = size <= 24
    w1 = [int(round(12 * u)), int(round(13 * u)), int(round(40 * u)), int(round(37 * u))]
    w2 = [int(round(24 * u)), int(round(27 * u)), int(round(52 * u)), int(round(51 * u))]
    wr = int(round(4.5 * u))
    stroke_w = max(2, int(round(4.6 * u))) if small else max(2, int(round(3.6 * u)))

    m1 = Image.new("L", (s, s), 0)
    ImageDraw.Draw(m1).rounded_rectangle(w1, radius=wr, fill=255)
    m2 = Image.new("L", (s, s), 0)
    ImageDraw.Draw(m2).rounded_rectangle(w2, radius=wr, fill=255)

    # 2. Back window (crisp off-white + subtle blue titlebar >= 32px)
    win1_layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    win1_layer.paste(Image.new("RGBA", (s, s), (248, 250, 252, 255)), (0, 0), m1)
    if not small:
        tb_h = int(round(5.5 * u))
        tb_layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        ImageDraw.Draw(tb_layer).rectangle([w1[0], w1[1], w1[2], w1[1] + tb_h], fill=(219, 234, 254, 255))
        tb_clipped = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        tb_clipped.paste(tb_layer, (0, 0), m1)
        win1_layer = Image.alpha_composite(win1_layer, tb_clipped)
    img = Image.alpha_composite(img, win1_layer)

    # 3. Front window translucent cobalt glass fill
    win2_layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    win2_layer.paste(Image.new("RGBA", (s, s), (37, 99, 235, 64)), (0, 0), m2)
    img = Image.alpha_composite(img, win2_layer)

    # 4. Overlap ("Handoff") zone: sky-to-royal blue highlight
    overlap_mask = ImageChops.darker(m1, m2)
    ov_grad = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ov_draw = ImageDraw.Draw(ov_grad)
    ov_top = (56, 189, 248)  # #38BDF8
    ov_bot = (37, 99, 235)   # #2563EB
    y0, y1 = w2[1], w1[3]
    oh = max(1, y1 - y0)
    for y in range(y0, y1 + 1):
        t = (y - y0) / oh
        r = int(ov_top[0] + (ov_bot[0] - ov_top[0]) * t)
        g = int(ov_top[1] + (ov_bot[1] - ov_top[1]) * t)
        b = int(ov_top[2] + (ov_bot[2] - ov_top[2]) * t)
        ov_draw.line([(w2[0], y), (w1[2], y)], fill=(r, g, b, 255))
    ov_layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ov_layer.paste(ov_grad, (0, 0), overlap_mask)
    img = Image.alpha_composite(img, ov_layer)

    # 5. Front window crisp white outline
    stroke_layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(stroke_layer).rounded_rectangle(w2, radius=wr, outline=(255, 255, 255, 255), width=stroke_w)
    img = Image.alpha_composite(img, stroke_layer)

    return img.resize((size, size), Image.Resampling.LANCZOS)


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
