# 看视频攒积分 · 到店兑换礼品小程序

一个已在真实门店运营过的微信小程序工程：用户观看健康科普视频、答题获得积分，再用积分预约到线下门店领取礼品。包括三部分：

- **原生微信小程序**（`微信小程序/`）：首页、视频分类与播放、答题、积分与金币、礼品兑换、门店选择与导航、到店核销码、邀请海报、标准版 / 关怀版（大字）两套显示。
- **后端服务**（`app/`）：一个只依赖 Python 标准库 HTTP 服务器和 SQLite 的单进程服务，负责全部业务规则。
- **运营后台**（`admin/`）：视频与合集、题库、礼品与多门店库存、领取单、会员与积分、员工账号、海报模板、操作日志。

本仓库是从正式工程导出的公开版本：去掉了服务器地址、云资源名、真实 AppID 和日常运维记录，只保留代码、测试和设计文档。

## 值得一看的实现

| 问题 | 做法 | 代码位置 |
|---|---|---|
| 刷观看时长 | 播放时定期心跳，服务端按观看会话记账；暂停、切到后台、异常倍速不计。积分只由服务端计算 | `app/server.py`（观看会话）、`docs/08`、`docs/28` |
| 网络重试导致重复加分 | 每笔积分变动带唯一业务键，重放请求返回第一次的结果 | `app/server.py`、`database/schema.mysql.sql` |
| 超兑 | 扣积分、锁库存、建领取单在同一个数据库事务里；取消写反向流水并归还库存，原始记录不删除 | `docs/09`、`tests/test_business_flows.py`（50 并发领取测试） |
| 领取流程被跳步 | 显式状态机：待联系 → 待到店 → 已核销，或取消 / 驳回 / 过期 | `docs/02` |
| 邀请刷奖励 | 每个新用户只能绑定一个邀请人，拒绝自邀和间接环，奖励按唯一键只发一次 | `docs/10` |
| 后台密码被暴力猜 | PBKDF2（21 万轮）存密码；同一账号 + IP 连错 5 次、同一 IP 连错 20 次锁 15 分钟，账号本身不锁，避免被人恶意锁死；未知账号也做同样的哈希计算，防止按响应时间猜账号 | `app/server.py` 的 `LoginGuard`、`tests/test_login_guard.py` |
| 大视频上传与分发 | 后台直传对象存储，服务端签名；转码生成播放副本 | `app/oss_media.py`、`app/video_delivery.py` |
| 视频出题费人工 | 后台导出“出题材料包”，交给 AI 编程助手按技能说明生成题目，再导回后台人工审核 | `tools/video-quiz-agent/`、`docs/62` |
| 老年用户看不清 | 标准版 / 关怀版两套字号与间距，有自动测试约束最小字号 | `docs/50`、`tests/test_miniprogram_senior_typography.py` |
| 容器加固 | 只读根文件系统、非 root 用户、`no-new-privileges`、内存和进程数上限、日志轮转 | `deploy/Dockerfile.server-test`、`deploy/compose.server-test.yaml` |

## 本地运行

需要 Python 3.11+。

```powershell
python -m pip install -r requirements-dev.txt
$env:LOCAL_ADMIN_PASSWORD = '<自己设一个长密码>'
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

运营后台：<http://127.0.0.1:47615/admin>，账号 `admin`，密码为上面设的值。未设置密码时服务会拒绝初始化，不会生成公开的默认密码。

小程序端：用微信开发者工具打开 `微信小程序/`。本地联调时把 `app.js` 里的 `apiBase` 改成 `http://127.0.0.1:47615`，并在开发者工具里关闭“校验合法域名”。

## 复用到自己的项目

1. `微信小程序/project.config.json` 的 `appid` 换成你的 AppID，`app.js` 的 `apiBase` 换成你的 HTTPS 域名。
2. 复制 `.env.example` 为 `.env`，填写管理员密码、`WX_APPID` / `WX_APPSECRET`；用到对象存储和自动字幕时再填写对应变量。
3. 部署参考 `deploy/`：Dockerfile 与 compose 文件、Nginx 反向代理模板、systemd 服务模板、数据库每日备份脚本。
4. 文案、礼品、门店都在运营后台里维护，演示数据见 `app/server.py` 的初始化部分。

## 测试

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run-tests.ps1
```

`scripts/test_isolated.py` 让每个测试文件在独立的临时数据库里运行。直接 `python -m unittest discover` 会让多个测试文件共用同一个开发数据库并互相干扰，请用上面的脚本。

已知：`test_pack_ignore_only_mentions_existing_paths` 在新克隆的仓库里会失败。它检查 `微信小程序/project.config.json` 打包时忽略的 `media/` 目录确实存在，而这个目录放的是本地演示视频，不进 Git。本地新建一个空的 `微信小程序/media/` 目录即可通过。

## 目录

```
微信小程序/   原生小程序（WXML / WXSS / JS）
app/          后端：server.py（路由、鉴权、积分、领取、邀请、后台接口）、对象存储、视频分发、自动字幕
admin/        运营后台静态页面
database/     MySQL 8 表结构（开发环境用 app/schema.sqlite.sql）
openapi/      接口描述
deploy/       容器、反向代理、服务守护和备份模板
scripts/      启动、测试、视频批量上传与播放实验工具
tools/        视频出题 AI 技能包
tests/        Python 与 JavaScript 自动测试
docs/         产品规则、领域模型、接口契约、页面架构等设计文档
```

## 许可

MIT，见 [LICENSE](LICENSE)。礼品图、海报底图等素材为项目自制，复用时请换成你自己的品牌素材。
