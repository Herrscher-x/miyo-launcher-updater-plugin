"""插件内共用的常量：游戏、按钮文字、推送目标、操作结果。

按钮文字采用**全等匹配**（沿用 March7thAssistant 的语义）：OCR 出来的
一整行必须与目标完全相同才算命中，不做子串匹配。启动器改版换了文案时，
在应用设置里覆盖即可，不用改代码。
"""

from __future__ import annotations

from enum import Enum

#: 支持的游戏（对应 `launcher.exe --game=xxx`）。字典顺序 = 全部更新的执行顺序。
GAMES: dict[str, dict[str, str]] = {
    'nap_cn': {
        'name': '绝区零',
        'full_name': '绝区零（国服）',
        'process_name': 'ZenlessZoneZero',
    },
    'hk4e_cn': {
        'name': '原神',
        'full_name': '原神（国服）',
        'process_name': 'YuanShen',
    },
    'hkrpg_cn': {
        'name': '星穹铁道',
        'full_name': '崩坏：星穹铁道（国服）',
        'process_name': 'StarRail',
    },
}

#: 推送目标标识：启动器自身 + 三个游戏
TARGET_LAUNCHER = 'launcher'
ALL_TARGETS: tuple[str, ...] = (TARGET_LAUNCHER, *GAMES)

#: 推送目标的中文名
TARGET_LABELS: dict[str, str] = {
    TARGET_LAUNCHER: '米哈游启动器',
    **{key: meta['name'] for key, meta in GAMES.items()},
}

#: 默认按钮文字。键名固定，值可被用户设置覆盖。
DEFAULT_BUTTONS: dict[str, str] = {
    'launcher_later': '稍后',
    'launcher_update_now': '立即更新',
    'update_game': '更新游戏',
    'start_game': '开始游戏',
    'retry': '重试',
    'pre_download': '预下载',
    'confirm_download': '确认下载',
}

#: 按钮在设置界面里的中文说明
BUTTON_LABELS: dict[str, str] = {
    'launcher_later': '启动器更新-稍后',
    'launcher_update_now': '启动器更新-立即更新',
    'update_game': '更新游戏',
    'start_game': '开始游戏（更新完成标志）',
    'retry': '重试',
    'pre_download': '预下载',
    'confirm_download': '确认下载',
}

#: 界面上出现其中任意一个文字，就认为启动器已经渲染完成、可以开始识别
UI_READY_TEXTS: tuple[str, ...] = (
    '更新游戏',
    '开始游戏',
    '预下载',
    '立即更新',
    '稍后',
    '确认下载',
    '已完成',
)


class Action(str, Enum):
    """一次流程要执行的操作。"""

    UPDATE_ALL = 'update_all'
    UPDATE_LAUNCHER = 'update_launcher'
    UPDATE_GAME = 'update_game'
    PRE_DOWNLOAD = 'pre_download'

    @property
    def label(self) -> str:
        return {
            Action.UPDATE_ALL: '全部更新',
            Action.UPDATE_LAUNCHER: '更新启动器',
            Action.UPDATE_GAME: '更新游戏',
            Action.PRE_DOWNLOAD: '预下载',
        }[self]


class LauncherUpdateOutcome(str, Enum):
    """启动器自身更新提示的处理结果。"""

    ALREADY_LATEST = 'already_latest'
    POSTPONED = 'postponed'
    UPDATED = 'updated'
    FAILED = 'failed'

    @property
    def detail(self) -> str:
        return {
            LauncherUpdateOutcome.ALREADY_LATEST: '米哈游启动器已是最新版本',
            LauncherUpdateOutcome.POSTPONED: (
                '启动器有更新，已按「稍后」跳过（下次打开启动器时会自动更新）'
            ),
            LauncherUpdateOutcome.UPDATED: '米哈游启动器已更新完成',
            LauncherUpdateOutcome.FAILED: '启动器更新失败或超时',
        }[self]


class UpdateOutcome(str, Enum):
    """单次「点按钮并等待」的结果。

    把「没有可更新的内容」与「真正的失败」区分开，是「无更新不打扰」的前提。
    """

    COMPLETED = 'completed'
    """已点击并确认完成。"""

    NO_UPDATE = 'no_update'
    """界面上没有对应按钮 —— 已是最新版本，属正常情况。"""

    TIMEOUT = 'timeout'
    """点了按钮，但等待超时。"""

    FAILED = 'failed'
    """其它失败（例如确认弹窗没出现）。"""

    CANCELLED = 'cancelled'
    """被用户停止。"""

    @property
    def success(self) -> bool:
        return self is UpdateOutcome.COMPLETED

    @property
    def silent(self) -> bool:
        """是否需要推送。无更新与用户停止都不推送。"""
        return self in (UpdateOutcome.NO_UPDATE, UpdateOutcome.CANCELLED)

    def message(self, action: Action, timeout_hours: float = 0.0) -> str:
        """把结果翻译成给用户看的一句话。"""
        if self is UpdateOutcome.COMPLETED:
            return '预下载已开始' if action is Action.PRE_DOWNLOAD else '已更新到最新版本'
        if self is UpdateOutcome.NO_UPDATE:
            return (
                '当前没有可预下载的版本'
                if action is Action.PRE_DOWNLOAD
                else '已是最新版本，无需更新'
            )
        if self is UpdateOutcome.CANCELLED:
            return '已停止'
        if self is UpdateOutcome.TIMEOUT:
            return f'等待更新超时（{timeout_hours:.1f} 小时）'
        return (
            '预下载未能开始（未找到确认按钮）'
            if action is Action.PRE_DOWNLOAD
            else '更新失败'
        )
