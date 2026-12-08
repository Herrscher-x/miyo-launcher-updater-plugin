"""插件运行身份与常量。

运行时身份**只认这里的 APP_ID**（必须等于插件包目录名）；`plugin.json`
只提供展示元数据，客户端不用它判断身份。
"""

# 运行时身份
APP_ID = 'miyo_launcher_updater'
APP_NAME = '米游启动器更新助手'

# 是否默认进入「一条龙」列表。
# True = 会出现在一条龙列表里，用户可以把它加进自己的应用组，随日常自动执行。
DEFAULT_GROUP = True

# 默认组内的排序优先级（可选，必须是整数）。
#
# 一条龙的排序键是::
#
#     (priority is None, priority if priority is not None else 0, app_id)
#
# 也就是说：**设置了 PRIORITY 的应用排在没设置的之前，同组内数值越小越靠前**。
# 这里取 -1，保证本应用排在所有默认组应用之前——游戏更新必须在其它日常流程
# 动游戏之前先做完，否则游戏一开始运行，启动器就不再显示「更新游戏」按钮了。
PRIORITY = -1

# 本插件自带企业微信推送（且支持按游戏分群），不使用主程序的通知系统，
# 避免同一次运行推送两遍。
NEED_NOTIFY = False

# 可选：只能由代码固定入口调用，默认 False。
# 与 DEFAULT_GROUP 不能同时为 True，这里保持关闭。
INTERNAL_APP = False
