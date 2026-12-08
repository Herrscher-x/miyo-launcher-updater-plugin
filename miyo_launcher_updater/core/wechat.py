"""企业微信群机器人推送。

移植自 March7thAssistant 的 ``module/notification/wechatworkbot.py``，
只依赖主程序已有的 ``requests`` 与 ``PIL``（pyautogui 的依赖，主程序已装）。

企业微信限制：图片 base64 后不超过 2 MB。启动器 1600×900 截图直接转 PNG
可能超限，因此超过阈值时自动缩放并转 JPEG。
"""

from __future__ import annotations

import base64
import hashlib
import io
import time
from typing import Optional

import requests

WEBHOOK_BASE = 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key='
# 企业微信图片消息上限 2 MB，这里留出余量
MAX_IMAGE_BYTES = 1_800_000
DEFAULT_TIMEOUT = 20.0


class WeChatWorkBot:
    """企业微信群机器人。

    Args:
        key: webhook key（与 ``webhook_url`` 二选一）。
        webhook_url: 完整 webhook 地址，优先级高于 ``key``。
        logger: 可选日志回调 ``callable(str)``。
    """

    def __init__(
        self,
        key: str = '',
        webhook_url: str = '',
        logger=None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.key = (key or '').strip()
        self.webhook_url = (webhook_url or '').strip()
        self.logger = logger
        self.timeout = timeout

    # ---------------------------------------------------------------- 配置
    @property
    def configured(self) -> bool:
        return bool(self.webhook_url or self.key)

    def _url(self) -> str:
        if self.webhook_url:
            return self.webhook_url
        if self.key:
            return WEBHOOK_BASE + self.key
        raise RuntimeError('企业微信机器人未配置：缺少 key 或 webhook_url')

    def _log(self, message: str) -> None:
        if self.logger:
            self.logger(message)

    # ---------------------------------------------------------------- 发送
    def _post(self, payload: dict) -> bool:
        try:
            response = requests.post(self._url(), json=payload, timeout=self.timeout)
            response.raise_for_status()
            data = response.json()
        except Exception as exc:  # 网络异常不应中断整轮更新
            self._log(f'企业微信推送失败：{exc}')
            return False

        if data.get('errcode') != 0:
            self._log(
                f'企业微信推送被拒绝：errcode={data.get("errcode")} '
                f'errmsg={data.get("errmsg")}'
            )
            return False
        return True

    def send_text(self, text: str) -> bool:
        """发送纯文本消息。"""
        if not self.configured:
            return False
        return self._post({'msgtype': 'text', 'text': {'content': text}})

    def send_image(self, image_bytes: bytes) -> bool:
        """发送图片消息（base64 + md5）。"""
        if not self.configured:
            return False

        prepared = compress_image(image_bytes)
        if prepared is None:
            self._log('图片处理失败，跳过图片推送')
            return False

        payload = {
            'msgtype': 'image',
            'image': {
                'base64': base64.b64encode(prepared).decode('utf-8'),
                'md5': hashlib.md5(prepared).hexdigest(),
            },
        }
        return self._post(payload)

    def send(
        self,
        title: str,
        content: str = '',
        image_bytes: Optional[bytes] = None,
        retries: int = 2,
    ) -> bool:
        """发送 ``标题 + 正文``，若带图片则随后补发一张。

        Returns:
            文本消息是否发送成功。
        """
        if not self.configured:
            return False

        message = title if not content else (f'{title}\n{content}' if title else content)

        ok = False
        for attempt in range(max(1, retries)):
            ok = self.send_text(message)
            if ok:
                break
            if attempt < retries - 1:
                time.sleep(1.5)

        if ok and image_bytes:
            if not self.send_image(image_bytes):
                self._log('企业微信图片推送失败（文本已送达）')
        return ok

    def test(self) -> bool:
        """发送一条测试消息，用于校验配置。"""
        return self.send('米游启动器更新助手', '企业微信推送测试成功 ✅')


def compress_image(image_bytes: bytes) -> Optional[bytes]:
    """确保图片体积满足企业微信限制，必要时缩放并转 JPEG。"""
    if not image_bytes:
        return None
    if len(image_bytes) <= MAX_IMAGE_BYTES:
        return image_bytes

    try:
        from PIL import Image
    except Exception:
        return image_bytes

    try:
        image = Image.open(io.BytesIO(image_bytes))
        if image.mode not in ('RGB', 'L'):
            image = image.convert('RGB')

        for scale in (1.0, 0.8, 0.6, 0.45, 0.35):
            candidate = image
            if scale < 1.0:
                candidate = image.resize(
                    (max(1, int(image.width * scale)), max(1, int(image.height * scale))),
                    Image.LANCZOS,
                )
            for quality in (85, 70, 55, 40):
                buffer = io.BytesIO()
                candidate.save(buffer, format='JPEG', quality=quality, optimize=True)
                data = buffer.getvalue()
                if len(data) <= MAX_IMAGE_BYTES:
                    return data
        return None
    except Exception:
        return image_bytes
