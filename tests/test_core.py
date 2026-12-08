"""插件核心层单元测试（不需要安装一条龙）。

只测不依赖 ``one_dragon`` 的纯逻辑：按钮匹配语义、坐标换算、推送分组、
微信图片压缩、OCR 结果适配。

运行::

    python tests/test_core.py
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from miyo_launcher_updater.core import consts  # noqa: E402
from miyo_launcher_updater.core.automation import LauncherAutomation, OcrLine  # noqa: E402
from miyo_launcher_updater.core.capture import Shot  # noqa: E402
from miyo_launcher_updater.core.consts import (  # noqa: E402
    Action,
    LauncherUpdateOutcome,
    UpdateOutcome,
)
from miyo_launcher_updater.core.notify import TargetNotifier  # noqa: E402
from miyo_launcher_updater.core.ocr_adapter import build_ocr_func  # noqa: E402
from miyo_launcher_updater.core.wechat import (  # noqa: E402
    MAX_IMAGE_BYTES,
    WeChatWorkBot,
    compress_image,
)

PASS = '[通过]'
FAIL = '[失败]'
_failures: list[str] = []


def check(ok: bool, message: str) -> bool:
    print(f'{PASS if ok else FAIL} {message}')
    if not ok:
        _failures.append(message)
    return ok


def section(title: str) -> None:
    print(f'\n{"=" * 62}\n{title}\n{"=" * 62}')


def _quiet(_message: str) -> None:
    pass


# ---------------------------------------------------------------- 结果语义


def test_outcome_semantics() -> None:
    section('1. 操作结果语义（无更新不打扰）')

    check(UpdateOutcome.COMPLETED.success, 'COMPLETED 视为成功')
    check(not UpdateOutcome.NO_UPDATE.success, 'NO_UPDATE 不视为成功')
    check(UpdateOutcome.NO_UPDATE.silent, 'NO_UPDATE 静默（不推送）')
    check(UpdateOutcome.CANCELLED.silent, 'CANCELLED 静默（不推送）')
    check(not UpdateOutcome.TIMEOUT.silent, 'TIMEOUT 需要推送')
    check(not UpdateOutcome.FAILED.silent, 'FAILED 需要推送')
    check(not UpdateOutcome.COMPLETED.silent, 'COMPLETED 需要推送')

    check(
        UpdateOutcome.NO_UPDATE.message(Action.UPDATE_GAME) == '已是最新版本，无需更新',
        'NO_UPDATE 文案正确',
    )
    check(
        UpdateOutcome.NO_UPDATE.message(Action.PRE_DOWNLOAD) == '当前没有可预下载的版本',
        'NO_UPDATE 预下载文案正确',
    )
    check(
        '12.0' in UpdateOutcome.TIMEOUT.message(Action.UPDATE_GAME, 12.0),
        'TIMEOUT 文案包含超时小时数',
    )

    check(
        LauncherUpdateOutcome.ALREADY_LATEST.detail.startswith('米哈游启动器已是最新'),
        '启动器「已是最新」文案正确',
    )


# ---------------------------------------------------------------- 匹配语义


def test_text_match() -> None:
    section('2. 按钮文字匹配语义（全等 vs 包含）')

    automation = LauncherAutomation('demo', ocr_func=lambda _img: [], logger=_quiet)

    ok, matched = automation.is_text_match('更新游戏', ['更新游戏'], include=False)
    check(ok and matched == '更新游戏', '全等匹配：完整相同即命中')

    ok, _ = automation.is_text_match('立即更新游戏', ['更新游戏'], include=False)
    check(not ok, '全等匹配：多字不命中（避免误点「立即更新游戏」）')

    ok, _ = automation.is_text_match('更新游戏 ', ['更新游戏'], include=False)
    check(not ok, '全等匹配：带空格不命中（不做自动去空格）')

    ok, matched = automation.is_text_match('立即更新游戏', ['更新游戏'], include=True)
    check(ok and matched == '更新游戏', '包含匹配：include=True 时子串命中')

    ok, _ = automation.is_text_match('开始游戏', ('更新游戏', '开始游戏'), include=False)
    check(ok, '元组目标：任意一个相等即命中')


def test_coordinate_mapping() -> None:
    section('3. 坐标换算（截图内坐标 → 屏幕坐标）')

    # 模拟：客户区在屏幕 (300, 200)，截图被缩放到 0.5
    shot = Shot(
        image=None,
        pos=(300, 200, 960, 540),
        scale=0.5,
        background=True,
    )
    automation = LauncherAutomation('demo', ocr_func=lambda _img: [], logger=_quiet)
    automation.screenshot = shot

    box = ((100, 50), (300, 50), (300, 90), (100, 90))
    top_left, bottom_right = automation.calculate_text_position(box)
    check(top_left == (300 + 200, 200 + 100), f'左上角换算正确，实得 {top_left}')
    check(bottom_right == (300 + 600, 200 + 180), f'右下角换算正确，实得 {bottom_right}')

    center = automation.calculate_click_position((top_left, bottom_right))
    check(center == (300 + 400, 200 + 140), f'点击点取元素中心，实得 {center}')

    # 缩放为 1 且偏移为 0 时应原样返回
    shot2 = Shot(image=None, pos=(0, 0, 1600, 900), scale=1.0, background=False)
    automation.screenshot = shot2
    tl2, br2 = automation.calculate_text_position(box)
    check(tl2 == (100, 50) and br2 == (300, 90), '缩放 1.0 时坐标不变')

    check(shot.to_screen(200, 100) == (700, 400), 'Shot.to_screen 换算正确')


def test_poll_texts_offline() -> None:
    section('4. 单次截图多目标判定（不重复 OCR）')

    lines = [
        OcrLine('更新游戏', 0.99, ((10, 10), (110, 10), (110, 40), (10, 40))),
        OcrLine('开始游戏', 0.98, ((10, 60), (110, 60), (110, 90), (10, 90))),
    ]
    calls = {'n': 0}

    def fake_ocr(_img) -> list[OcrLine]:
        calls['n'] += 1
        return lines

    automation = LauncherAutomation('demo', ocr_func=fake_ocr, logger=_quiet)
    automation.screenshot = Shot(image=None, pos=(0, 0, 800, 600), scale=1.0)

    # 直接复用一次 OCR 结果做多目标查找
    automation.perform_ocr()
    hits = {}
    for target in ('更新游戏', '开始游戏', '预下载'):
        tl, br = automation.find_text_in_last_result(target)
        if tl and br:
            hits[target] = (tl, br)

    check(calls['n'] == 1, f'一次截图只跑一次 OCR，实得 {calls["n"]} 次')
    check(set(hits) == {'更新游戏', '开始游戏'}, f'多目标命中正确，实得 {set(hits)}')
    check(
        automation.calculate_click_position(hits['更新游戏']) == (60, 25),
        '命中目标的点击点正确',
    )


# ---------------------------------------------------------------- 推送分组


class FakeConfig:
    def __init__(
        self,
        enabled: bool = True,
        key: str = 'global-key',
        targets: dict | None = None,
    ) -> None:
        self.wechat_enabled = enabled
        self.wechat_key = key
        self.wechat_webhook_url = ''
        self.notify_on_start = True
        self.notify_on_finish = True
        self.notify_on_error = True
        self.attach_screenshot = False
        self._targets = targets or {}

    def wechat_target(self, target: str):
        return self._targets.get(target, (False, '', ''))


class FakeBot:
    def __init__(self) -> None:
        self.sent: list[tuple] = []

    @property
    def configured(self) -> bool:
        return True

    def send(self, title: str, content: str = '', image=None) -> bool:
        self.sent.append((title, content, image))
        return True


def test_notify_routing() -> None:
    section('5. 按目标分发机器人（目标独立 > 全局默认）')

    cfg = FakeConfig(
        targets={
            'nap_cn': (True, 'nap-key', ''),
            'hkrpg_cn': (True, 'star-key', ''),
        }
    )
    notifier = TargetNotifier(cfg, _quiet)

    check(notifier.bot_for('nap_cn').key == 'nap-key', '绝区零使用独立 key')
    check(notifier.bot_for('hkrpg_cn').key == 'star-key', '星穹铁道使用独立 key')
    check(notifier.bot_for('hk4e_cn').key == 'global-key', '原神回退到全局默认 key')
    check(
        notifier.bot_for('launcher').key == 'global-key',
        '启动器回退到全局默认 key',
    )

    # 关闭总开关后不应有任何机器人
    off = TargetNotifier(FakeConfig(enabled=False), _quiet)
    check(off.bot_for('nap_cn') is None, '总开关关闭时不推送')

    # 只填了 key 但目标未启用 → 回退全局
    fallback_cfg = FakeConfig(targets={'nap_cn': (False, 'nap-key', '')})
    fallback = TargetNotifier(fallback_cfg, _quiet)
    check(
        fallback.bot_for('nap_cn').key == 'global-key',
        '目标 enabled=False 时不使用它，回退全局',
    )


def test_notify_gating() -> None:
    section('6. 推送开关与静默')

    cfg = FakeConfig(enabled=True, targets={'nap_cn': (True, 'k', '')})
    notifier = TargetNotifier(cfg, _quiet)

    bot = FakeBot()
    notifier._bots['nap_cn'] = bot

    check(notifier.notify('nap_cn', '开始下载', kind='start') is True, 'start 通知已发送')
    check(len(bot.sent) == 1, '记录到 1 条通知')

    cfg.notify_on_start = False
    notifier._bots['nap_cn'] = FakeBot()
    check(notifier.notify('nap_cn', '开始下载', kind='start') is False, 'start 关闭时不发送')
    check(len(notifier._bots['nap_cn'].sent) == 0, '未产生任何推送')

    cfg.notify_on_finish = False
    check(notifier.notify('nap_cn', '完成', kind='finish') is False, 'finish 关闭时不发送')

    # info 不受开关限制
    cfg.notify_on_start = False
    cfg.notify_on_finish = False
    cfg.notify_on_error = False
    notifier._bots['nap_cn'] = FakeBot()
    check(notifier.notify('nap_cn', '信息', kind='info') is True, 'info 不受开关限制')

    # attach_screenshot=False 时应把图片丢掉
    cfg.attach_screenshot = False
    cfg.notify_on_finish = True
    notifier._bots['nap_cn'] = FakeBot()
    notifier.notify('nap_cn', '完成', image=b'PNGDATA', kind='finish')
    check(
        notifier._bots['nap_cn'].sent[0][2] is None,
        'attach_screenshot=False 时不附带截图',
    )


# ---------------------------------------------------------------- 微信推送


def test_wechat_payload() -> None:
    section('7. 企业微信机器人报文')

    bot = WeChatWorkBot(key='abc123')
    check(bot.configured, 'key 模式下 configured=True')
    check(
        bot._url() == 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc123',
        'webhook URL 拼接正确',
    )
    check(not WeChatWorkBot().configured, '空配置时 configured=False')
    check(
        WeChatWorkBot(webhook_url='https://x/y?key=1')._url() == 'https://x/y?key=1',
        '完整 webhook_url 优先于 key',
    )


def test_wechat_image_compress() -> None:
    section('8. 企业微信图片体积压缩')

    from PIL import Image

    image = Image.new('RGB', (1600, 900), (240, 240, 240))
    buffer = io.BytesIO()
    image.save(buffer, format='PNG')
    png = buffer.getvalue()

    check(len(png) <= MAX_IMAGE_BYTES, f'测试图本身未超限（{len(png)} 字节）')
    check(compress_image(png) == png, '未超限时原样返回，不做无谓重编码')
    check(compress_image(b'') is None, '空数据返回 None')

    # 构造一张必然超限的随机噪声图
    import random

    noise = Image.new('RGB', (2400, 1400))
    noise.putdata(
        [
            (random.randint(0, 255), random.randint(0, 255), random.randint(0, 255))
            for _ in range(2400 * 1400)
        ]
    )
    buffer = io.BytesIO()
    noise.save(buffer, format='PNG')
    big = buffer.getvalue()
    compressed = compress_image(big)

    check(len(big) > MAX_IMAGE_BYTES, f'构造的超限图体积 {len(big)} 字节')
    check(compressed is not None, '超限图仍返回可用数据')
    check(
        compressed is not None and len(compressed) <= MAX_IMAGE_BYTES,
        f'压缩后满足企业微信 2MB 限制（{len(compressed) if compressed else 0} 字节）',
    )


# ---------------------------------------------------------------- OCR 适配


class _FakeMatchResult:
    def __init__(self, text: str, x: int, y: int, w: int, h: int, score: float) -> None:
        self.data = text
        self.x = x
        self.y = y
        self.w = w
        self.h = h
        self.confidence = score


class _FakeMatchResultList(list):
    pass


class _FakeOcr:
    def __init__(self) -> None:
        self.calls = 0

    def run_ocr(self, image, threshold=None):
        self.calls += 1
        return {
            '更新游戏': _FakeMatchResultList(
                [_FakeMatchResult('更新游戏', 100, 200, 120, 40, 0.987)]
            ),
            '开始游戏': _FakeMatchResultList(
                [_FakeMatchResult('开始游戏', 300, 400, 120, 40, 0.95)]
            ),
        }


class _FakeCtx:
    def __init__(self) -> None:
        self.ocr = _FakeOcr()


def test_ocr_adapter() -> None:
    section('9. OCR 适配（一条龙 run_ocr → OcrLine）')

    from PIL import Image

    ctx = _FakeCtx()
    ocr_func = build_ocr_func(ctx, _quiet)
    lines = ocr_func(Image.new('RGB', (800, 600)))

    check(len(lines) == 2, f'解析出 2 行文字，实得 {len(lines)}')
    check(all(isinstance(line, OcrLine) for line in lines), '每项都是 OcrLine')

    by_text = {line.text: line for line in lines}
    check('更新游戏' in by_text, '保留 OCR 原始文本')
    check(abs(by_text['更新游戏'].score - 0.987) < 1e-6, '保留置信度')

    box = by_text['更新游戏'].box
    check(box[0] == (100, 200), f'左上角由 x/y 得到，实得 {box[0]}')
    check(box[2] == (220, 240), f'右下角由 x+w / y+h 得到，实得 {box[2]}')

    # 适配后的坐标可直接交给 automation 换算
    automation = LauncherAutomation('demo', ocr_func=ocr_func, logger=_quiet)
    automation.screenshot = Shot(
        image=Image.new('RGB', (800, 600)), pos=(50, 60, 800, 600), scale=1.0
    )
    automation.perform_ocr()
    hit = automation.find_text_in_last_result('更新游戏')
    check(hit[0] is not None, '适配后的结果能在 automation 中命中')
    if hit[0] is not None:
        check(
            automation.calculate_click_position(hit) == (50 + 160, 60 + 220),
            f'命中点换算正确，实得 {automation.calculate_click_position(hit)}',
        )

    # 传进去的不是合法图片时，适配层应优雅返回空列表而不是抛异常
    check(build_ocr_func(ctx, _quiet)(None) == [], '非法图片返回空列表而不抛异常')


def test_consts_sanity() -> None:
    section('10. 常量自洽性')

    check(list(consts.GAMES) == ['nap_cn', 'hk4e_cn', 'hkrpg_cn'], '游戏顺序为 绝区零/原神/星穹铁道')
    check(consts.ALL_TARGETS[0] == 'launcher', '推送目标首个是启动器')
    check(len(consts.ALL_TARGETS) == 4, '共 4 个推送目标')
    check(set(consts.DEFAULT_BUTTONS) >= {'update_game', 'start_game', 'pre_download'}, '关键按钮齐全')
    check(
        set(consts.BUTTON_LABELS) == set(consts.DEFAULT_BUTTONS),
        '每个按钮都有中文说明',
    )
    check('开始游戏' in consts.UI_READY_TEXTS, '就绪判定包含「开始游戏」')
    check(
        all(meta['name'] and meta['full_name'] for meta in consts.GAMES.values()),
        '每个游戏都有名称',
    )


def main() -> int:
    print('米游启动器更新助手 —— 核心层测试（无需安装一条龙）')

    test_outcome_semantics()
    test_text_match()
    test_coordinate_mapping()
    test_poll_texts_offline()
    test_notify_routing()
    test_notify_gating()
    test_wechat_payload()
    test_wechat_image_compress()
    test_ocr_adapter()
    test_consts_sanity()

    print(f'\n{"=" * 62}\n测试结果\n{"=" * 62}')
    if _failures:
        print(f'{FAIL} 共 {len(_failures)} 项未通过：')
        for item in _failures:
            print(f'  · {item}')
        return 1
    print(f'{PASS} 全部用例通过')
    return 0


if __name__ == '__main__':
    sys.exit(main())
