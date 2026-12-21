# sotv-hub（题了个题管理中心）

局域网内 **StudyOnTV** 设备的集中管理端：设备家长后台、总题库发布与同步、操作历史、自动备份。
跑在飞牛 NAS 上，浏览器打开 `http://<NAS_IP>:8098`。

## 有什么

| 页 | 做什么 |
|---|---|
| **设备** | 扫描同网段设备（TCP 8099 `/api/hello`，64 并发，约 1–2 秒）；上方点设备名，下方同源内嵌该设备的家长管理后台，**不用再输一次设备密码**；补/改设备家长密码、重载、新窗口、移除 |
| **题库** | NAS 总题库：编辑、预检、发布为免鉴权 JSON 地址（`/bank/questions.json`，设备自己拉）、一键同步到各设备（写源 + 立刻触发 sync + 回读结果）、从设备导入、按题干/科目/年级筛选 |
| **历史** | 操作审计记录 |
| 顶栏 | 改访问口令、退出 |

默认访问口令 **`000000`**，首次用默认口令登录时顶部常驻红条提醒；改口令后其它浏览器上的登录立即失效（票据绑口令代数）。

## 家长界面的来源（重要）

sotv-hub **不内置** StudyOnTV 的家长端界面。它是 StudyOnTV（chadyi）parent-ui 的构建产物，受其
「Source Available — Personal Use Only，禁止再分发」许可约束，所以不随仓库/安装包发布。

**首次打开家长后台时**（设备页点设备名，或直接开 `/admin/`）会出现一个导入页：
上传一个 StudyOnTV 的 APK（自己设备上装的那版，或官网下载的均可），后端把 APK 里的
`assets/admin/` 整目录解到 `<数据目录>/admin/`，**一次性，之后不用再传**。
界面与 APK 里内置的逐字节一致。

导入方式二选一：

- **网页**：`/admin/` 的导入页，选 APK 文件 → 导入
- **命令行**：`HUB=http://<NAS_IP>:8098 HUB_PASSWORD=<口径> bash tools/import_admin.sh app.apk`
  （离线时也可 `bash tools/import_admin.sh app.apk --dir <数据目录>/admin` 直接解压）

## 家长界面的版本管理

- **自动检测**：启动 1 分钟后 + 每 6 小时，pgyer（主，国内直连）→ GitHub（备）查上游最新版，只记录不下载。
- **分级提示**（设备页顶部一条）：
  - 所有设备已 ≥ 新版：`家长界面 v0.5.2 → 上游新版 v0.7.3 [更新界面] [忽略此版本]`
  - 还有设备没升：`设备还没到 v0.7.3（MiTV-MFTR0 0.5.19）—— 先升设备 App，再更新界面 [仍然更新]`
  - 界面比设备新：`家长界面 v0.7.3 比设备新（…），部分页面可能报错 [返回上一版]`
- **为什么要等设备**：0.7.3 的家长界面比 0.5.2 多调 22 个 `/api/...`（遥控 / 错题池 / 日报 / update-install …），旧设备上没有这些接口会 404。
- **返回上一版**：更新时旧界面自动留在 `data/admin.prev/`，随时可互换回去；回退掉的版本记 `ignored`，不会马上又弹更新。再点「更新」又能升级回来。
- **状态文件**：`data/admin_state.json`（current / prev / ignored / latest）。

接口：`GET /api/admin/status`、`POST /api/admin/check`、`POST /api/admin/update`、`POST /api/admin/rollback`、`POST /api/admin/ignore`、`POST /api/admin/import`。

## 部署方式

### 方式一：飞牛应用（fpk）

```bash
python build_fpk.py        # → dist/sotvhub_<version>_x86.fpk
python build_fpk.py arm    # → dist/sotvhub_<version>_arm.fpk
```

在飞牛应用中心「手动安装」选对应架构的包。装完：
- 桌面图标「题了个题管理中心」→ 打开 `http://<NAS_IP>:8098`
- 服务由 `cmd/main` 管（start/stop/status/restart），PID 文件 + 端口占用检查
- 数据目录 `@appdata/sotvhub`（`/var/apps/sotvhub/var`）
- **第一件事：导入家长界面**（见上，「设备」页会引导）

打包依赖目录 `vendor/x86_64`、`vendor/aarch64` 不进仓库，可用 `tools/make_vendor.sh` 重新生成。

### 方式二：Docker

```bash
docker compose up -d --build
```

`network_mode: host`（TCP 扫描需要看局域网）、`user: "1000:1000"`、数据挂 `./data`。

## 数据目录

| 文件/目录 | 内容 |
|---|---|
| `hub.db` | SQLite：设备（含加密后的家长密码/会话）、题库、审计、口令哈希 |
| `secret.key` | AES-256-GCM 主密钥（0600）。**丢了就得重填所有设备密码** |
| `admin/` | 家长管理界面（由 APK 导入，约 4MB） |
| `bank/questions.json` | 已发布的题库快照（免鉴权对外） |
| `backup/YYYYMMDD/` | 每日备份（hub.db + questions.json），保留 7 天 |

## 目录

```
sotv-hub/
├── build_fpk.py        飞牛 .fpk 打包（x86 / arm，含结构自检）
├── app/
│   ├── main.py         FastAPI 入口、认证、路由
│   ├── db.py           SQLite（设备、会话、题库、审计、设置）
│   ├── crypto.py       AES-GCM 凭据保险箱
│   ├── client.py       设备 HTTP 适配（登录/会话/读写/切档/题库）
│   ├── discover.py     局域网探测（TCP 扫描）
│   ├── bank.py         总题库：导入/预检/发布/同步/回读
│   ├── panel.py        设备家长后台代理（/dapi/<id>/*）
│   ├── embedded.py     内嵌 admin 界面 + 虚拟设备接口 + APK 导入
│   ├── adminui.py      家长界面版本管理（检测/更新/回退/忽略/定时）
│   ├── backup.py       每日备份
│   ├── config.py       常量与字段白名单
│   └── static/
│       ├── index.html / app.js / bank.js / app.css
│       └── （不再含 admin/，运行时在 data/admin）
├── tools/
│   ├── import_admin.sh 从 APK 导入家长界面（HTTP 上传 或 --dir 直接解压）
│   ├── make_vendor.sh  在 NAS（py3.11）上生成 vendor/{x86_64,aarch64}
│   ├── rebuild-admin.sh 从 upstream parent-ui 重新构建到 data/admin（开发用）
│   └── migrate_data.sh Docker 数据 → 飞牛应用数据目录
├── tests/              mock 设备、CDP 截图脚本
└── data/               （本地运行）数据目录
```

## 接口速查

| 路径 | 鉴权 | 说明 |
|---|---|---|
| `GET /bank/questions.json` | 免 | 题库发布地址，设备端远程题库源填它 |
| `GET /api/me` | 免 | 登录态与版本探测 |
| `POST /api/login` | 免 | 提交访问口令 → Cookie（30 天，HttpOnly） |
| `POST /api/admin/import` | 需登录 | 请求体 = APK 二进制；解出 `assets/admin/` 存入数据目录 |
| `/api/devices`、`/api/bank/*`、`/api/audit` 等 | 需登录 | 管理接口 |
| `GET /admin/` | 免（需登录才能用接口） | 家长管理界面；未导入时返回上传引导页 |
| `/dapi/<device_id>/*` | 需登录 | 代理到该设备的 `/api/*`（自动用保险箱令牌，401 自动重登） |

设备端要求：`/api/hello` 公开、其余 `/api/*` 需 Bearer 令牌（登录接口 `/api/auth`）。

## 关键设计

- **设备家长后台免登录**：内嵌的 `admin` 前端只用 `fetch`，hub 在页面注入脚本把 `fetch('/api/*')` 改写成 `/dapi/<id>/*`，令牌由服务端保险箱供；不 fork 前端。
- **路径隔离**：hub 自己有改口令、退出、备份三个同名 API 路由，所以设备请求必须走 `/dapi`。
- **题库**：`/bank/questions.json` 格式 `{version:2, items:[...]}`；预检按设备端「整批失败」口径（空题干/题干重复/ID 重复/字段校验/5 万题/4MB）；同步时保留设备侧 `autoAi/minimum/topic/types`。
- **备份**：asyncio 后台任务，每小时检查，每天第一次生成一份。

## 维护

- 重新生成依赖（NAS 上，py3.11）：
  ```bash
  bash tools/make_vendor.sh          # 两个架构
  bash tools/make_vendor.sh x86
  ```
  vendor 里的 `.so` 跟 Python 版本绑定；飞牛换大版本后要重跑并重打包。
- 上游 parent-ui 改版后想让本地先看效果（开发用）：
  ```bash
  ./tools/rebuild-admin.sh ../studyontv-fork/parent-ui   # 输出到 data/admin
  ```
  正式环境直接传新版 StudyOnTV APK 重新导入即可（`/api/admin/import` 覆盖）。
  复查 `app/embedded.py` 里 `HIDE_FIELDS` / `HIDE_PAGES`（模板模式）、`app/panel.py` 注入的 DOM 选择器。
- Docker 版迁飞牛应用：装好 fpk 后执行
  ```bash
  sudo bash tools/migrate_data.sh
  ```

## 许可

- 本项目自身代码：MIT。
- 家长界面来自 StudyOnTV（chadyi），版权归原作者；本仓库不含其产物（由用户在自己的 NAS 上从 APK 导入，属于个人使用）。
