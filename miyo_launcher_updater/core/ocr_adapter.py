"""把一条龙的 OCR 适配成插件内使用的函数。

一条龙的 OCR（``ctx.ocr``，``OnnxOcrMatcher``）要求输入 **numpy RGB 数组**，
不是 PIL.Image；返回的坐标是**相对传入图片左上角**的像素坐标，
正好与本插件截图层的约定一致。

使用 ``run_ocr``（而不是 ``ocr``）：前者内部有模型懒加载
（``if self._model is None and not self.init_model()``），后者没有，
在模型尚未加载时会抛 ``AttributeError``。

注意：游戏窗口截图（``ctx.controller.screenshot()``）带 UID 涂黑、
并且被缩放到 1920×1080 的游戏坐标系，**不适合**用来识别启动器窗口，
所以本插件自己截启动器窗口，只借用一条龙的 OCR 引擎。
"""

from __future__ import annotations

from typing import Callable

from .automation import OcrFunc, OcrLine


def build_ocr_func(ctx, log: Callable[[str], None]) -> OcrFunc:
    """基于 ``ctx.ocr`` 构造插件用的 OCR 函数。

    Args:
        ctx: 一条龙的 ``ZContext``。
        log: 日志回调。

    Returns:
        ``callable(PIL.Image) -> list[OcrLine]``
    """

    _warned = {'no_ocr': False}

    def _ocr(image) -> list[OcrLine]:
        import numpy as np

        ocr = getattr(ctx, 'ocr', None)
        if ocr is None:
            if not _warned['no_ocr']:
                _warned['no_ocr'] = True
                log('一条龙的 OCR 尚未初始化（ctx.ocr 为 None），无法识别按钮文字')
            return []

        try:
            # PIL 是 RGB；一条龙整条 OCR 链路也按 RGB 处理，无需转换通道顺序
            arr = np.asarray(image.convert('RGB'))
        except Exception as exc:
            log(f'截图转数组失败：{exc}')
            return []

        try:
            result_map = ocr.run_ocr(arr)
        except Exception as exc:
            log(f'OCR 识别失败：{exc}')
            return []

        lines: list[OcrLine] = []
        if not result_map:
            return lines

        for text, match_result_list in result_map.items():
            # MatchResultList 的 __iter__ 遍历 arr（同一文本可能出现多次）
            for item in match_result_list:
                x = int(item.x)
                y = int(item.y)
                w = int(item.w)
                h = int(item.h)
                lines.append(
                    OcrLine(
                        text=text,
                        score=float(item.confidence),
                        box=((x, y), (x + w, y), (x + w, y + h), (x, y + h)),
                    )
                )
        return lines

    return _ocr
