"""启动器会话与「点击 → 轮询等待」状态流。

这一层是**框架无关**的纯逻辑：所有耗时等待都拆成 `start` / `poll` 两步，
由上游的 Operation 节点用 `round_wait` 反复调 `poll`，因此天然支持
停止信号、节点超时与暂停。

移植自 March7thAssistant ``tasks/game/__init__.py`` 的
``_handle_launcher_self_update`` / ``_click_update_game_and_wait`` /
``_click_pre_download``。
"""

from __future__ import annotations

import time
from typing import Callable, Optional

from . import consts, win
from .automation import LauncherAutomation, OcrFunc
from .consts import LauncherUpdateOutcome, UpdateOutcome
from .launcher_ctrl import LauncherController


class LauncherSession:
    """一次米哈游启动器会话：启动（或复用）→ 等界面就绪 → 提供 OCR 自动化。

    结束后是否关闭启动器由调用方决定：预下载正在跑时必须保持开启，
    否则会中断下载。
    """

    def __init__(
        self,
        cfg,
        log: Callable[[str], None],
        ocr_func: OcrFunc,
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.cfg = cfg
        self.log = log
        self.ocr_func = ocr_func
        self.should_stop = should_stop or (lambda: False)

        self.launcher = LauncherController(
            path=cfg.launcher_path,
            process_name=cfg.launcher_process,
            window_name=cfg.launcher_title,
            logger=log,
        )
        self.auto: Optional[LauncherAutomation] = None
        self.hwnd: Optional[int] = None
        self.game: Optional[str] = None

    # ---------------------------------------------------------------- 打开
    def open(self, game: Optional[str] = None) -> bool:
        """启动/切换启动器并等界面就绪。

        Args:
            game: 游戏 ID；None 表示不带 ``--game=`` 参数（只更新启动器时）。
        """
        self.game = game

        if not self.launcher.exists:
            self.log(f'未找到米哈游启动器路径：{self.cfg.launcher_path or "(空)"}')
            return False

        game_name = consts.GAMES.get(game, {}).get('name', '') if game else ''
        self.log(f'启动米哈游启动器{("（" + game_name + "）") if game_name else ""}…')

        # 启动器是单实例程序：已在运行时带 --game= 再次调用会切到对应游戏页
        was_running = self.launcher.is_running()
        if not self.launcher.start(game):
            return False

        self.hwnd = self.launcher.wait_for_window(timeout=90)
        if not self.hwnd:
            self.log('等待启动器窗口出现超时（90 秒）')
            return False

        if not win.set_foreground_window(self.hwnd):
            self.log('启动器切到前台失败，OCR 可能受遮挡影响')

        # 缓冲时间：等界面完全加载后再做 OCR，避免识别到过渡态画面
        ready_delay = max(0.0, float(self.cfg.ready_delay))
        switch_delay = max(0.0, float(self.cfg.switch_delay)) if was_running else 0.0
        total_delay = ready_delay + switch_delay
        if total_delay > 0:
            self.log(f'等待界面加载 {total_delay:.1f} 秒…')
            if not sleep_with_stop(total_delay, self.should_stop):
                return False

        self.auto = LauncherAutomation(
            window_title=self.cfg.launcher_title,
            ocr_func=self.ocr_func,
            logger=self.log,
            background_screenshot=self.cfg.background_screenshot,
        )
        return self.auto.attach(self.hwnd)

    def wait_ui_ready(self, timeout: float = 90.0) -> dict:
        """轮询等待界面出现已知按钮，返回命中的 ``{文字: 坐标}``。"""
        if self.auto is None:
            return {}

        self.log('等待启动器界面就绪…')
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.should_stop():
                return {}
            hits = self.auto.poll_texts(consts.UI_READY_TEXTS)
            if hits:
                self.log(f'界面已就绪（识别到：{"、".join(hits)}）')
                return hits
            if not sleep_with_stop(2.0, self.should_stop):
                return {}

        self.log(f'等待界面就绪超时（{timeout:.0f} 秒），继续尝试后续步骤')
        return {}

    # ---------------------------------------------------------------- 收尾
    def close(self) -> None:
        self.launcher.stop()

    def capture_png(self) -> Optional[bytes]:
        return self.auto.capture_png() if self.auto else None

    @property
    def is_open(self) -> bool:
        return self.auto is not None and win.is_window_valid(self.hwnd)


class LauncherSelfUpdateFlow:
    """启动器自身更新提示的处理流。

    对应上游 ``_handle_launcher_self_update``。上游无条件优先点「稍后」（它的
    场景是启动游戏，更新启动器会阻塞流程）；本插件按场景区分：

    * ``prefer_update=False``（游戏流程中）—— 沿用上游，优先「稍后」
    * ``prefer_update=True``（只更新启动器 / 全部更新）—— 用户本就要求更新，
      优先「立即更新」
    """

    def __init__(
        self,
        cfg,
        auto: LauncherAutomation,
        log: Callable[[str], None],
        prefer_update: bool = False,
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.cfg = cfg
        self.auto = auto
        self.log = log
        self.prefer_update = prefer_update
        self.should_stop = should_stop or (lambda: False)

        self._waiting = False
        self._deadline = 0.0

    def start(self) -> Optional[LauncherUpdateOutcome]:
        """处理启动器更新提示。

        Returns:
            已确定结果时返回枚举；返回 ``None`` 表示已点「立即更新」，
            需要调用方反复调 :meth:`poll` 等待完成。
        """
        later = self.cfg.button('launcher_later')
        update_now = self.cfg.button('launcher_update_now')

        hits = self.auto.poll_texts((later, update_now))
        has_later = later in hits
        has_update_now = update_now in hits

        if not has_later and not has_update_now:
            self.log('未检测到启动器自身更新提示，启动器应为最新版本')
            return LauncherUpdateOutcome.ALREADY_LATEST

        if has_later and not (self.prefer_update and has_update_now):
            if self.auto.click_element_with_pos(hits[later]):
                self.log(f'已点击「{later}」，跳过启动器自身更新')
            else:
                self.log(f'点击「{later}」失败')
            return LauncherUpdateOutcome.POSTPONED

        if not has_update_now:
            self.log(f'只找到「{later}」且无法点击，启动器自身更新被跳过')
            return LauncherUpdateOutcome.POSTPONED

        self.auto.click_element_with_pos(hits[update_now])
        self.log(f'已点击「{update_now}」，等待启动器更新完成…')

        self._deadline = time.monotonic() + max(1.0, self.cfg.launcher_update_timeout_min) * 60
        self._waiting = True
        return None

    def poll(self) -> Optional[LauncherUpdateOutcome]:
        """等待启动器自身更新完成。

        Returns:
            完成返回 ``UPDATED``；超时/被停止返回 ``FAILED``；
            仍在进行返回 ``None``。
        """
        if not self._waiting:
            return LauncherUpdateOutcome.ALREADY_LATEST

        if self.should_stop():
            self.log('已停止等待启动器更新')
            return LauncherUpdateOutcome.FAILED

        # 启动器自我更新后会重启，窗口句柄会变；poll_texts 内部会自动重新查找
        done_texts = (self.cfg.button('update_game'), self.cfg.button('start_game'))
        if self.auto.poll_texts(done_texts):
            self.log('启动器自身更新完成')
            self._waiting = False
            return LauncherUpdateOutcome.UPDATED

        if time.monotonic() >= self._deadline:
            self.log(f'等待启动器自身更新超时（{self.cfg.launcher_update_timeout_min:.0f} 分钟）')
            return LauncherUpdateOutcome.FAILED

        return None


class GameUpdateFlow:
    """「更新游戏」的点击与等待完成流。

    完成判定沿用上游：**界面上出现「开始游戏」** 即视为下载完成；
    期间若出现「重试」则点掉它并继续等。
    """

    def __init__(
        self,
        cfg,
        auto: LauncherAutomation,
        log: Callable[[str], None],
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.cfg = cfg
        self.auto = auto
        self.log = log
        self.should_stop = should_stop or (lambda: False)

        self._waiting = False
        self._deadline = 0.0

    def start(self) -> Optional[UpdateOutcome]:
        """点「更新游戏」。

        Returns:
            没有该按钮时返回 ``NO_UPDATE``；点了按钮返回 ``None``，
            需要调用方反复调 :meth:`poll` 等待完成。
        """
        update_text = self.cfg.button('update_game')
        if not self.auto.click_element(update_text, 'text'):
            self.log(f'未找到「{update_text}」按钮，该游戏可能已是最新版本')
            return UpdateOutcome.NO_UPDATE

        self.log(f'已点击「{update_text}」，等待更新完成…')
        self._deadline = (
            time.monotonic()
            + max(0.1, self.cfg.update_game_timeout_h) * 3600
        )
        self._waiting = True
        return None

    def poll(self) -> Optional[UpdateOutcome]:
        """等待更新完成。

        Returns:
            完成返回 ``COMPLETED``；超时/被停止返回 ``TIMEOUT``/``CANCELLED``；
            仍在进行返回 ``None``。
        """
        if not self._waiting:
            return UpdateOutcome.COMPLETED

        if self.should_stop():
            self.log('已停止等待游戏更新')
            return UpdateOutcome.CANCELLED

        retry_text = self.cfg.button('retry')
        start_text = self.cfg.button('start_game')

        hits = self.auto.poll_texts((retry_text, start_text))
        if retry_text in hits:
            self.log(f'检测到「{retry_text}」按钮，尝试点击重试…')
            self.auto.click_element_with_pos(hits[retry_text])
            return None

        if start_text in hits:
            self.log('游戏更新完成')
            self._waiting = False
            return UpdateOutcome.COMPLETED

        if time.monotonic() >= self._deadline:
            self.log(
                f'等待游戏更新超时（{self.cfg.update_game_timeout_h:.1f} 小时）'
            )
            return UpdateOutcome.TIMEOUT

        return None


class PreDownloadFlow:
    """「预下载」的点击与确认。不需要等待下载完成。"""

    def __init__(
        self,
        cfg,
        auto: LauncherAutomation,
        log: Callable[[str], None],
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.cfg = cfg
        self.auto = auto
        self.log = log
        self.should_stop = should_stop or (lambda: False)

    def run(self) -> UpdateOutcome:
        """点「预下载」→「确认下载」。"""
        pre_text = self.cfg.button('pre_download')
        confirm_text = self.cfg.button('confirm_download')

        if not self.auto.click_element(pre_text, 'text'):
            self.log(f'未找到「{pre_text}」按钮，当前没有可预下载的版本')
            return UpdateOutcome.NO_UPDATE

        if not sleep_with_stop(5.0, self.should_stop):
            return UpdateOutcome.CANCELLED

        if not self.auto.click_element(confirm_text, 'text'):
            self.log(f'未找到「{confirm_text}」按钮，预下载可能未真正开始')
            return UpdateOutcome.FAILED

        self.log('预下载已开始（不等待下载完成，启动器保持运行）')
        return UpdateOutcome.COMPLETED


def sleep_with_stop(seconds: float, should_stop: Callable[[], bool]) -> bool:
    """可被停止信号打断的等待；返回 False 表示被停止。"""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if should_stop():
            return False
        time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
    return not should_stop()
