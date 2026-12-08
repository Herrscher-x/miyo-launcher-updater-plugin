"""插件配置。

继承一条龙的 :class:`ApplicationConfig`（本质是 :class:`YamlOperator`），
落盘位置由框架决定::

    <work_dir>/config/<NN>/<应用组>/miyo_launcher_updater.yml

这里只做「读写 + 默认值 + 惰性自动探测」，不依赖 Qt，便于单独测试。
"""

from __future__ import annotations

import os

from one_dragon.base.operation.application.application_config import ApplicationConfig

from . import const
from .core import consts
from .core.launcher_ctrl import detect_launcher_path

#: 可选的运行模式
ACTION_UPDATE_ALL = 'update_all'
ACTION_UPDATE_LAUNCHER = 'update_launcher'
ACTION_UPDATE_GAME = 'update_game'
ACTION_PRE_DOWNLOAD = 'pre_download'

ACTION_OPTIONS: tuple[str, ...] = (
    ACTION_UPDATE_ALL,
    ACTION_UPDATE_LAUNCHER,
    ACTION_UPDATE_GAME,
    ACTION_PRE_DOWNLOAD,
)

ACTION_LABELS: dict[str, str] = {
    ACTION_UPDATE_ALL: '全部更新（启动器 + 每个游戏的预下载与更新）',
    ACTION_UPDATE_LAUNCHER: '只更新米哈游启动器',
    ACTION_UPDATE_GAME: '只更新游戏',
    ACTION_PRE_DOWNLOAD: '只预下载游戏',
}

#: 设置界面会绑定的全部配置属性名。
#:
#: **属性名必须与 YAML 存储键完全一致**：一条龙的 ``YamlConfigAdapter``
#: 读配置走 ``getattr(config, 属性名)``、写配置走 ``config.update(属性名, 值)``，
#: 两者不一致就会出现「界面上改了、程序仍读旧值」的假象。
BINDABLE_PROPS: tuple[str, ...] = (
    'action',
    'enabled_games',
    'launcher_path',
    'launcher_title',
    'launcher_process',
    'update_game_timeout_h',
    'launcher_update_timeout_min',
    'poll_interval_s',
    'ready_delay',
    'switch_delay',
    'background_screenshot',
    'wechat_enabled',
    'wechat_key',
    'wechat_webhook_url',
    *(f'wechat_target_enabled_{target}' for target in consts.ALL_TARGETS),
    *(f'wechat_target_key_{target}' for target in consts.ALL_TARGETS),
    'notify_on_start',
    'notify_on_finish',
    'notify_on_error',
    'attach_screenshot',
    # 说明：button_* 是插件内部实现细节，不在设置界面暴露，
    # 因此不列入这里；需要时直接改 YAML 的 button_* 键。
)


def _as_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'on', '是')
    return bool(value)


def _as_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _button_prop(button_key: str) -> property:
    """把 ``button()/set_button()`` 包装成可按属性名绑定的 property。"""

    def getter(self) -> str:
        return self.button(button_key)

    def setter(self, new_value) -> None:
        self.set_button(button_key, '' if new_value is None else str(new_value))

    return property(getter, setter)


def _target_prop(target: str, field: str) -> property:
    """把某个推送目标的 ``enabled`` / ``key`` / ``webhook_url`` 暴露成属性。"""

    def getter(self):
        enabled, key, url = self.wechat_target(target)
        if field == 'enabled':
            return enabled
        return key if field == 'key' else url

    def setter(self, new_value) -> None:
        enabled, key, url = self.wechat_target(target)
        if field == 'enabled':
            enabled = bool(new_value)
        elif field == 'key':
            key = str(new_value or '')
        else:
            url = str(new_value or '')
        self.set_wechat_target(target, enabled, key, url)

    return property(getter, setter)


def _game_prop(game: str) -> property:
    """把「某个游戏是否参与运行」暴露成布尔属性。"""

    def getter(self) -> bool:
        return game in self.enabled_games

    def setter(self, new_value) -> None:
        current = [g for g in consts.GAMES if g in set(self.enabled_games)]
        if new_value:
            if game not in current:
                current = [g for g in consts.GAMES if g in set(current) | {game}]
        else:
            current = [g for g in current if g != game]
        self.enabled_games = current

    return property(getter, setter)


class MiYoLauncherUpdaterConfig(ApplicationConfig):

    def __init__(self, instance_idx: int, group_id: str) -> None:
        ApplicationConfig.__init__(
            self,
            app_id=const.APP_ID,
            instance_idx=instance_idx,
            group_id=group_id,
        )

    # ---------------------------------------------------------------- 运行模式
    @property
    def action(self) -> str:
        value = self.get('action', ACTION_UPDATE_ALL)
        return value if value in ACTION_OPTIONS else ACTION_UPDATE_ALL

    @action.setter
    def action(self, new_value: str) -> None:
        self.update('action', new_value if new_value in ACTION_OPTIONS else ACTION_UPDATE_ALL)

    @property
    def enabled_games(self) -> list[str]:
        """参与运行的游戏 ID，按 ``consts.GAMES`` 的定义顺序返回。

        * 配置里**没有这个键** → 默认三个游戏全选
        * 配置里是**明确的空列表** → 返回空，由应用在「开始」节点报错提示，
          不在这里悄悄回退成全选（否则设置界面上关掉所有游戏会看起来无效）
        """
        raw = self.get('enabled_games', None)
        if not isinstance(raw, list):
            return list(consts.GAMES)
        chosen = {str(item) for item in raw}
        return [game for game in consts.GAMES if game in chosen]

    @enabled_games.setter
    def enabled_games(self, new_value: list[str]) -> None:
        self.update('enabled_games', [g for g in consts.GAMES if g in set(new_value or [])])

    # ---------------------------------------------------------------- 启动器
    @property
    def launcher_path(self) -> str:
        """启动器路径；配置为空或失效时自动探测（注册表 → 运行中的进程）。"""
        value = str(self.get('launcher_path', '') or '')
        if value and os.path.exists(value):
            return value

        detected = detect_launcher_path(self.launcher_process)
        if detected:
            self.update('launcher_path', detected)
            return detected
        return value

    @launcher_path.setter
    def launcher_path(self, new_value: str) -> None:
        self.update('launcher_path', str(new_value or ''))

    @property
    def launcher_title(self) -> str:
        return str(self.get('launcher_title', '米哈游启动器') or '米哈游启动器')

    @launcher_title.setter
    def launcher_title(self, new_value: str) -> None:
        self.update('launcher_title', str(new_value or '米哈游启动器'))

    @property
    def launcher_process(self) -> str:
        return str(self.get('launcher_process', 'HYP') or 'HYP')

    @launcher_process.setter
    def launcher_process(self, new_value: str) -> None:
        self.update('launcher_process', str(new_value or 'HYP'))

    # ---------------------------------------------------------------- 超时
    @property
    def update_game_timeout_h(self) -> float:
        return max(0.1, _as_float(self.get('update_game_timeout_h', 12.0), 12.0))

    @update_game_timeout_h.setter
    def update_game_timeout_h(self, new_value: float) -> None:
        self.update('update_game_timeout_h', max(0.1, _as_float(new_value, 12.0)))

    @property
    def launcher_update_timeout_min(self) -> float:
        return max(1.0, _as_float(self.get('launcher_update_timeout_min', 60.0), 60.0))

    @launcher_update_timeout_min.setter
    def launcher_update_timeout_min(self, new_value: float) -> None:
        self.update('launcher_update_timeout_min', max(1.0, _as_float(new_value, 60.0)))

    @property
    def poll_interval_s(self) -> float:
        return max(5.0, _as_float(self.get('poll_interval_s', 60.0), 60.0))

    @poll_interval_s.setter
    def poll_interval_s(self, new_value: float) -> None:
        self.update('poll_interval_s', max(5.0, _as_float(new_value, 60.0)))

    @property
    def ready_delay(self) -> float:
        return max(0.0, _as_float(self.get('ready_delay', 1.0), 1.0))

    @ready_delay.setter
    def ready_delay(self, new_value: float) -> None:
        self.update('ready_delay', max(0.0, _as_float(new_value, 1.0)))

    @property
    def switch_delay(self) -> float:
        return max(0.0, _as_float(self.get('switch_delay', 3.0), 3.0))

    @switch_delay.setter
    def switch_delay(self, new_value: float) -> None:
        self.update('switch_delay', max(0.0, _as_float(new_value, 3.0)))

    @property
    def background_screenshot(self) -> bool:
        return _as_bool(self.get('background_screenshot', True), True)

    @background_screenshot.setter
    def background_screenshot(self, new_value: bool) -> None:
        self.update('background_screenshot', bool(new_value))

    # ---------------------------------------------------------------- 按钮文字
    # 存储键就是 `button_<key>`，与供设置界面绑定的 property 同名。
    # 这一点很关键：一条龙的 YamlConfigAdapter 读配置用 getattr、
    # 写配置用 config.update(字段名, 值)，字段名必须和存储键一致，
    # 否则界面改了值、代码仍读旧键，表现为「设置不生效」。
    def button(self, key: str) -> str:
        """取按钮文字：用户覆盖优先，否则用内置默认值。"""
        value = self.get(f'button_{key}', None)
        if isinstance(value, str) and value.strip():
            return value.strip()

        # 兼容旧版把覆盖项存在嵌套 buttons 字典里的配置
        legacy = self.get('buttons', None)
        if isinstance(legacy, dict):
            old = legacy.get(key)
            if isinstance(old, str) and old.strip():
                return old.strip()

        return consts.DEFAULT_BUTTONS.get(key, '')

    def set_button(self, key: str, text: str) -> None:
        value = '' if text is None else str(text).strip()
        if not value:
            value = consts.DEFAULT_BUTTONS.get(key, '')
        self.update(f'button_{key}', value)

    # ---------------------------------------------------------------- 推送
    @property
    def wechat_enabled(self) -> bool:
        return _as_bool(self.get('wechat_enabled', False), False)

    @wechat_enabled.setter
    def wechat_enabled(self, new_value: bool) -> None:
        self.update('wechat_enabled', bool(new_value))

    @property
    def wechat_key(self) -> str:
        return str(self.get('wechat_key', '') or '')

    @wechat_key.setter
    def wechat_key(self, new_value: str) -> None:
        self.update('wechat_key', str(new_value or ''))

    @property
    def wechat_webhook_url(self) -> str:
        return str(self.get('wechat_webhook_url', '') or '')

    @wechat_webhook_url.setter
    def wechat_webhook_url(self, new_value: str) -> None:
        self.update('wechat_webhook_url', str(new_value or ''))

    def wechat_target(self, target: str) -> tuple[bool, str, str]:
        """返回某个目标的 ``(是否启用, key, webhook_url)``。

        存储键同样是扁平的三项：``wechat_target_{enabled,key,url}_<target>``。
        """
        enabled = _as_bool(self.get(f'wechat_target_enabled_{target}', None), False)
        key = str(self.get(f'wechat_target_key_{target}', '') or '')
        url = str(self.get(f'wechat_target_url_{target}', '') or '')

        if not enabled and not key and not url:
            # 兼容旧版嵌套 wechat_targets 字典
            legacy = self.get('wechat_targets', None)
            if isinstance(legacy, dict):
                item = legacy.get(target)
                if isinstance(item, dict):
                    enabled = _as_bool(item.get('enabled', False), False)
                    key = str(item.get('key', '') or '')
                    url = str(item.get('webhook_url', '') or '')

        return enabled, key, url

    def set_wechat_target(
        self, target: str, enabled: bool, key: str, webhook_url: str = ''
    ) -> None:
        self.update(f'wechat_target_enabled_{target}', bool(enabled))
        self.update(f'wechat_target_key_{target}', str(key or ''))
        self.update(f'wechat_target_url_{target}', str(webhook_url or ''))

    @property
    def notify_on_start(self) -> bool:
        return _as_bool(self.get('notify_on_start', True), True)

    @notify_on_start.setter
    def notify_on_start(self, new_value: bool) -> None:
        self.update('notify_on_start', bool(new_value))

    @property
    def notify_on_finish(self) -> bool:
        return _as_bool(self.get('notify_on_finish', True), True)

    @notify_on_finish.setter
    def notify_on_finish(self, new_value: bool) -> None:
        self.update('notify_on_finish', bool(new_value))

    @property
    def notify_on_error(self) -> bool:
        return _as_bool(self.get('notify_on_error', True), True)

    @notify_on_error.setter
    def notify_on_error(self, new_value: bool) -> None:
        self.update('notify_on_error', bool(new_value))

    @property
    def attach_screenshot(self) -> bool:
        return _as_bool(self.get('attach_screenshot', True), True)

    @attach_screenshot.setter
    def attach_screenshot(self, new_value: bool) -> None:
        self.update('attach_screenshot', bool(new_value))

    # ---------------------------------------------------------------- 首次初始化
    def ensure_defaults(self) -> bool:
        """把默认值写进配置文件，方便用户找到并手改（尤其企业微信的几项）。

        Returns:
            是否真的写入了文件。
        """
        defaults = {
            'action': ACTION_UPDATE_ALL,
            'enabled_games': list(consts.GAMES),
            'launcher_path': '',
            'launcher_title': '米哈游启动器',
            'launcher_process': 'HYP',
            'update_game_timeout_h': 12.0,
            'launcher_update_timeout_min': 60.0,
            'poll_interval_s': 60.0,
            'ready_delay': 1.0,
            'switch_delay': 3.0,
            'background_screenshot': True,
            'wechat_enabled': False,
            'wechat_key': '',
            'wechat_webhook_url': '',
            'notify_on_start': True,
            'notify_on_finish': True,
            'notify_on_error': True,
            'attach_screenshot': True,
        }

        # 按钮文字默认值直接落盘，用户在设置界面里能看到当前生效值
        for key, text in consts.DEFAULT_BUTTONS.items():
            defaults[f'button_{key}'] = text

        # 各推送目标的独立机器人（默认都不启用）
        for target in consts.ALL_TARGETS:
            defaults[f'wechat_target_enabled_{target}'] = False
            defaults[f'wechat_target_key_{target}'] = ''
            defaults[f'wechat_target_url_{target}'] = ''

        if not isinstance(getattr(self, 'data', None), dict):
            self.data = {}

        changed = False
        for key, value in defaults.items():
            if key not in self.data:
                self.data[key] = value
                changed = True

        if not changed:
            return False

        try:
            from pathlib import Path

            if self.file_path:
                Path(self.file_path).parent.mkdir(parents=True, exist_ok=True)
            self.save()
            return True
        except Exception:
            return False

    # --------------------------------------------- 供设置界面绑定的扁平属性
    # 说明：一条龙的 get_prop_adapter 按属性名读写配置，不方便处理嵌套键，
    # 这里把按钮文字、游戏开关、各目标机器人拆成独立 property，界面直接绑定即可。

    button_launcher_later = _button_prop('launcher_later')
    button_launcher_update_now = _button_prop('launcher_update_now')
    button_update_game = _button_prop('update_game')
    button_start_game = _button_prop('start_game')
    button_retry = _button_prop('retry')
    button_pre_download = _button_prop('pre_download')
    button_confirm_download = _button_prop('confirm_download')

    game_nap_cn = _game_prop('nap_cn')
    game_hk4e_cn = _game_prop('hk4e_cn')
    game_hkrpg_cn = _game_prop('hkrpg_cn')

    wechat_target_enabled_launcher = _target_prop('launcher', 'enabled')
    wechat_target_key_launcher = _target_prop('launcher', 'key')
    wechat_target_url_launcher = _target_prop('launcher', 'webhook_url')

    wechat_target_enabled_nap_cn = _target_prop('nap_cn', 'enabled')
    wechat_target_key_nap_cn = _target_prop('nap_cn', 'key')
    wechat_target_url_nap_cn = _target_prop('nap_cn', 'webhook_url')

    wechat_target_enabled_hk4e_cn = _target_prop('hk4e_cn', 'enabled')
    wechat_target_key_hk4e_cn = _target_prop('hk4e_cn', 'key')
    wechat_target_url_hk4e_cn = _target_prop('hk4e_cn', 'webhook_url')

    wechat_target_enabled_hkrpg_cn = _target_prop('hkrpg_cn', 'enabled')
    wechat_target_key_hkrpg_cn = _target_prop('hkrpg_cn', 'key')
    wechat_target_url_hkrpg_cn = _target_prop('hkrpg_cn', 'webhook_url')
