"""插件设置界面。

采用 INTERFACE 模式（``VerticalScrollInterface``）：设置项较多，
自带滚动区，不会像 FLYOUT 那样被截断。

两个来自框架的硬约束（已按源码核实）：

1. `AppSettingManager` 是 ``interface_cls(self.ctx)`` 调用的，所以
   ``__init__`` 只能接收一个 ``ctx``。
2. `VerticalScrollInterface` 在**首次** ``on_interface_shown()`` 时才调
   ``get_content_widget()`` 建控件；因此控件的 ``init_with_adapter``
   必须写在 ``on_interface_shown()`` 里、且在 ``super()`` 之后。

配置绑定用 ``get_prop_adapter(config, '属性名')``：它**读**配置走
``getattr``、**写**配置走 ``config.update(属性名, 值)``，所以属性名
必须就是 YAML 里的键。本插件的配置类已按这个规则把每个可编辑项
做成同名 property。
"""

from PySide6.QtWidgets import QHBoxLayout, QWidget

from one_dragon.base.config.config_item import ConfigItem
from one_dragon.utils.log_utils import log
from one_dragon_qt.services.app_setting.app_setting_provider import GroupIdMixin
from one_dragon_qt.utils.config_utils import get_prop_adapter
from one_dragon_qt.widgets.column import Column
from one_dragon_qt.widgets.setting_card.combo_box_setting_card import (
    ComboBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.multi_selection_combo_box_setting_card import (
    MultiSelectionComboBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.push_setting_card import PushSettingCard
from one_dragon_qt.widgets.setting_card.spin_box_setting_card import (
    DoubleSpinBoxSettingCard,
)
from one_dragon_qt.widgets.setting_card.switch_setting_card import SwitchSettingCard
from one_dragon_qt.widgets.setting_card.text_setting_card import TextSettingCard
from one_dragon_qt.widgets.vertical_scroll_interface import VerticalScrollInterface

from . import const
from .app_config import ACTION_LABELS, ACTION_OPTIONS
from .core import consts
from .core.notify import TargetNotifier

# 运行模式下拉项（存进 YAML 的是英文枚举值）
_ACTION_ITEMS = [ConfigItem(label=ACTION_LABELS[key], value=key) for key in ACTION_OPTIONS]

# 游戏多选项（存进 YAML 的是 launcher 认的游戏 ID）
_GAME_ITEMS = [
    ConfigItem(label=meta['full_name'], value=game)
    for game, meta in consts.GAMES.items()
]

# 注意：按钮文字（button_*）属于插件内部实现细节，不在设置界面暴露。
# 只有启动器改版换了文案时才需要动，届时直接改插件配置 YAML 里的 button_* 键。


class MiYoLauncherUpdaterSettingInterface(VerticalScrollInterface, GroupIdMixin):
    """米游启动器更新助手的设置页。"""

    def __init__(self, ctx) -> None:
        VerticalScrollInterface.__init__(
            self,
            content_widget=None,
            object_name='miyo_launcher_updater_setting_interface',
            nav_text_cn='米游启动器更新助手',
        )
        self.ctx = ctx
        self.config = None
        self._bindings: list[tuple[object, str]] = []

    # ------------------------------------------------------------ 构建界面
    def get_content_widget(self) -> QWidget:
        # 每次重建都要重置绑定表，避免重复绑定
        self._bindings = []

        root = QWidget(self)
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)

        root_layout.addWidget(self._build_left_column(), stretch=1)
        root_layout.addWidget(self._build_right_column(), stretch=1)
        return root

    def _build_left_column(self) -> QWidget:
        column = Column()

        # ---- 运行模式 ----
        self.action_opt = self._bind(
            column,
            ComboBoxSettingCard(
                icon='',
                title='运行模式',
                content='决定这次运行要做哪些事',
                options_list=_ACTION_ITEMS,
            ),
            'action',
        )

        self.games_opt = self._bind(
            column,
            MultiSelectionComboBoxSettingCard(
                icon='',
                title='参与的游戏',
                content='按 绝区零 → 原神 → 星穹铁道 顺序处理',
                options_list=_GAME_ITEMS,
            ),
            'enabled_games',
        )

        # ---- 启动器 ----
        self.launcher_path_opt = self._bind(
            column,
            TextSettingCard(
                icon='',
                title='启动器路径',
                content='留空则自动从注册表 / 运行中的进程探测',
                input_placeholder='例如 D:/miHoYo Launcher/launcher.exe',
                input_max_width=320,
            ),
            'launcher_path',
        )

        self.launcher_title_opt = self._bind(
            column,
            TextSettingCard(
                icon='',
                title='启动器窗口标题',
                content='精确匹配，用于定位窗口',
                input_max_width=240,
            ),
            'launcher_title',
        )

        self.launcher_process_opt = self._bind(
            column,
            TextSettingCard(
                icon='',
                title='启动器进程名',
                content='子串匹配，会同时结束 HYPHelper 等辅助进程',
                input_max_width=200,
            ),
            'launcher_process',
        )

        # ---- 超时与识别 ----
        self.update_timeout_opt = self._bind(
            column,
            DoubleSpinBoxSettingCard(
                icon='',
                title='更新游戏超时',
                content='单位：小时',
                step=0.5,
                minimum=0.5,
                maximum=48.0,
            ),
            'update_game_timeout_h',
        )

        self.launcher_timeout_opt = self._bind(
            column,
            DoubleSpinBoxSettingCard(
                icon='',
                title='启动器自身更新超时',
                content='单位：分钟',
                step=5.0,
                minimum=5.0,
                maximum=240.0,
            ),
            'launcher_update_timeout_min',
        )

        self.poll_opt = self._bind(
            column,
            DoubleSpinBoxSettingCard(
                icon='',
                title='轮询间隔',
                content='单位：秒（等待下载完成时的检查频率）',
                step=5.0,
                minimum=5.0,
                maximum=3600.0,
            ),
            'poll_interval_s',
        )

        self.ready_delay_opt = self._bind(
            column,
            DoubleSpinBoxSettingCard(
                icon='',
                title='启动缓冲时间',
                content='单位：秒（启动启动器后等界面加载）',
                step=0.5,
                minimum=0.0,
                maximum=30.0,
            ),
            'ready_delay',
        )

        self.switch_delay_opt = self._bind(
            column,
            DoubleSpinBoxSettingCard(
                icon='',
                title='切页缓冲时间',
                content='单位：秒（复用已开着的启动器切换游戏页）',
                step=0.5,
                minimum=0.0,
                maximum=60.0,
            ),
            'switch_delay',
        )

        self.background_opt = self._bind(
            column,
            SwitchSettingCard(
                icon='',
                title='后台截图',
                content='PrintWindow 截图，窗口被遮挡也能截；驱动不兼容时关闭',
            ),
            'background_screenshot',
        )

        column.add_stretch(1)
        return column

    def _build_right_column(self) -> QWidget:
        column = Column()

        # ---- 企业微信 ----
        self.wechat_enabled_opt = self._bind(
            column,
            SwitchSettingCard(icon='', title='启用企业微信推送'),
            'wechat_enabled',
        )

        self.wechat_key_opt = self._bind(
            column,
            TextSettingCard(
                icon='',
                title='全局默认 Key',
                content='下面某个目标没单独配置时回退用它',
                input_placeholder='只填 key 后面那串',
                input_max_width=320,
                is_password=True,
            ),
            'wechat_key',
        )

        self.wechat_url_opt = self._bind(
            column,
            TextSettingCard(
                icon='',
                title='全局默认 Webhook',
                content='也可直接填完整 Webhook 地址，优先级高于 Key',
                input_max_width=320,
            ),
            'wechat_webhook_url',
        )

        for target in consts.ALL_TARGETS:
            label = consts.TARGET_LABELS[target]
            self._bind(
                column,
                SwitchSettingCard(
                    icon='',
                    title=f'{label} 独立推送',
                    content=f'{label}的消息单独推送到另一个群',
                ),
                f'wechat_target_enabled_{target}',
            )
            self._bind(
                column,
                TextSettingCard(
                    icon='',
                    title=f'{label} Key',
                    input_placeholder='该群机器人的 key',
                    input_max_width=320,
                    is_password=True,
                ),
                f'wechat_target_key_{target}',
            )

        self.notify_start_opt = self._bind(
            column,
            SwitchSettingCard(
                icon='',
                title='开始下载时推送',
                content='只有确实检测到可更新内容才会触发',
            ),
            'notify_on_start',
        )

        self.notify_finish_opt = self._bind(
            column,
            SwitchSettingCard(icon='', title='完成时推送'),
            'notify_on_finish',
        )

        self.notify_error_opt = self._bind(
            column,
            SwitchSettingCard(icon='', title='出错时推送'),
            'notify_on_error',
        )

        self.attach_shot_opt = self._bind(
            column,
            SwitchSettingCard(
                icon='',
                title='附带截图',
                content='超过 1.8 MB 会自动缩图转 JPEG',
            ),
            'attach_screenshot',
        )

        self.test_push_opt = PushSettingCard(
            icon='',
            title='测试推送',
            text='发送测试消息',
            content='给每个已配置的目标各发一条',
        )
        self.test_push_opt.clicked.connect(self._on_test_push_clicked)
        column.add_widget(self.test_push_opt)

        # 按钮文字属于插件内部实现细节（只有启动器改版换了文案时才需要动），
        # 不在界面上暴露；需要时直接在 YAML 里改 button_* 键。

        column.add_stretch(1)
        return column

    # -------------------------------------------------------------- 绑定
    def _bind(self, column, card, prop: str):
        """把卡片加进列并登记待绑定属性，返回卡片方便后续引用。"""
        column.add_widget(card)
        self._bindings.append((card, prop))
        return card

    # ------------------------------------------------------------ 生命周期
    def on_interface_shown(self) -> None:
        # 必须先调父类：它会在首次显示时调 get_content_widget() 建控件
        super().on_interface_shown()

        try:
            self.config = self.ctx.run_context.get_config(
                app_id=const.APP_ID,
                instance_idx=self.ctx.current_instance_idx,
                group_id=self.group_id,
            )
        except Exception as exc:
            log.error(f'读取插件配置失败：{exc}', exc_info=True)
            return

        for card, prop in self._bindings:
            try:
                card.init_with_adapter(get_prop_adapter(self.config, prop))
            except Exception as exc:
                log.error(f'绑定配置项 {prop} 失败：{exc}', exc_info=True)

        self.test_push_opt.setContent('给每个已配置的目标各发一条')

    # -------------------------------------------------------------- 业务
    def _on_test_push_clicked(self) -> None:
        if self.config is None:
            self.test_push_opt.setContent('请先在插件设置里配置后再测试')
            return

        try:
            outcomes = TargetNotifier(self.config, log.info).test_all()
        except Exception as exc:
            log.error(f'测试推送失败：{exc}', exc_info=True)
            self.test_push_opt.setContent(f'❌ 测试推送异常：{exc}')
            return

        if not outcomes:
            self.test_push_opt.setContent('⚠️ 还没有配置任何机器人（全局或分目标都为空）')
            return

        ok = sum(1 for _label, passed in outcomes if passed)
        total = len(outcomes)
        detail = '、'.join(
            f'{label}{"✅" if passed else "❌"}' for label, passed in outcomes
        )
        self.test_push_opt.setContent(f'{ok}/{total} 成功：{detail}')

        try:
            self.show_info_bar(
                title='测试推送',
                content=f'{ok}/{total} 成功：{detail}',
            )
        except Exception:
            pass
