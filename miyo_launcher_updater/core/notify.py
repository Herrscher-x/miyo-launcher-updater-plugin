"""按推送目标分发通知。

四个目标（启动器 / 绝区零 / 原神 / 星穹铁道）可以各自指向不同的企业微信群机器人；
某个目标没单独启用时回退到全局默认机器人，所以只配一个机器人也能用。

配置通过 duck-typing 注入（见 :class:`TargetNotifier` 的 ``cfg`` 说明），
这样本模块不依赖一条龙的 ``ApplicationConfig`` 实现。
"""

from __future__ import annotations

from typing import Callable, Optional

from .consts import ALL_TARGETS, TARGET_LABELS
from .wechat import WeChatWorkBot


class TargetNotifier:
    """按目标分发企业微信通知。

    ``cfg`` 需要提供以下属性/方法：

    * ``wechat_enabled: bool`` —— 推送总开关
    * ``wechat_key: str`` / ``wechat_webhook_url: str`` —— 全局默认机器人
    * ``wechat_target(target) -> tuple[bool, str, str]``
      —— 返回该目标的 ``(是否启用, key, webhook_url)``
    * ``notify_on_start: bool`` / ``notify_on_finish: bool`` / ``notify_on_error: bool``
    * ``attach_screenshot: bool``
    """

    def __init__(self, cfg, log: Callable[[str], None]) -> None:
        self.cfg = cfg
        self.log = log
        self._bots: dict[str, Optional[WeChatWorkBot]] = {}

    # ---------------------------------------------------------------- 解析
    def bot_for(self, target: str) -> Optional[WeChatWorkBot]:
        """返回某个目标对应的机器人（结果带缓存）；未配置时返回 None。"""
        if target in self._bots:
            return self._bots[target]

        bot: Optional[WeChatWorkBot] = None
        if getattr(self.cfg, 'wechat_enabled', False):
            bot = self._build_target_bot(target) or self._build_global_bot()

        self._bots[target] = bot
        return bot

    def _build_target_bot(self, target: str) -> Optional[WeChatWorkBot]:
        try:
            enabled, key, url = self.cfg.wechat_target(target)
        except Exception:
            return None
        if not enabled or not (key or url):
            return None
        self.log(f'推送目标「{TARGET_LABELS.get(target, target)}」使用独立机器人')
        return WeChatWorkBot(key=key, webhook_url=url, logger=self.log)

    def _build_global_bot(self) -> Optional[WeChatWorkBot]:
        key = getattr(self.cfg, 'wechat_key', '') or ''
        url = getattr(self.cfg, 'wechat_webhook_url', '') or ''
        if not (key or url):
            return None
        return WeChatWorkBot(key=key, webhook_url=url, logger=self.log)

    # ---------------------------------------------------------------- 发送
    def _allow(self, kind: str) -> bool:
        if kind == 'start':
            return bool(getattr(self.cfg, 'notify_on_start', True))
        if kind == 'finish':
            return bool(getattr(self.cfg, 'notify_on_finish', True))
        if kind == 'error':
            return bool(getattr(self.cfg, 'notify_on_error', True))
        return True

    def notify(
        self,
        target: str,
        title: str,
        content: str = '',
        image: Optional[bytes] = None,
        kind: str = 'info',
    ) -> bool:
        """向指定目标推送一条通知。

        Args:
            target: ``launcher`` 或游戏 ID。
            kind: ``start`` / ``finish`` / ``error`` / ``info``，
                ``info`` 不受开关限制。
            image: 可选的 PNG 字节流；是否真的附带由 ``attach_screenshot`` 决定。
        """
        bot = self.bot_for(target)
        if bot is None or not self._allow(kind):
            return False

        if image is not None and not getattr(self.cfg, 'attach_screenshot', True):
            image = None

        label = TARGET_LABELS.get(target, target)
        self.log(f'向「{label}」推送：{title}')
        return bot.send(title, content, image)

    # ---------------------------------------------------------------- 测试
    def test_all(self) -> list[tuple[str, bool]]:
        """给每个已配置的目标各发一条测试消息。"""
        outcomes: list[tuple[str, bool]] = []
        for target in ALL_TARGETS:
            bot = self.bot_for(target)
            if bot is None or not bot.configured:
                continue
            label = TARGET_LABELS.get(target, target)
            ok = bot.send(f'【测试】{label}', '米游启动器更新助手推送测试 ✅')
            outcomes.append((label, ok))
        return outcomes
