"""启动器窗口的 OCR 文字查找与点击。

移植自 March7thAssistant ``module/automation/launcher_automation.py``，
只保留启动器更新流程真正用到的部分。

**匹配语义与三月七助手一致**：``include=False`` 时，OCR 出来的整行文字
必须与目标**完全相等**，不是子串包含；只有显式传 ``include=True`` 才做包含匹配。

OCR 引擎通过 ``ocr_func`` 注入（``callable(image) -> list[OcrLine]``），
这样本模块不依赖一条龙的具体 OCR 实现，便于单测和替换。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, Optional, Sequence, Union

from . import win
from .capture import Shot, take_screenshot

Target = Union[str, Sequence[str]]


@dataclass
class OcrLine:
    """OCR 识别出的一行文字。"""

    text: str
    score: float
    box: tuple[tuple[int, int], ...]
    """四个角点，``box[0]`` 是左上、``box[2]`` 是右下。"""


OcrFunc = Callable[[object], list[OcrLine]]


class LauncherAutomation:
    """针对米哈游启动器窗口的 OCR 操作封装。

    Args:
        window_title: 启动器窗口标题（须完全匹配）。
        ocr_func: OCR 函数，输入 PIL 图片，返回 :class:`OcrLine` 列表。
        logger: 日志回调 ``callable(str)``；接受 ``(level, msg)`` 的地方另行说明。
        background_screenshot: 是否优先用 PrintWindow 截取被遮挡的窗口。
    """

    def __init__(
        self,
        window_title: str,
        ocr_func: OcrFunc,
        logger=None,
        background_screenshot: bool = True,
    ) -> None:
        self.window_title = window_title
        self.ocr_func = ocr_func
        self.logger = logger
        self.background_screenshot = background_screenshot

        self.hwnd: Optional[int] = None
        self.screenshot: Optional[Shot] = None
        self.ocr_result: list[OcrLine] = []
        self.matched_text: Optional[str] = None

    # ---------------------------------------------------------------- 日志
    def _log(self, message: str) -> None:
        if self.logger:
            self.logger(message)

    # ------------------------------------------------------------ 窗口管理
    def attach(self, hwnd: Optional[int] = None, activate: bool = True) -> bool:
        """绑定启动器窗口，并（可选）切到前台。"""
        if hwnd is None:
            hwnd = win.find_window_by_title(self.window_title)
        if not win.is_window_valid(hwnd):
            self._log(f'未找到启动器窗口：{self.window_title}')
            return False

        self.hwnd = hwnd
        if activate and not win.set_foreground_window(hwnd):
            self._log('启动器窗口切到前台失败，OCR 截图可能受影响')
        return True

    def wait_window(self, timeout: float = 90.0, activate: bool = True) -> bool:
        """等待启动器窗口出现。"""
        hwnd = win.wait_for_window(self.window_title, timeout=timeout)
        if not hwnd:
            self._log(f'等待启动器窗口超时（{timeout:.0f} 秒）')
            return False
        return self.attach(hwnd, activate=activate)

    # ---------------------------------------------------------------- 截图
    def take_screenshot(
        self,
        crop: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
        max_wait: float = 60.0,
    ) -> bool:
        """截取启动器窗口，失败时在 ``max_wait`` 秒内重试。"""
        deadline = time.monotonic() + max_wait
        while True:
            if not win.is_window_valid(self.hwnd):
                self.hwnd = win.find_window_by_title(self.window_title)

            shot = take_screenshot(
                self.hwnd, crop=crop, background=self.background_screenshot
            )
            if shot is not None:
                self.screenshot = shot
                return True

            if time.monotonic() >= deadline:
                self._log('截图超时：未找到启动器窗口或窗口无法捕获')
                return False
            time.sleep(1)

    def capture_png(self) -> Optional[bytes]:
        """返回最近一次截图的 PNG 字节流（用于推送通知）。"""
        if self.screenshot is None and not self.take_screenshot():
            return None
        return self.screenshot.to_png_bytes() if self.screenshot else None

    # ---------------------------------------------------------------- OCR
    def perform_ocr(self) -> None:
        """对当前截图做 OCR，结果存入 ``self.ocr_result``。"""
        if self.screenshot is None:
            self.ocr_result = []
            return
        try:
            self.ocr_result = self.ocr_func(self.screenshot.image) or []
        except Exception as exc:
            self._log(f'OCR 识别失败：{exc}')
            self.ocr_result = []

    # ------------------------------------------------------------ 文本匹配
    @staticmethod
    def is_text_match(
        text: str, targets: Sequence[str], include: bool
    ) -> tuple[bool, Optional[str]]:
        """判断 OCR 文本是否命中目标（``include=True`` 为子串匹配）。"""
        if include:
            for target in targets:
                if target in text:
                    return True, target
            return False, None
        return (text in targets, text if text in targets else None)

    def calculate_text_position(
        self, box, relative: bool = False
    ) -> tuple[tuple[int, int], tuple[int, int]]:
        """把 OCR 的四个角点换算成 (左上, 右下) 屏幕坐标。"""
        shot = self.screenshot
        assert shot is not None

        top_left_relative = (int(box[0][0] / shot.scale), int(box[0][1] / shot.scale))
        bottom_right_relative = (
            int(box[2][0] / shot.scale),
            int(box[2][1] / shot.scale),
        )
        if relative:
            return top_left_relative, bottom_right_relative
        return (
            (
                top_left_relative[0] + shot.pos[0],
                top_left_relative[1] + shot.pos[1],
            ),
            (
                bottom_right_relative[0] + shot.pos[0],
                bottom_right_relative[1] + shot.pos[1],
            ),
        )

    def search_text_in_ocr_results(
        self,
        targets: Sequence[str],
        include: bool = False,
        relative: bool = False,
    ):
        """在 OCR 结果里查找目标文字，返回位置坐标或 ``(None, None)``。"""
        for line in self.ocr_result:
            match, matched_text = self.is_text_match(line.text, targets, include)
            if match:
                self.matched_text = matched_text
                return self.calculate_text_position(line.box, relative)
        return None, None

    def find_text_element(
        self,
        target: Target,
        include: bool = False,
        need_ocr: bool = True,
        relative: bool = False,
    ):
        """查找文字元素，返回 ``((left, top), (right, bottom))`` 或 ``(None, None)``。"""
        targets = [target] if isinstance(target, str) else list(target)
        if need_ocr:
            self.perform_ocr()
        return self.search_text_in_ocr_results(targets, include, relative)

    # ------------------------------------------------------------ 查找/点击
    def find_element(
        self,
        target: Target,
        find_type: str = 'text',
        max_retries: int = 1,
        crop: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
        take_screenshot: bool = True,
        relative: bool = False,
        include: bool = False,
        need_ocr: bool = True,
    ):
        """查找元素（当前仅支持 ``find_type='text'``）。"""
        if find_type != 'text':
            raise ValueError(f'暂不支持的查找类型：{find_type}')

        take_screenshot = take_screenshot and need_ocr
        retries = 1 if not take_screenshot else max(1, max_retries)

        for attempt in range(retries):
            if take_screenshot and not self.take_screenshot(crop):
                continue
            top_left, bottom_right = self.find_text_element(
                target, include=include, need_ocr=need_ocr, relative=relative
            )
            if top_left and bottom_right:
                return top_left, bottom_right
            if attempt < retries - 1:
                time.sleep(1.0)

        return None

    @staticmethod
    def calculate_click_position(
        coordinates, offset: tuple[int, int] = (0, 0)
    ) -> tuple[int, int]:
        """取元素中心点作为点击位置。"""
        (left, top), (right, bottom) = coordinates
        return (left + right) // 2 + offset[0], (top + bottom) // 2 + offset[1]

    def click_element_with_pos(
        self, coordinates, offset: tuple[int, int] = (0, 0)
    ) -> bool:
        """点击给定坐标（先确保窗口在前台）。"""
        x, y = self.calculate_click_position(coordinates, offset)
        if not win.is_window_valid(self.hwnd):
            self.hwnd = win.find_window_by_title(self.window_title)
        win.set_foreground_window(self.hwnd)
        time.sleep(0.2)
        return win.click(x, y)

    def click_element(
        self,
        target: Target,
        find_type: str = 'text',
        max_retries: int = 1,
        crop: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
        take_screenshot: bool = True,
        relative: bool = False,
        include: bool = False,
        need_ocr: bool = True,
        offset: tuple[int, int] = (0, 0),
    ) -> bool:
        """查找并点击文字元素，找不到返回 False。"""
        coordinates = self.find_element(
            target,
            find_type=find_type,
            max_retries=max_retries,
            crop=crop,
            take_screenshot=take_screenshot,
            relative=relative,
            include=include,
            need_ocr=need_ocr,
        )
        if not coordinates:
            return False
        return self.click_element_with_pos(coordinates, offset)

    # -------------------------------------------------- 单次截图多目标轮询
    def find_text_in_last_result(self, target: Target, include: bool = False):
        """在**已有**的 OCR 结果中查找文字位置，不重新截图。"""
        targets = [target] if isinstance(target, str) else list(target)
        return self.search_text_in_ocr_results(targets, include, False)

    def poll_texts(
        self,
        targets: Target,
        include: bool = False,
        crop: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
    ) -> dict[str, tuple]:
        """截一次图、跑一次 OCR，返回命中的 ``{目标文字: 坐标}``。

        未命中任何目标时返回空字典（截图失败亦返回空字典）。
        """
        target_list = [targets] if isinstance(targets, str) else list(targets)
        if not self.take_screenshot(crop):
            return {}

        self.perform_ocr()
        hits: dict[str, tuple] = {}
        for target in target_list:
            top_left, bottom_right = self.find_text_in_last_result(target, include)
            if top_left and bottom_right:
                hits[target] = (top_left, bottom_right)
        return hits

    # -------------------------------------------------------------- 便捷读取
    def get_all_texts(self) -> list[str]:
        """返回当前截图里识别到的所有文字，便于排查匹配失败原因。"""
        if not self.take_screenshot():
            return []
        self.perform_ocr()
        return [line.text for line in self.ocr_result]
