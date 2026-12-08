"""应用设置入口（设置声明文件）。

文件名 `app_setting.py` 会被一条龙的 `AppSettingManager` 自动发现在
插件目录第一层（规则：``stem == 'app_setting'`` 或 ``*_app_setting``），
并在运行卡片的齿轮按钮上生效。
"""

from one_dragon_qt.services.app_setting.app_setting_provider import (
    AppSettingProvider,
    SettingType,
)

from . import const


class MiYoLauncherUpdaterAppSetting(AppSettingProvider):
    """米游启动器更新助手的设置入口。"""

    app_id = const.APP_ID
    # 设置项较多（运行模式、启动器、超时、按钮文字、企业微信），
    # 用 INTERFACE 二级页面，自带滚动区，不会被截断。
    setting_type = SettingType.INTERFACE

    @staticmethod
    def get_setting_cls() -> type:
        # 惰性导入：避免插件被发现时就拉起重型 Qt 界面
        from .setting_interface import MiYoLauncherUpdaterSettingInterface

        return MiYoLauncherUpdaterSettingInterface
