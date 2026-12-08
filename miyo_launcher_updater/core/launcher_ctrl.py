"""米哈游启动器进程控制与路径探测。

* 启动：``launcher.exe --game=<game_id>``（启动器是单实例程序，已在运行时
  再次带参数调用会切到对应游戏页）
* 关闭：按进程名结束当前用户的全部相关进程
* 探测：注册表 → 运行中的进程反查

移植自 March7thAssistant ``module/game/launcher.py`` 与
``utils/registry/star_rail_setting.py``。
"""

from __future__ import annotations

import os
import shlex
import subprocess
from typing import Optional

from . import win

#: 注册表中记录米哈游启动器安装位置的键（国服 / 国际服）
REGISTRY_CANDIDATES: tuple[tuple[str, str], ...] = (
    (r'Software\miHoYo\HYP\1_1', 'HKCU'),
    (r'Software\Cognosphere\HYP\1_0', 'HKCU'),
    (r'SOFTWARE\miHoYo\HYP\1_1', 'HKLM'),
    (r'SOFTWARE\Cognosphere\HYP\1_0', 'HKLM'),
)
REGISTRY_VALUE_NAME = 'InstallPath'


def detect_launcher_path_from_registry() -> Optional[str]:
    """从注册表读取米哈游启动器路径，并校验 launcher.exe 存在。"""
    try:
        import winreg
    except ImportError:
        return None

    hives = {'HKCU': winreg.HKEY_CURRENT_USER, 'HKLM': winreg.HKEY_LOCAL_MACHINE}
    views = [0, winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY]

    for sub_key, hive_name in REGISTRY_CANDIDATES:
        hive = hives.get(hive_name)
        if hive is None:
            continue
        for view in views:
            try:
                with winreg.OpenKey(hive, sub_key, 0, winreg.KEY_READ | view) as handle:
                    install_path, _ = winreg.QueryValueEx(handle, REGISTRY_VALUE_NAME)
            except OSError:
                continue
            except Exception:
                continue

            if not install_path or not isinstance(install_path, str):
                continue
            candidate = os.path.join(install_path, 'launcher.exe')
            if os.path.exists(candidate):
                return os.path.normpath(candidate)

    return None


def detect_launcher_path(process_name: str = 'HYP') -> Optional[str]:
    """综合探测启动器路径：注册表 → 运行中的进程。"""
    return detect_launcher_path_from_registry() or win.find_process_exe(process_name)


class LauncherController:
    """控制米哈游启动器进程。"""

    def __init__(
        self,
        path: str,
        process_name: str = 'HYP',
        window_name: str = '米哈游启动器',
        logger=None,
    ) -> None:
        self.path = os.path.normpath(path) if path else ''
        self.process_name = process_name
        self.window_name = window_name
        self.logger = logger

    # ---------------------------------------------------------------- 工具
    def _log(self, message: str) -> None:
        if self.logger:
            self.logger(message)

    @property
    def exists(self) -> bool:
        return bool(self.path) and os.path.exists(self.path)

    # ---------------------------------------------------------------- 启动
    def start(self, game: Optional[str] = None) -> bool:
        """启动启动器；``game`` 非空时附加 ``--game=<game>``。"""
        if not self.exists:
            self._log(f'启动器路径不存在：{self.path}')
            return False

        folder = os.path.dirname(self.path) or '.'
        args = shlex.split(f'--game={game}') if game else []
        suffix = f' --game={game}' if game else ''

        flags = 0
        flags |= getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        flags |= getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)

        try:
            subprocess.Popen(
                [self.path, *args],
                cwd=folder,
                close_fds=True,
                creationflags=flags,
            )
            self._log(f'启动器已启动{suffix}')
            return True
        except Exception as exc:
            self._log(f'启动启动器失败：{exc}')

        # 兜底：交给系统 shell 打开
        try:
            os.startfile(self.path)  # type: ignore[attr-defined]
            self._log('启动器已启动（shell 回退）')
            return True
        except Exception as exc:
            self._log(f'启动启动器失败：{exc}')
            return False

    # ---------------------------------------------------------------- 关闭
    def stop(self) -> bool:
        """结束启动器进程（主进程与 HYPHelper 等辅助进程一并结束）。"""
        try:
            win.terminate_process_by_name(self.process_name, termination_timeout=10)
            self._log(f'启动器已终止：{self.process_name}')
            return True
        except Exception as exc:
            self._log(f'终止启动器时发生错误：{exc}')
            return False

    def is_running(self) -> bool:
        return win.is_process_running(self.process_name)

    # ---------------------------------------------------------------- 窗口
    def wait_for_window(self, timeout: float = 90.0) -> Optional[int]:
        return win.wait_for_window(self.window_name, timeout=timeout)

    def activate(self) -> bool:
        """把启动器窗口切到前台。"""
        hwnd = win.find_window_by_title(self.window_name)
        if not hwnd:
            return False
        return win.set_foreground_window(hwnd)
