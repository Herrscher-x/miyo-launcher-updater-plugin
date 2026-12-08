"""截取米哈游启动器窗口。

移植自 March7thAssistant ``module/automation/screenshot.py``：

* ``capture_window_background``  —— PrintWindow，窗口被遮挡也能截
* ``capture_screen_with_mss``    —— 此处改用 pyautogui 抓屏（主程序已带该依赖）
* ``take_screenshot``            —— 裁剪 / 缩放 / 坐标换算

坐标换算约定（与三月七助手一致）::

    屏幕坐标 = 截图内坐标 / scale + pos
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Optional

from PIL import Image

from . import win

MAX_OCR_WIDTH = 1920
MAX_OCR_HEIGHT = 1080


@dataclass
class Shot:
    """一次截图的结果及坐标换算信息。"""

    image: Image.Image
    pos: tuple[int, int, int, int]
    """截图区域在屏幕上的 (left, top, width, height)。"""

    scale: float
    """截图内坐标乘以 scale 得到物理像素。"""

    background: bool = False
    """是否用的是 PrintWindow 后台截图。"""

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        """把截图内坐标换算成屏幕绝对坐标。"""
        return int(x / self.scale + self.pos[0]), int(y / self.scale + self.pos[1])

    def to_png_bytes(self) -> Optional[bytes]:
        try:
            buffer = io.BytesIO()
            self.image.save(buffer, format='PNG')
            return buffer.getvalue()
        except Exception:
            return None


def _capture_background(hwnd: int, width: int, height: int) -> Optional[Image.Image]:
    """用 PrintWindow 抓窗口客户区，即使被其它窗口遮挡也能截到。

    标志位 3 = ``PW_CLIENTONLY(1) | PW_RENDERFULLCONTENT(2)``：
    只取客户区并强制完整渲染。
    """
    import ctypes

    import win32gui
    import win32ui

    if width <= 0 or height <= 0:
        return None

    hwnd_dc = None
    mfc_dc = None
    save_dc = None
    bitmap = None
    try:
        hwnd_dc = win32gui.GetWindowDC(hwnd)
        mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
        save_dc = mfc_dc.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(mfc_dc, width, height)
        save_dc.SelectObject(bitmap)

        if not ctypes.windll.user32.PrintWindow(hwnd, save_dc.GetSafeHdc(), 3):
            return None

        info = bitmap.GetInfo()
        bits = bitmap.GetBitmapBits(True)
        return Image.frombuffer(
            'RGB', (info['bmWidth'], info['bmHeight']), bits, 'raw', 'BGRX', 0, 1
        ).copy()
    except Exception:
        return None
    finally:
        try:
            if bitmap is not None:
                win32gui.DeleteObject(bitmap.GetHandle())
        except Exception:
            pass
        for dc in (save_dc, mfc_dc):
            try:
                if dc is not None:
                    dc.DeleteDC()
            except Exception:
                pass
        try:
            if hwnd_dc is not None:
                win32gui.ReleaseDC(hwnd, hwnd_dc)
        except Exception:
            pass


def _capture_foreground(region: tuple[int, int, int, int]) -> Optional[Image.Image]:
    """抓取屏幕上的矩形区域（要求窗口可见且未被遮挡）。"""
    left, top, width, height = region
    if width <= 0 or height <= 0:
        return None
    try:
        import pyautogui

        return pyautogui.screenshot(region=(left, top, width, height))
    except Exception:
        return None


def take_screenshot(
    hwnd: int,
    crop: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
    background: bool = True,
) -> Optional[Shot]:
    """截取窗口客户区。

    Args:
        hwnd: 目标窗口句柄。
        crop: 相对裁剪区域 (left, top, width, height)，取值 0~1。
        background: 是否优先用 PrintWindow（窗口被遮挡时仍可用）。
    """
    if not win.is_window_valid(hwnd):
        return None

    try:
        left, top, width, height = win.get_client_region(hwnd)
    except Exception:
        return None

    if width <= 0 or height <= 0:
        return None

    image: Optional[Image.Image] = None
    used_background = False

    if background:
        image = _capture_background(hwnd, width, height)
        used_background = image is not None

    if image is None:
        image = _capture_foreground((left, top, width, height))
        used_background = False

    if image is None:
        return None

    # ---- 裁剪 ----
    crop_left = int(width * crop[0])
    crop_top = int(height * crop[1])
    crop_width = max(1, int(width * crop[2]))
    crop_height = max(1, int(height * crop[3]))

    try:
        box = (
            crop_left,
            crop_top,
            min(crop_left + crop_width, image.width),
            min(crop_top + crop_height, image.height),
        )
        image = image.crop(box)
    except Exception:
        return None

    # ---- 缩放（与三月七助手一致：客户区宽度 > 1920 时缩到 1920） ----
    if width > MAX_OCR_WIDTH:
        scale = MAX_OCR_WIDTH / width
        try:
            image = image.resize(
                (int(MAX_OCR_WIDTH * crop[2]), int(MAX_OCR_HEIGHT * crop[3]))
            )
        except Exception:
            scale = 1.0
    else:
        scale = 1.0

    pos = (
        int(left + width * crop[0]),
        int(top + height * crop[1]),
        int(width * crop[2] * scale),
        int(height * crop[3] * scale),
    )

    return Shot(image=image, pos=pos, scale=scale, background=used_background)
