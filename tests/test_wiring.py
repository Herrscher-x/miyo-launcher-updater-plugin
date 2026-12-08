"""用最小化的 ``one_dragon`` 桩导入插件，校验状态机连线与配置逻辑。

本机没有安装一条龙，但插件里 `app.py` / `app_config.py` / `factory.py`
依赖 ``one_dragon``。这里按官方源码里的真实签名造一份**仅够导入与检查**的桩，
于是可以离线验证：

* 插件能否被正常导入（导入期报错会直接暴露）
* 状态机恰好一个起始节点、节点名唯一、边的来源都存在
* 「处理游戏」的自环边与「全部完成」出口都在
* 从「开始」能走到「结束」
* 配置类的读写、默认值、按钮覆盖、按目标解析机器人是否正确
* 工厂实现了 ``create_application`` / ``create_config`` / ``create_run_record``

运行::

    python tests/test_wiring.py
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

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


# --------------------------------------------------------------- one_dragon 桩


def _install_stubs() -> None:
    """把 one_dragon 的最小桩装进 sys.modules。"""

    def module(name: str) -> types.ModuleType:
        mod = types.ModuleType(name)
        sys.modules[name] = mod
        return mod

    for name in (
        'one_dragon',
        'one_dragon.base',
        'one_dragon.base.operation',
        'one_dragon.base.operation.application',
        'one_dragon.utils',
    ):
        module(name)

    # ---- 日志 ----
    log_mod = module('one_dragon.utils.log_utils')

    class _Log:
        records: list[tuple[str, str]] = []

        def _log(self, level: str, msg, *args, **kwargs) -> None:
            try:
                text = msg % args if args else str(msg)
            except Exception:
                text = str(msg)
            _Log.records.append((level, text))

        def info(self, msg, *args, **kwargs):
            self._log('info', msg, *args, **kwargs)

        def warning(self, msg, *args, **kwargs):
            self._log('warning', msg, *args, **kwargs)

        def error(self, msg, *args, **kwargs):
            self._log('error', msg, *args, **kwargs)

        def debug(self, msg, *args, **kwargs):
            self._log('debug', msg, *args, **kwargs)

    log_mod.log = _Log()

    # ---- 单轮结果 ----
    result_mod = module('one_dragon.base.operation.operation_round_result')

    class OperationRoundResult:
        def __init__(self, result, status=None, data=None):
            self.result = result
            self.status = status
            self.data = data

    result_mod.OperationRoundResult = OperationRoundResult

    # ---- 节点装饰器 ----
    node_mod = module('one_dragon.base.operation.operation_node')

    class OperationNode:
        def __init__(
            self,
            cn,
            op_method=None,
            is_start_node=False,
            node_max_retry_times=3,
            screenshot_before_round=True,
            mute=False,
            save_status=False,
            **_kwargs,
        ):
            self.cn = cn
            self.op_method = op_method
            self.is_start_node = is_start_node
            self.node_max_retry_times = node_max_retry_times
            self.screenshot_before_round = screenshot_before_round
            self.mute = mute
            self.save_status = save_status

    def operation_node(
        name,
        retry_on_op_fail=False,
        wait_after_op=None,
        timeout_seconds=None,
        is_start_node=False,
        node_max_retry_times=3,
        mute=False,
        screenshot_before_round=True,
        save_status=False,
    ):
        def decorator(func):
            node = OperationNode(
                cn=name,
                op_method=func,
                is_start_node=is_start_node,
                node_max_retry_times=node_max_retry_times,
                mute=mute,
                screenshot_before_round=screenshot_before_round,
                save_status=save_status,
            )
            setattr(func, 'operation_node_annotation', node)
            return func

        return decorator

    node_mod.OperationNode = OperationNode
    node_mod.operation_node = operation_node

    # ---- 边装饰器 ----
    edge_mod = module('one_dragon.base.operation.operation_edge')

    class OperationEdge:
        def __init__(self, from_name, success=True, status=None):
            self.from_name = from_name
            self.success = success
            self.status = status
            self.ignore_status = status is None

    def node_from(from_name, success=True, status=None, ignore_status=True):
        def decorator(func):
            edges = list(getattr(func, 'operation_edges', []))
            edges.append(OperationEdge(from_name, success, status))
            setattr(func, 'operation_edges', edges)
            return func

        return decorator

    edge_mod.OperationEdge = OperationEdge
    edge_mod.node_from = node_from

    # ---- ApplicationConfig ----
    config_mod = module(
        'one_dragon.base.operation.application.application_config'
    )

    class ApplicationConfig:
        """内存版配置，接口与官方 YamlOperator 对齐。

        ``file_path`` 故意留空：这样 ``ensure_defaults()`` 不会去建目录，
        测试全程不触碰文件系统（本机 tempfile 会回退到工作目录）。
        """

        def __init__(self, app_id, instance_idx, group_id):
            self.app_id = app_id
            self.instance_idx = instance_idx
            self.group_id = group_id
            self.data: dict = {}
            self.file_path = ''
            self.saved = 0

        def get(self, prop, value=None):
            return self.data.get(prop, value)

        def update(self, key, value, save=True):
            self.data[key] = value
            if save:
                self.saved += 1

        def save(self):
            self.saved += 1
            return True

    config_mod.ApplicationConfig = ApplicationConfig

    # ---- Application ----
    app_mod = module('one_dragon.base.operation.application_base')

    class Application:
        def __init__(
            self,
            ctx,
            app_id,
            node_max_retry_times=1,
            op_name=None,
            timeout_seconds=-1,
            op_callback=None,
            need_check_game_win=True,
            op_to_enter_game=None,
            run_record=None,
            use_factory_run_record=True,
        ):
            self.ctx = ctx
            self.app_id = app_id
            self.need_check_game_win = need_check_game_win
            self.op_name = op_name

        def round_success(self, status=None, data=None, wait=None, wait_round_time=None):
            return OperationRoundResult(1, status, data)

        def round_fail(self, status=None, data=None, wait=None, wait_round_time=None):
            return OperationRoundResult(-1, status, data)

        def round_retry(self, status=None, data=None, wait=None, wait_round_time=None):
            return OperationRoundResult(0, status, data)

        def round_wait(self, status=None, data=None, wait=None, wait_round_time=None):
            return OperationRoundResult(2, status, data)

    app_mod.Application = Application

    # ---- AppRunRecord ----
    record_mod = module('one_dragon.base.operation.application_run_record')

    class AppRunRecord:
        STATUS_WAIT = 0
        STATUS_SUCCESS = 1
        STATUS_FAIL = 2
        STATUS_RUNNING = 3

        def __init__(self, app_id, instance_idx=None, game_refresh_hour_offset=0):
            self.app_id = app_id
            self.instance_idx = instance_idx
            self.game_refresh_hour_offset = game_refresh_hour_offset

    record_mod.AppRunRecord = AppRunRecord

    # ---- ApplicationFactory ----
    factory_mod = module(
        'one_dragon.base.operation.application.application_factory'
    )

    class ApplicationFactory:
        def __init__(self, app_const):
            self.app_id = app_const.APP_ID
            self.app_name = app_const.APP_NAME
            self.default_group = app_const.DEFAULT_GROUP
            self.need_notify = app_const.NEED_NOTIFY
            self.internal_app = getattr(app_const, 'INTERNAL_APP', False)
            if self.default_group and self.internal_app:
                raise ValueError('DEFAULT_GROUP 与 INTERNAL_APP 不能同时为 True')

        def create_application(self, instance_idx, group_id):
            raise Exception('未提供应用创建方法')

        def create_config(self, instance_idx, group_id):
            raise Exception('未提供应用配置创建方法')

    factory_mod.ApplicationFactory = ApplicationFactory


def _load_plugin():
    _install_stubs()
    import miyo_launcher_updater.app as app_module
    import miyo_launcher_updater.app_config as config_module
    import miyo_launcher_updater.factory as factory_module

    return app_module, config_module, factory_module


# --------------------------------------------------------------- 状态机检查


def _collect_graph(app_cls) -> tuple[dict, list]:
    nodes: dict[str, object] = {}
    edges: list[tuple[str, str, object]] = []
    for attr_name, attr in vars(app_cls).items():
        node = getattr(attr, 'operation_node_annotation', None)
        if node is None:
            continue
        nodes[node.cn] = node
        for edge in getattr(attr, 'operation_edges', []):
            edges.append((edge.from_name, node.cn, edge.status))
    return nodes, edges


def test_import() -> tuple:
    section('1. 插件能否被导入（导入期报错会直接暴露）')
    try:
        modules = _load_plugin()
        check(True, 'app / app_config / factory 三个模块导入成功')
        return modules
    except Exception as exc:
        check(False, f'导入失败：{type(exc).__name__}: {exc}')
        import traceback

        traceback.print_exc()
        return None, None, None


def test_graph(app_module) -> None:
    section('2. 状态机连线')

    app_cls = app_module.MiYoLauncherUpdaterApp
    nodes, edges = _collect_graph(app_cls)

    print(f'      节点：{list(nodes)}')
    print('      边：')
    for src, dst, status in edges:
        print(f'        {src} → {dst}' + (f'  [{status}]' if status else '  [任意成功]'))

    check(len(nodes) == 4, f'共 4 个节点，实得 {len(nodes)}')

    starts = [name for name, node in nodes.items() if node.is_start_node]
    check(starts == ['开始'], f'恰好一个起始节点且为「开始」，实得 {starts}')

    check('开始' in nodes and '更新启动器' in nodes, '起点与「更新启动器」存在')
    check('处理游戏' in nodes and '结束' in nodes, '「处理游戏」与「结束」存在')

    missing = [src for src, _dst, _s in edges if src not in nodes]
    check(not missing, f'所有边的来源节点都存在，缺失：{missing}')

    # 自环 + 完成出口
    self_loop = [e for e in edges if e[0] == '处理游戏' and e[1] == '处理游戏']
    check(len(self_loop) == 1, f'「处理游戏」恰好一条自环边，实得 {len(self_loop)}')
    check(
        self_loop and self_loop[0][2] == '下一个游戏',
        f'自环边按 status 分流（下一个游戏），实得 {self_loop[0][2] if self_loop else None}',
    )

    done_edges = [e for e in edges if e[0] == '处理游戏' and e[1] == '结束']
    check(
        done_edges and done_edges[0][2] == '全部完成',
        f'「全部完成」指向结束节点，实得 {done_edges}',
    )

    # 所有节点都不在每轮前截游戏窗口的图
    screenshot_nodes = [n for n, node in nodes.items() if node.screenshot_before_round]
    check(
        not screenshot_nodes,
        f'所有节点均已关闭 screenshot_before_round（不依赖游戏窗口），违规：{screenshot_nodes}',
    )

    # 可达性：开始 → 结束
    adjacency: dict[str, set[str]] = {}
    for src, dst, _status in edges:
        adjacency.setdefault(src, set()).add(dst)
    seen = {'开始'}
    stack = ['开始']
    while stack:
        current = stack.pop()
        for nxt in adjacency.get(current, ()):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    check('结束' in seen, f'从「开始」可达「结束」，可达集合 {sorted(seen)}')


def test_app_init(app_module) -> None:
    section('3. 应用构造（用桩 ctx / 桩 run_context）')

    class _Cfg:
        action = 'update_all'
        enabled_games = ['nap_cn', 'hk4e_cn', 'hkrpg_cn']
        launcher_path = 'C:/x/launcher.exe'
        launcher_title = '米哈游启动器'
        launcher_process = 'HYP'
        update_game_timeout_h = 12.0
        launcher_update_timeout_min = 60.0
        poll_interval_s = 60.0
        ready_delay = 1.0
        switch_delay = 3.0
        background_screenshot = True
        wechat_enabled = False
        wechat_key = ''
        wechat_webhook_url = ''
        notify_on_start = True
        notify_on_finish = True
        notify_on_error = True
        attach_screenshot = True
        file_path = 'config/01/one_dragon/miyo_launcher_updater.yml'

        def button(self, key):
            from miyo_launcher_updater.core import consts

            return consts.DEFAULT_BUTTONS.get(key, '')

        def wechat_target(self, target):
            return False, '', ''

    class _RunContext:
        is_context_stop = False

    class _Ctx:
        ocr = None
        current_instance_idx = 1
        run_context = _RunContext()

    try:
        app = app_module.MiYoLauncherUpdaterApp(_Ctx(), 1, 'one_dragon')
        check(True, '应用构造成功')
        check(app.need_check_game_win is False, 'need_check_game_win=False（不要求游戏窗口）')
        check(app.app_id == 'miyo_launcher_updater', 'app_id 与常量一致')
        check(app._want_launcher and app._want_predownload and app._want_update, '全部更新三个环节都启用')
        check(len(app._games) == 3, f'目标游戏 3 个，实得 {len(app._games)}')
        check(app._should_stop() is False, '_should_stop 在无停止信号时为 False')

        # 运行结果判定：没得更新 / 已停止都不算失败（只有真正出错才算）
        outcome = app_module.UpdateOutcome
        app._results = []
        app._record('无更新', outcome.NO_UPDATE)
        app._record('成功', outcome.COMPLETED)
        app._record('已停止', outcome.CANCELLED)
        failed = [
            i for i in app._results
            if not i['success'] and not i['no_update'] and not i['skipped']
        ]
        check(not failed, '「未发现更新」「已停止」「成功」都不计为失败')
        check(
            not any(i['success'] for i in app._results[:1]),
            'NO_UPDATE 项的 success 为 False（只是不计为失败）',
        )
        check(app._results[0]['no_update'] is True, 'NO_UPDATE 自动标记 no_update')
        check(app._results[2]['skipped'] is True, 'CANCELLED 自动标记 skipped')

        app._results = []
        app._record('超时', outcome.TIMEOUT)
        app._record('失败', outcome.FAILED)
        failed = [
            i for i in app._results
            if not i['success'] and not i['no_update'] and not i['skipped']
        ]
        check(len(failed) == 2, f'超时与失败仍计为失败，实得 {len(failed)} 项')
    except Exception as exc:
        check(False, f'应用构造失败：{type(exc).__name__}: {exc}')
        import traceback

        traceback.print_exc()


def test_config(config_module) -> None:
    section('4. 配置类的读写与默认值')

    cfg_cls = config_module.MiYoLauncherUpdaterConfig

    # 避开真实启动器探测：给一个确实存在的路径
    cfg = cfg_cls(1, 'one_dragon')
    cfg.update('launcher_path', __file__)
    check(cfg.launcher_path == __file__, 'launcher_path 有值时直接使用')

    check(cfg.action == 'update_all', '默认 action = update_all')
    check(len(cfg.enabled_games) == 3, '默认启用三个游戏')
    check(
        cfg.enabled_games == ['nap_cn', 'hk4e_cn', 'hkrpg_cn'],
        f'游戏顺序为 绝区零/原神/星穹铁道，实得 {cfg.enabled_games}',
    )

    cfg.update('enabled_games', ['hkrpg_cn'])
    check(cfg.enabled_games == ['hkrpg_cn'], 'enabled_games 只保留选定项')

    cfg.update('enabled_games', [])
    check(cfg.enabled_games == [], '显式空列表保持为空（设置页关掉所有游戏要生效）')

    cfg.update('enabled_games', ['nap_cn', 'hk4e_cn'])
    check(cfg.enabled_games == ['nap_cn', 'hk4e_cn'], '多选按固定顺序返回')

    # 逐个游戏的布尔属性
    cfg.update('enabled_games', ['nap_cn', 'hk4e_cn', 'hkrpg_cn'])
    check(cfg.game_nap_cn is True and cfg.game_hkrpg_cn is True, '游戏开关初始为全开')
    cfg.game_hkrpg_cn = False
    check(cfg.enabled_games == ['nap_cn', 'hk4e_cn'], f'关掉星穹铁道生效，实得 {cfg.enabled_games}')
    cfg.game_hkrpg_cn = True
    check(
        cfg.enabled_games == ['nap_cn', 'hk4e_cn', 'hkrpg_cn'],
        f'重新打开后按固定顺序归位，实得 {cfg.enabled_games}',
    )

    check(cfg.update_game_timeout_h == 12.0, '默认更新超时 12 小时')
    cfg.update('update_game_timeout_h', 0)
    check(cfg.update_game_timeout_h >= 0.1, '超时下限被夹到 0.1 小时')

    cfg.update('poll_interval_s', 1)
    check(cfg.poll_interval_s >= 5.0, '轮询间隔下限 5 秒')

    # 按钮覆盖
    check(cfg.button('update_game') == '更新游戏', '默认按钮文字正确')
    cfg.set_button('update_game', '立即更新游戏')
    check(cfg.button('update_game') == '立即更新游戏', '按钮文字可被覆盖')
    cfg.set_button('update_game', '')
    check(cfg.button('update_game') == '更新游戏', '清空覆盖后回退默认值')

    # 扁平属性（供设置界面 get_prop_adapter 绑定）
    check(cfg.button_update_game == '更新游戏', '扁平按钮属性可读')
    cfg.button_update_game = '立即更新游戏'
    check(cfg.button('update_game') == '立即更新游戏', '扁平按钮属性可写')
    cfg.button_update_game = ''
    check(cfg.button('update_game') == '更新游戏', '扁平按钮属性清空后回退默认')

    check(cfg.wechat_target_key_nap_cn == '', '目标 key 属性初始为空')

    # 分目标机器人
    check(cfg.wechat_target('nap_cn') == (False, '', ''), '未配置的目标返回未启用')
    cfg.set_wechat_target('nap_cn', True, 'nap-key')
    check(cfg.wechat_target('nap_cn') == (True, 'nap-key', ''), '目标机器人可写入')
    cfg.set_wechat_target('hk4e_cn', True, '', 'https://example.com/hook')
    enabled, key, url = cfg.wechat_target('hk4e_cn')
    check(enabled and key == '' and url == 'https://example.com/hook', '完整 webhook 可写入')

    # 目标机器人也可以用扁平属性读写（设置界面绑定用）
    cfg.wechat_target_key_hkrpg_cn = 'star-key'
    cfg.wechat_target_enabled_hkrpg_cn = True
    check(
        cfg.wechat_target('hkrpg_cn') == (True, 'star-key', ''),
        '目标 key 扁平属性与整体读法一致',
    )
    cfg.wechat_target_url_launcher = 'https://x'
    check(cfg.wechat_target('launcher')[2] == 'https://x', '目标 webhook 扁平属性可写')
    check(cfg.wechat_target_enabled_launcher is False, '目标 enabled 扁平属性与整体读法一致')

    check(cfg.wechat_enabled is False, '推送默认关闭')
    cfg.wechat_enabled = True
    check(cfg.wechat_enabled is True, '推送开关可写')

    # ensure_defaults 会把缺省键补齐
    fresh = cfg_cls(2, 'one_dragon')
    wrote = fresh.ensure_defaults()
    check(wrote, 'ensure_defaults 首次写入默认值')
    for key in (
        'action',
        'enabled_games',
        'launcher_path',
        'wechat_enabled',
        'wechat_target_enabled_nap_cn',
        'notify_on_finish',
    ):
        check(key in fresh.data, f'默认值包含 {key}')
    check(
        'wechat_target_enabled_nap_cn' in fresh.data,
        '默认值包含分目标机器人开关',
    )
    check(
        'button_update_game' in fresh.data,
        '默认值包含按钮文字',
    )
    check(
        fresh.data.get('button_update_game') == '更新游戏',
        '按钮文字默认值落盘正确',
    )
    check(not fresh.ensure_defaults(), '第二次调用不再重复写入')


def _probe_value(prop: str, current):
    """为某个配置属性造一个「不同类型/不同值」的探测值。"""
    if prop == 'launcher_path':
        # 必须用真实存在的路径，否则属性会自动探测并覆盖它
        return __file__
    if prop == 'action':
        return 'pre_download'
    if prop == 'enabled_games':
        return ['hk4e_cn']
    if isinstance(current, bool):
        return not current
    if isinstance(current, float):
        return current + 1.5
    if isinstance(current, int):
        return current + 1
    if isinstance(current, list):
        return ['nap_cn']
    text = str(current)
    return f'{text}-X' if text else 'X'


def test_bindable_props(config_module) -> None:
    section('6. 设置界面绑定不变式（getattr 读 / update 写 必须一致）')

    cfg_cls = config_module.MiYoLauncherUpdaterConfig
    props = config_module.BINDABLE_PROPS

    print(f'      待验证属性 {len(props)} 项')
    check(len(props) == len(set(props)), '属性名无重复')

    cfg = cfg_cls(1, 'one_dragon')
    cfg.update('launcher_path', __file__)

    # 属性必须真实存在，否则 YamlConfigAdapter.get_value 的 getattr 会抛异常
    missing = [p for p in props if not hasattr(type(cfg), p)]
    check(not missing, f'所有属性在配置类上都存在，缺失：{missing}')

    failures: list[str] = []
    for prop in props:
        try:
            current = getattr(cfg, prop)
        except Exception as exc:
            failures.append(f'{prop} 读取异常：{exc}')
            continue

        new_value = _probe_value(prop, current)
        # 模拟 YamlConfigAdapter.set_value：走 config.update(字段名, 值)
        cfg.update(prop, new_value)
        try:
            got = getattr(cfg, prop)
        except Exception as exc:
            failures.append(f'{prop} 回读异常：{exc}')
            continue

        if got != new_value:
            failures.append(f'{prop}: 写入 {new_value!r} 却读到 {got!r}')

    check(not failures, f'每个属性都能写入后原样读回（失败 {len(failures)} 项）')
    for item in failures:
        print(f'        · {item}')

    # 再验一次「通过 property setter 写」与「通过 update 写」结果一致
    cfg.update('wechat_key', 'via-update')
    cfg.wechat_key = 'via-property'
    check(cfg.wechat_key == 'via-property', 'property setter 与 update 写同一存储键')
    cfg.update('wechat_key', 'via-update')
    check(cfg.wechat_key == 'via-update', 'update 写与 property getter 读同一存储键')


def test_priority_first(factory_module) -> None:
    section('4b. 一条龙默认顺序（PRIORITY 应排在最前）')

    from miyo_launcher_updater import const

    check(
        isinstance(const.PRIORITY, int) and not isinstance(const.PRIORITY, bool),
        f'PRIORITY 是整数，实得 {const.PRIORITY!r}',
    )

    # 复刻一条龙 application_factory_manager 的排序键
    def sort_key(app_id: str, priority):
        return (priority is None, priority if priority is not None else 0, app_id)

    class _Fake:
        def __init__(self, app_id: str, priority) -> None:
            self.app_id = app_id
            self.priority = priority

    samples = [
        _Fake('aaa_no_priority', None),
        _Fake('zzz_zero', 0),
        _Fake('mmm_one', 1),
        _Fake(const.APP_ID, const.PRIORITY),
    ]
    ordered = [f.app_id for f in sorted(samples, key=lambda f: sort_key(f.app_id, f.priority))]
    print(f'      排序结果：{ordered}')
    check(
        ordered[0] == const.APP_ID,
        f'排在未设置 PRIORITY 与 PRIORITY=0/1 的应用之前，实得首位 {ordered[0]}',
    )
    check(
        sort_key(const.APP_ID, const.PRIORITY) < sort_key('anything', None),
        '排序键小于「未设置 PRIORITY」的应用',
    )


def test_factory(factory_module) -> None:
    section('5. 工厂实现')

    factory_cls = factory_module.MiYoLauncherUpdaterFactory

    class _GameAccount:
        game_refresh_hour_offset = 4

    class _Ctx:
        game_account_config = _GameAccount()
        current_instance_idx = 1
        ocr = None

        class run_context:
            is_context_stop = False

    try:
        factory = factory_cls(_Ctx())
        check(factory.app_id == 'miyo_launcher_updater', '工厂读到 APP_ID')
        check(factory.default_group is True, 'DEFAULT_GROUP=True（会出现在一条龙列表）')
        check(
            getattr(factory, 'internal_app', False) is False,
            'INTERNAL_APP=False（可与 DEFAULT_GROUP 共存）',
        )
        check(factory.need_notify is False, 'NEED_NOTIFY=False（自带推送）')

        for name in ('create_application', 'create_config', 'create_run_record'):
            check(callable(getattr(factory_cls, name, None)), f'实现了 {name}')

        record = factory.create_run_record(1)
        check(record is not None, 'create_run_record 返回了运行记录')
        check(record.app_id == 'miyo_launcher_updater', '运行记录 app_id 一致')
        check(record.game_refresh_hour_offset == 4, '运行记录带上区服刷新偏移')

        cfg = factory.create_config(1, 'one_dragon')
        check(cfg.__class__.__name__ == 'MiYoLauncherUpdaterConfig', 'create_config 返回插件配置类')
    except Exception as exc:
        check(False, f'工厂检查失败：{type(exc).__name__}: {exc}')
        import traceback

        traceback.print_exc()


def main() -> int:
    print('米游启动器更新助手 —— 连线与配置测试（用 one_dragon 桩）')

    modules = test_import()
    if modules[0] is None:
        print(f'\n{FAIL} 导入失败，后续检查跳过')
        return 1

    app_module, config_module, factory_module = modules

    test_graph(app_module)
    test_app_init(app_module)
    test_config(config_module)
    test_bindable_props(config_module)
    test_priority_first(factory_module)
    test_factory(factory_module)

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
