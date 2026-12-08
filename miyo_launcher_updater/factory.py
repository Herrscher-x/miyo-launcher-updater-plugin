"""插件工厂：被 ``ApplicationFactoryManager`` 自动发现并注册为一个应用。"""

from __future__ import annotations

from one_dragon.base.operation.application.application_factory import ApplicationFactory
from one_dragon.base.operation.application_run_record import AppRunRecord

from . import const
from .app import MiYoLauncherUpdaterApp
from .app_config import MiYoLauncherUpdaterConfig


class MiYoLauncherUpdaterFactory(ApplicationFactory):
    """米游启动器更新助手的工厂。"""

    def __init__(self, ctx) -> None:
        ApplicationFactory.__init__(self, const)
        self.ctx = ctx

    def create_application(self, instance_idx: int, group_id: str) -> MiYoLauncherUpdaterApp:
        return MiYoLauncherUpdaterApp(self.ctx, instance_idx, group_id)

    def create_config(self, instance_idx: int, group_id: str) -> MiYoLauncherUpdaterConfig:
        return MiYoLauncherUpdaterConfig(instance_idx, group_id)

    def create_run_record(self, instance_idx: int) -> AppRunRecord | None:
        """本应用是 standalone（``DEFAULT_GROUP = False``），父类默认不给运行记录。

        这里显式返回基础每日记录，让「应用运行」页能看到上次运行状态。
        """
        offset = 0
        try:
            offset = self.ctx.game_account_config.game_refresh_hour_offset
        except Exception:
            offset = 0

        return AppRunRecord(
            app_id=self.app_id,
            instance_idx=instance_idx,
            game_refresh_hour_offset=offset,
        )
