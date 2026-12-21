"""集中常量：可下发字段白名单、禁用字段、字段元数据。

字段结构以设备端 `StoreConfig.kt` 的默认值与 `saveConfigImpl` 的校验规则为准。
"""
import os

APP_NAME = "题了个题管理中心"
VERSION = "0.8.0"

PORT = int(os.environ.get("PORT", "8098"))
DEVICE_PORT = 8099
DISCOVERY_PORT = 18099

DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(os.getcwd(), "data")
DB_PATH = os.path.join(DATA_DIR, "hub.db")
KEY_PATH = os.path.join(DATA_DIR, "secret.key")

BANK_DIR = os.path.join(DATA_DIR, "bank")
BANK_JSON = os.path.join(BANK_DIR, "questions.json")

# 家长管理界面（StudyOnTV parent-ui 的构建产物）不进仓库也不随包发，
# 首次使用时由用户上传自己的 StudyOnTV APK 解出来放这里（/api/admin/import）。
ADMIN_DIR = os.path.join(DATA_DIR, "admin")
# 上一版界面（回退用）+ 版本状态（当前/上一版/最新/忽略）
ADMIN_PREV_DIR = os.path.join(DATA_DIR, "admin.prev")
ADMIN_STATE = os.path.join(DATA_DIR, "admin_state.json")
BACKUP_DIR = os.path.join(DATA_DIR, "backup")
BANK_SOURCE_NAME = "NAS 总题库"
BANK_MAX_ITEMS = 50000
BANK_MAX_BYTES = 4_000_000          # 设备端读远程题库的硬上限
BANK_KEEP_BACKUPS = 7

DISCOVER_MAGIC = "SOTV_DISCOVER_V1"
PEER_MAGIC = "SOTV_PEER_V1"

SCAN_TIMEOUT = 0.35
SCAN_CONCURRENCY = 128
SCAN_BUDGET = 8.0
UDP_WAIT = 0.9
HTTP_TIMEOUT = 10.0
HTTP_CONNECT_TIMEOUT = 5.0

SUBNET = (os.environ.get("SUBNET") or "").strip()

SESSION_REFRESH_AHEAD = 86400      # 会话提前 1 天续期
APPLY_CONCURRENCY = 8
MIN_APPLY_INTERVAL = 30            # 同一设备两次下发最小间隔（秒）

# ---------------------------------------------------------------------------
# 分组
# ---------------------------------------------------------------------------
GROUPS = [
    ("quota", "额度与节奏"),
    ("round", "轮次与判分"),
    ("schedule", "可用时段"),
    ("switch", "监督开关"),
    ("algo", "出题算法"),
    ("scope", "出题范围"),
    ("copy", "提示语"),
    ("content", "学习内容"),
]

TIMEZONES = [
    "", "UTC",
    "Asia/Shanghai", "Asia/Hong_Kong", "Asia/Taipei", "Asia/Tokyo", "Asia/Seoul",
    "Asia/Singapore", "Asia/Dubai",
    "Europe/London", "Europe/Paris", "Europe/Berlin", "Europe/Moscow",
    "America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles",
    "America/Sao_Paulo",
    "Australia/Sydney", "Pacific/Auckland",
]

# ---------------------------------------------------------------------------
# 字段元数据
# type: int | float | bool | time | enum | strlist | json | week
# ---------------------------------------------------------------------------
FIELDS = {
    # --- 额度与节奏 ---
    "dailyMinutes": {"group": "quota", "label": "每日总时长（分钟）", "type": "int", "min": 1, "max": 480},
    "dailyFreeMinutes": {"group": "quota", "label": "每日免费额度（分钟）", "type": "int", "min": 0, "max": 120},
    "sessionMinutes": {"group": "quota", "label": "单次学习时长（分钟）", "type": "int", "min": 1, "max": 120},
    "bootFreeMinutes": {"group": "quota", "label": "开机赠送（分钟）", "type": "int", "min": 0, "max": 120},
    "bootFreeIntervalMinutes": {"group": "quota", "label": "开机赠送间隔（分钟）", "type": "int", "min": 0, "max": 1440},

    # --- 轮次与判分 ---
    "questionsPerRound": {"group": "round", "label": "每轮题数", "type": "int", "min": 1, "max": 100},
    "roundsPerDay": {"group": "round", "label": "每日轮次", "type": "int", "min": 1, "max": 100},
    "passRatio": {"group": "round", "label": "通过比例（0-1）", "type": "float", "min": 0.01, "max": 1},
    "extraEnabled": {"group": "round", "label": "启用追加题", "type": "bool"},
    "extraQuestions": {"group": "round", "label": "追加题数", "type": "int", "min": 1, "max": 100},
    "wrongThreshold": {"group": "round", "label": "错题阈值", "type": "int", "min": 1, "max": 100},
    "wrongAnswerNext": {"group": "round", "label": "答错后立即出下一题", "type": "bool"},

    # --- 可用时段 ---
    "allDay": {"group": "schedule", "label": "全天可用", "type": "bool"},
    "windowStart": {"group": "schedule", "label": "开始时间", "type": "time"},
    "windowEnd": {"group": "schedule", "label": "结束时间", "type": "time"},
    "weekSlots": {"group": "schedule", "label": "每周时段网格", "type": "week",
                  "help": "7 天 × 48 个半小时格，点选即开放"},
    "timePoints": {"group": "schedule", "label": "网课时段", "type": "json", "kind": "windows",
                   "help": "数组，元素 {name, start, end, days[], mode, dailyMinutes}"},
    "exemptWindows": {"group": "schedule", "label": "大人豁免时段", "type": "json", "kind": "windows",
                      "help": "数组，元素 {name, start, end, days[], mode}"},
    "holidayMode": {"group": "schedule", "label": "节假日规则", "type": "enum",
                    "options": [("sunday", "按周日"), ("normal", "与平时相同")]},
    "timezone": {"group": "schedule", "label": "时区", "type": "enum",
                 "options": [(z, z or "默认（跟随设备）") for z in TIMEZONES]},

    # --- 监督开关 ---
    "supervisionEnabled": {"group": "switch", "label": "启用家长监督", "type": "bool"},
    "dailyLimitEnabled": {"group": "switch", "label": "启用每日时长限制", "type": "bool"},
    "roundsLimitEnabled": {"group": "switch", "label": "启用每日轮次限制", "type": "bool"},
    "restEnabled": {"group": "switch", "label": "启用强制休息", "type": "bool"},
    "restWatchMinutes": {"group": "switch", "label": "连续观看多久后休息（分钟）", "type": "int", "min": 1, "max": 480},
    "restMinutes": {"group": "switch", "label": "休息时长（分钟）", "type": "int", "min": 1, "max": 120},
    "scheduleMode": {"group": "switch", "label": "时段用途", "type": "enum",
                     "options": [("allow", "仅允许学习"), ("control", "禁止使用")]},
    "blockSettingsDuringControl": {"group": "switch", "label": "受控期间禁止进设置页", "type": "bool"},
    "allowQuizUnlock": {"group": "switch", "label": "允许答题解锁受限内容", "type": "bool"},

    # --- 出题算法 ---
    "playMode": {"group": "algo", "label": "玩法", "type": "enum",
                 "options": [("round", "轮次"), ("streak", "连击"), ("practice", "练习"), ("count", "计数")]},
    "coverageFirst": {"group": "algo", "label": "覆盖优先（没答对的题先出）", "type": "bool"},
    "newFirst": {"group": "algo", "label": "新题优先（一次都没出过的先出）", "type": "bool"},
    "spacedRepetitionEnabled": {"group": "algo", "label": "启用间隔复习", "type": "bool"},
    "spacedScope": {"group": "algo", "label": "复习范围", "type": "enum",
                    "options": [("all", "全部题目"), ("wrong_only", "仅错题")]},
    "memorizeFirst": {"group": "algo", "label": "先背再测", "type": "bool"},
    "difficultyRewardEnabled": {"group": "algo", "label": "难度奖励", "type": "bool"},
    "difficultyRewards": {"group": "algo", "label": "各难度奖励值", "type": "json", "kind": "object",
                          "help": "形如 {\"1\":1,\"2\":2,\"3\":3,\"4\":4,\"5\":5}"},
    "autoNextSeconds": {"group": "algo", "label": "自动下一题（秒，0=手动）", "type": "int", "min": 0, "max": 30},
    "wrongReviewSeconds": {"group": "algo", "label": "错题讲解停留（秒）", "type": "int", "min": 0, "max": 300},

    # --- 出题范围 ---
    "quizBanks": {"group": "scope", "label": "限定题库", "type": "strlist", "maxlen": 64,
                  "help": "空 = 不限"},
    "quizSubjects": {"group": "scope", "label": "限定科目", "type": "strlist", "maxlen": 32,
                     "help": "空 = 不限"},
    "quizLevels": {"group": "scope", "label": "限定年级", "type": "strlist", "maxlen": 32,
                   "help": "空 = 不限"},
    "gradeSubjects": {"group": "scope", "label": "年级科目映射", "type": "json", "kind": "object",
                      "help": "形如 {\"五年级\":[\"数学\",\"语文\"]}"},

    # --- 提示语 ---
    "praisePhrases": {"group": "copy", "label": "答对鼓励语", "type": "strlist", "maxlen": 40},
    "encouragePhrases": {"group": "copy", "label": "答错安慰语", "type": "strlist", "maxlen": 40},

    # --- 学习内容 ---
    "learningContent": {"group": "content", "label": "学习内容", "type": "enum",
                        "options": [("quiz", "仅刷题"), ("video", "公益视频"), ("alternate", "交替")]},
    "educationalVideos": {"group": "content", "label": "公益视频地址", "type": "strlist", "maxlen": 2048},
    "videoMinutes": {"group": "content", "label": "视频时长（分钟）", "type": "int", "min": 1, "max": 30},
    "watchWhitelist": {"group": "content", "label": "观看白名单", "type": "strlist", "maxlen": 64},
}

ALLOWED = frozenset(FIELDS)

# 设备本地字段：模板里出现即拒绝保存（不是静默忽略）
DENIED = {
    "theme": "外观主题：电视用深色、平板跟随系统，统一会让一方变别扭",
    "fontScale": "字号：取决于屏幕尺寸",
    "countdownPosition": "倒计时位置：取决于屏幕比例",
    "showCountdown": "是否显示倒计时：设备体验项",
    "shuffleOptions": "选项乱序：触屏与遥控操作效率不同",
    "forceFullscreenGate": "强制全屏：与设备形态绑定",
    "childSelectLevel": "进入时选年级：平板与电视使用习惯不同",
    "trafficAssistEnabled": "流量辅助：设备网络环境相关",
    "backgroundAnchorEnabled": "后台保活：设备性能相关",
    "version": "配置版本号，由设备自己维护",
}

SECRET_MASK = "******"
