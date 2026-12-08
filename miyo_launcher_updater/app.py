"""米游启动器更新助手 —— 应用状态机。

状态图::

    开始 ──▶ 更新启动器 ──▶ 处理游戏 ──(下一个游戏)──┐
                              │  ▲                  │
                              │  └──────────────────┘
                              └──(全部完成)──▶ 结束

* **一次会话做两件事**：「处理游戏」在同一次启动器会话里先检测预下载、
  再检测更新游戏，因此全部更新只启动 ``1 + N`` 次启动器。
* **游戏会话之间不关闭启动器**，否则会中断已经开始的预下载；
  到「结束」节点才统一收尾。
* 需要等待的动作（下载中）用「`sleep_with_stop` + `round_wait`」实现轮询：
  这样既能及时响应停止请求，又不消耗 ``node_max_retry_times``。
* **无更新不打扰**：没有可更新的内容时只写日志，不推送微信。
"""

from __future__ import annotations

import functools
from typing import Optional

from one_dragon.base.operation.application_base import Application
from one_dragon.base.operation.operation_edge import node_from
from one_dragon.base.operation.operation_node import operation_node
from one_dragon.base.operation.operation_round_result import OperationRoundResult
from one_dragon.utils.log_utils import log

from . import const
from .app_config import MiYoLauncherUpdaterConfig
from .core import consts, win
from .core.consts import Action, LauncherUpdateOutcome, UpdateOutcome
from .core.flows import (
    GameUpdateFlow,
    LauncherSelfUpdateFlow,
    LauncherSession,
    PreDownloadFlow,
    sleep_with_stop,
)
from .core.notify import TargetNotifier
from .core.ocr_adapter import build_ocr_func

STATUS_NEXT_GAME = '下一个游戏'
STATUS_ALL_DONE = '全部完成'


def _guard_node(func):
    """把节点内的意外异常转成**带完整堆栈**的日志 + 明确的失败状态。

    框架本身会捕获节点异常并按 `round_retry` 处理，但那条路径打出来的
    信息往往只有一个「异常」二字，定位不到具体行。插件侧先接住异常，
    能保证日志里有中文说明和 traceback。

    装饰顺序必须写在 `@operation_node` **下方**（即先于它应用），
    这样 `operation_node_annotation` 最终被挂到 wrapper 上。
    """

    @functools.wraps(func)
    def wrapper(self, *args, **kwargs):
        try:
            return func(self, *args, **kwargs)
        except Exception as exc:
            log.error(f'节点「{func.__name__}」执行异常：{exc}', exc_info=True)
            return self.round_fail(f'节点异常：{exc}')

    return wrapper


class MiYoLauncherUpdaterApp(Application):
    """通过 OCR 识别并点击米哈游启动器界面，完成启动器与游戏的更新。"""

    def __init__(
        self,
        ctx,
        instance_idx: Optional[int] = None,
        group_id: str = 'one_dragon',
    ) -> None:
        Application.__init__(
            self,
            ctx=ctx,
            app_id=const.APP_ID,
            node_max_retry_times=3,
            op_name=const.APP_NAME,
            # 本应用只操作米哈游启动器窗口，不需要游戏窗口在场，
            # 也不能因此自动进入游戏，所以关掉游戏窗口检查节点。
            need_check_game_win=False,
        )
        self.ctx = ctx
        if instance_idx is None:
            instance_idx = getattr(ctx, 'current_instance_idx', 1)
        self.instance_idx: int = instance_idx
        self.group_id: str = group_id

        self.cfg = MiYoLauncherUpdaterConfig(instance_idx, group_id)
        self.notifier = TargetNotifier(self.cfg, log.info)

        self.session: Optional[LauncherSession] = None
        self._ocr_func = None
        self._results: list[dict] = []
        self._reset_all()

    # ------------------------------------------------------------------ 状态
    def _reset_all(self) -> None:
        self._action = Action(self.cfg.action)
        self._games = [] if self._action is Action.UPDATE_LAUNCHER else self.cfg.enabled_games

        self._want_launcher = self._action in (Action.UPDATE_ALL, Action.UPDATE_LAUNCHER)
        self._want_predownload = self._action in (Action.UPDATE_ALL, Action.PRE_DOWNLOAD)
        self._want_update = self._action in (Action.UPDATE_ALL, Action.UPDATE_GAME)

        self._results = []
        self._game_idx = 0
        self._keep_launcher_open = False

        self._session_ready = False
        self._session_game = None

        self._launcher_phase = 'init'
        self._launcher_outcome: Optional[LauncherUpdateOutcome] = None
        self._self_update_flow = None

        self._ocr_func = build_ocr_func(self.ctx, log.info)
        self._reset_game_state()

    def _reset_game_state(self) -> None:
        self._pre_outcome: Optional[UpdateOutcome] = None
        self._upd_outcome: Optional[UpdateOutcome] = None
        self._pre_done = not self._want_predownload
        self._upd_started = False
        self._upd_done = not self._want_update
        self._update_flow = None

    def _should_stop(self) -> bool:
        try:
            return bool(self.ctx.run_context.is_context_stop)
        except Exception:
            return False

    def _wait_round(self, status: str) -> OperationRoundResult:
        """等一个轮询周期：先做可中断的 sleep，再回到本节点继续。"""
        if not sleep_with_stop(self.cfg.poll_interval_s, self._should_stop):
            log.info('收到停止请求，结束等待')
            return self.round_fail('人工结束')
        return self.round_wait(status=status)

    # ------------------------------------------------------------------ 会话
    def _ensure_session(self, game: Optional[str], handle_self_update: bool = True) -> bool:
        """确保启动器已打开、窗口已就绪，且 automation 可用。"""
        if self._session_ready and self._session_game == game:
            return True

        try:
            if self.session is None:
                self.session = LauncherSession(
                    cfg=self.cfg,
                    log=log.info,
                    ocr_func=self._ocr_func,
                    should_stop=self._should_stop,
                )

            if not self.session.open(game):
                return False

            self.session.wait_ui_ready()

            if handle_self_update and self.session.auto is not None:
                # 游戏流程中若冒出启动器自身更新提示，沿用上游策略点「稍后」，不打断游戏更新
                LauncherSelfUpdateFlow(
                    cfg=self.cfg,
                    auto=self.session.auto,
                    log=log.info,
                    prefer_update=False,
                    should_stop=self._should_stop,
                ).start()
        except Exception as exc:
            log.error(f'打开启动器会话时出错：{exc}', exc_info=True)
            return False

        self._session_ready = True
        self._session_game = game
        return True

    def _close_session(self) -> None:
        if self.session is not None:
            self.session.close()
        self._session_ready = False
        self._session_game = None

    # ------------------------------------------------------------------ 记录
    def _record(
        self,
        title: str,
        outcome: Optional[UpdateOutcome],
        no_update: Optional[bool] = None,
        message: str = '',
    ) -> None:
        """记录一条结果。

        ``no_update`` 不传时**自动从 outcome 推导**：``UpdateOutcome.NO_UPDATE``
        表示「检查过了，没有可更新内容」，属于正常情况，不计为失败。
        """
        if outcome is None:
            success = False
            skipped = False
            if no_update is None:
                no_update = False
            if not message:
                message = '未执行'
        else:
            success = outcome.success
            skipped = outcome is UpdateOutcome.CANCELLED
            if no_update is None:
                no_update = outcome is UpdateOutcome.NO_UPDATE
            if not message:
                message = outcome.message(Action.UPDATE_GAME)

        self._results.append(
            {
                'title': title,
                'message': message,
                'success': success,
                'no_update': bool(no_update),
                'skipped': skipped,
            }
        )

    def _log_summary(self) -> None:
        log.info('-' * 24 + ' 执行汇总 ' + '-' * 24)
        if not self._results:
            log.info('  本轮没有任何动作')
            return
        for item in self._results:
            log.info(f'  {item["title"]}：{item["message"]}')

        ok = sum(1 for item in self._results if item['success'])
        no_update = sum(1 for item in self._results if item['no_update'])
        skipped = sum(1 for item in self._results if item['skipped'])
        failed = len(self._results) - ok - no_update - skipped

        parts = [f'成功 {ok} 项', f'未发现更新 {no_update} 项']
        if skipped:
            parts.append(f'已停止 {skipped} 项')
        if failed:
            parts.append(f'失败 {failed} 项')
        log.info('  ' + '，'.join(parts) + f'，合计 {len(self._results)} 项')

    # -------------------------------------------------------------- 节点：开始
    @operation_node(name='开始', is_start_node=True, screenshot_before_round=False)
    @_guard_node
    def start(self) -> OperationRoundResult:
        if self.cfg.ensure_defaults():
            log.info('首次运行：已写入默认配置，可据此填写企业微信 Webhook 等设置')

        self._reset_all()

        log.info('=' * 20 + f' {const.APP_NAME} ' + '=' * 20)
        log.info(f'运行模式：{self._action.label}')
        log.info(f'配置文件：{self.cfg.file_path}')
        log.info(f'启动器路径：{self.cfg.launcher_path or "(未找到)"}')

        if self._want_launcher:
            log.info('步骤 1：更新米哈游启动器自身')
        if self._games:
            names = '、'.join(consts.GAMES[game]['name'] for game in self._games)
            log.info(f'步骤 2：逐个处理游戏（{names}），每个游戏一次启动器会话')

            # 本应用已加入一条龙，可能在游戏正好运行时被调度。此时启动器一般不显示
            # 「更新游戏」按钮，会被判为「无需更新」——先提示一句，免得误以为插件没生效。
            running = [
                consts.GAMES[game]['name']
                for game in self._games
                if win.is_process_running(consts.GAMES[game]['process_name'])
            ]
            if running:
                log.warning(
                    f'检测到游戏进程正在运行（{"、".join(running)}）。'
                    '游戏运行期间启动器通常不显示「预下载」/「更新游戏」按钮，'
                    '本次可能判为「无需更新」；如需更新请先关闭游戏。'
                )

        if not self.cfg.launcher_path:
            return self.round_fail(
                '未找到米哈游启动器路径，请在插件设置里手动指定 launcher.exe'
            )

        if not self._want_launcher and not self._games:
            return self.round_fail('没有启用任何游戏，请在插件设置里勾选')

        return self.round_success()

    # ---------------------------------------------------------- 节点：更新启动器
    @node_from(from_name='开始')
    @operation_node(name='更新启动器', screenshot_before_round=False)
    @_guard_node
    def update_launcher(self) -> OperationRoundResult:
        if not self._want_launcher:
            return self.round_success()

        if self._launcher_phase == 'init':
            if not self._ensure_session(None, handle_self_update=False):
                self._launcher_outcome = LauncherUpdateOutcome.FAILED
                self._close_session()
                self._record('更新启动器', None, message='无法启动米哈游启动器')
                return self.round_fail('无法启动米哈游启动器')

            self._self_update_flow = LauncherSelfUpdateFlow(
                cfg=self.cfg,
                auto=self.session.auto,
                log=log.info,
                prefer_update=True,
                should_stop=self._should_stop,
            )
            outcome = self._self_update_flow.start()
            if outcome is None:
                self._launcher_phase = 'waiting'
                self.notifier.notify(
                    consts.TARGET_LAUNCHER,
                    '检测到米哈游启动器可更新，已开始下载',
                    kind='start',
                )
                return self._wait_round('等待启动器更新完成')
            self._launcher_outcome = outcome
            return self._finish_launcher_step()

        outcome = self._self_update_flow.poll()
        if outcome is None:
            return self._wait_round('等待启动器更新完成')
        self._launcher_outcome = outcome
        return self._finish_launcher_step()

    def _finish_launcher_step(self) -> OperationRoundResult:
        outcome = self._launcher_outcome
        detail = outcome.detail if outcome else '未执行'
        log.info(f'启动器自身更新结果：{detail}')

        # 更新启动器这一步结束后关闭启动器，让后面的游戏会话从干净状态开始
        self._close_session()

        if outcome is LauncherUpdateOutcome.UPDATED:
            self._record('更新启动器', UpdateOutcome.COMPLETED, message=detail)
            self.notifier.notify(
                consts.TARGET_LAUNCHER, f'米哈游启动器：{detail}', kind='finish'
            )
        elif outcome is LauncherUpdateOutcome.POSTPONED:
            self._record('更新启动器', UpdateOutcome.FAILED, message=detail)
            self.notifier.notify(
                consts.TARGET_LAUNCHER, f'米哈游启动器：{detail}', kind='finish'
            )
        elif outcome is LauncherUpdateOutcome.ALREADY_LATEST:
            # 无更新：只记日志，不推送
            self._record('更新启动器', UpdateOutcome.NO_UPDATE, no_update=True, message=detail)
        else:
            self._record('更新启动器', UpdateOutcome.FAILED, message=detail)
            self.notifier.notify(
                consts.TARGET_LAUNCHER,
                '米哈游启动器更新失败',
                '启动器自身更新超时或被中断',
                kind='error',
            )
            self._launcher_phase = 'done'
            return self.round_fail('启动器更新失败')

        self._launcher_phase = 'done'
        return self.round_success()

    # ------------------------------------------------------------ 节点：处理游戏
    @node_from(from_name='更新启动器')
    @node_from(from_name='处理游戏', status=STATUS_NEXT_GAME)
    @operation_node(name='处理游戏', screenshot_before_round=False)
    @_guard_node
    def handle_game(self) -> OperationRoundResult:
        if self._should_stop():
            log.info('收到停止请求，结束游戏处理')
            return self.round_fail('人工结束')
        if self._game_idx >= len(self._games):
            return self.round_success(status=STATUS_ALL_DONE)

        game = self._games[self._game_idx]
        game_name = consts.GAMES[game]['name']

        # --- 1) 建立/切换启动器会话 ---
        if not (self._session_ready and self._session_game == game):
            log.info(f'【{game_name}】打开启动器会话')
            if not self._ensure_session(game):
                # 会话没起来，本游戏的预下载/更新都没进行过，
                # 不写 outcome 以免被记成「预下载失败/更新失败」
                self._pre_outcome = None
                self._upd_outcome = None
                self._pre_done = True
                self._upd_done = True
                self._record(f'{game_name} 启动器', None, message='无法启动米哈游启动器')
                self.notifier.notify(
                    game, f'{game_name} 失败', '无法启动米哈游启动器', kind='error'
                )
                return self._next_game(game)
            self._reset_game_state()

        # --- 2) 预下载检测 ---
        if not self._pre_done:
            log.info(f'【{game_name}】检测预下载')
            self._pre_outcome = PreDownloadFlow(
                cfg=self.cfg,
                auto=self.session.auto,
                log=log.info,
                should_stop=self._should_stop,
            ).run()
            self._pre_done = True
            log.info(
                f'【{game_name}】预下载：'
                f'{self._pre_outcome.message(Action.PRE_DOWNLOAD)}'
            )
            if self._pre_outcome is UpdateOutcome.COMPLETED:
                # 预下载由启动器进程执行，关掉窗口会中断下载
                self._keep_launcher_open = True
                self.notifier.notify(
                    game, f'检测到{game_name}可预下载，已开始下载', kind='start'
                )
            elif self._pre_outcome is UpdateOutcome.CANCELLED:
                self._record(f'{game_name} 预下载', self._pre_outcome)
                return self.round_fail('人工结束')

        # --- 3) 更新游戏：点击 ---
        if not self._upd_done and not self._upd_started:
            log.info(f'【{game_name}】检测更新游戏')
            self._update_flow = GameUpdateFlow(
                cfg=self.cfg,
                auto=self.session.auto,
                log=log.info,
                should_stop=self._should_stop,
            )
            outcome = self._update_flow.start()
            if outcome is None:
                self._upd_started = True
                self.notifier.notify(
                    game,
                    f'检测到{game_name}可更新，已开始下载',
                    kind='start',
                    image=self.session.capture_png(),
                )
                return self._wait_round(f'等待{game_name}更新完成')
            self._upd_outcome = outcome
            self._upd_done = True
            log.info(
                f'【{game_name}】更新：'
                f'{outcome.message(Action.UPDATE_GAME, self.cfg.update_game_timeout_h)}'
            )

        # --- 4) 轮询等待下载完成 ---
        if self._upd_started and not self._upd_done:
            outcome = self._update_flow.poll()
            if outcome is None:
                return self._wait_round(f'等待{game_name}更新完成')
            self._upd_outcome = outcome
            self._upd_done = True
            log.info(
                f'【{game_name}】更新：'
                f'{outcome.message(Action.UPDATE_GAME, self.cfg.update_game_timeout_h)}'
            )

        return self._next_game(game)

    def _next_game(self, game: str) -> OperationRoundResult:
        self._finalize_game(game)
        self._game_idx += 1
        if self._game_idx >= len(self._games):
            return self.round_success(status=STATUS_ALL_DONE)
        return self.round_success(status=STATUS_NEXT_GAME)

    def _finalize_game(self, game: str) -> None:
        """记录本游戏结果并按「无更新不打扰」推送。"""
        game_name = consts.GAMES[game]['name']
        pre = self._pre_outcome
        upd = self._upd_outcome

        if self._want_predownload and pre is not None:
            self._record(
                f'{game_name} 预下载',
                pre,
                message=pre.message(Action.PRE_DOWNLOAD),
            )
            if pre is UpdateOutcome.FAILED:
                self.notifier.notify(
                    game,
                    f'{game_name} 预下载未开始',
                    '未找到「确认下载」按钮',
                    kind='error',
                )

        if self._want_update and upd is not None:
            self._record(
                f'{game_name} 更新游戏',
                upd,
                message=upd.message(Action.UPDATE_GAME, self.cfg.update_game_timeout_h),
            )
            if upd is UpdateOutcome.COMPLETED:
                image = self.session.capture_png() if self.session else None
                self.notifier.notify(
                    game, f'{game_name} 更新游戏 完成', kind='finish', image=image
                )
            elif upd is UpdateOutcome.TIMEOUT:
                self.notifier.notify(
                    game,
                    f'{game_name} 更新游戏 超时',
                    f'已等待 {self.cfg.update_game_timeout_h:.1f} 小时仍未完成',
                    kind='error',
                )

    # ------------------------------------------------------------ 节点：结束
    @node_from(from_name='处理游戏', status=STATUS_ALL_DONE)
    @operation_node(name='结束', screenshot_before_round=False)
    @_guard_node
    def finish(self) -> OperationRoundResult:
        if self._keep_launcher_open:
            log.info('已有预下载在后台进行，保持启动器运行以免中断下载')
            self._session_ready = False
            self._session_game = None
        else:
            self._close_session()

        self._log_summary()

        if self._should_stop():
            return self.round_fail('人工结束')

        # 「没找到可更新的内容」不是失败：只有真正出错/超时才算失败
        failed = [
            item
            for item in self._results
            if not item['success'] and not item['no_update'] and not item['skipped']
        ]
        if failed:
            return self.round_fail(f'{len(failed)} 项未成功，详见日志')

        if not any(item['success'] for item in self._results):
            return self.round_success('未发现需要更新或下载的内容')
        return self.round_success()
