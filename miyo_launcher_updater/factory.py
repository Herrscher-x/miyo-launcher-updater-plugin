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
        """返回基础每日运行记录。

        ``DEFAULT_GROUP = True``（已加入一条龙），父类的默认实现本来也会返回一条
        记录；这里显式返回并**兜住读取区服偏移时的异常**，避免一条龙在配置未就绪
        时因为读不到 ``game_refresh_hour_offset`` 而整个应用组初始化失败。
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
