# 畸形字节流对抗编解码台（bytefence）

## 所属领域与场景

- **所属领域：系统与存储**
- **子方向：畸形字节流对抗编解码**
- **产品：嵌套 TLV 容器 BF02 的投喂/解码/正式册/隔离草稿/内存稳定看板**
- **正交说明：与 `projects/42-siloflux`（筒仓探头分片）不同机理，不考仓温/切流**

## 一键起环境

```bash
cd projects/43-bytefence
docker compose up -d --build
```

浏览器访问 `http://127.0.0.1:14724` ，工号 **fence01** / 口令 **fence01**。

本地开发（推荐跑题反馈）：

```bash
cd projects/43-bytefence
pip install -r requirements.txt
set BYTEFENCE_DB=data/bytefence.sqlite
uvicorn backend.bytefence.app:app --reload --port 14711
python -m pytest
```

环境变量 `BYTEFENCE_DB` 默认本地 `data/bytefence.sqlite`；Compose 内为 `/data/bytefence.sqlite`。

## 页面

| 页面 | 说明 |
| --- | --- |
| 登录 | 编解码值班登录 |
| 样本投喂台 | 十六进制/Base64 样本追加投喂与目录夹具 |
| 解码预览 | TLV 树预览与整包一次写入 |
| 正式记录册 | 解码成功的正式业务记录 |
| 隔离草稿台 | 畸形样本拒写后的隔离痕迹 |
| 内存与稳定看板 | 解码堆、尖峰、首包与齐套绿 |

## 容器格式（BF02）

字节序均为大端（BE）：

| 偏移 | 长度 | 含义 |
| --- | ---: | --- |
| 0 | 4 | 魔数 ASCII `BF02` |
| 4 | 1 | `version` 版本号 |
| 5 | … | TLV 序列：`tag` u16、`len` u32、value 字节 |

可选标签：`0x0001` 载荷 JSON、`0x0002` 嵌套容器、`0x0003` deflate 包裹、`0x0004` 字典项、`0x0005` 字典引用（u16 id）、`0x0006` 前一值 CRC32、`0x0007` 对齐填充。

投喂：`POST /api/fence/ingest/chunk`，字段 `session_code`、`stream_id`、`body`（hex/base64）、`encoding`。合法帧写入 `official_records`；基础畸形拒收并记隔离/拒收，**进程不崩**（主链路已实现浅树解析与结构化拒写）。

## 主接口

- `GET /api/fence/health`
- `POST /api/fence/session/enter` / `leave`
- `GET /api/fence/samples`、`/sessions`、`/records`、`/isolated`、`/buffers`
- `POST /api/fence/ingest/chunk`、`/ingest/oneshot`、`/decode/preview`
- `GET /api/fence/perf/snapshot`

十五个切口见 [CUTS.md](./CUTS.md)。

## 种子

`fixtures/`：≥5 样本夹具（合法 + 多种畸形）、≥2 路解码会话、正式记录、隔离草稿、半包缓冲与内存快照种子行。

## 切口 14 已接通：半写 WAL 恢复（bytefence-14 / SMP-WAL-RESUME-14）

第 14 刀 `persist/decode_journal_wal.py` 已按**甲路径 `A_freeze_monotonic`** 真实实现（非空桩）：
半截解码日志（BFJW 帧 + CRC）扫描识别并隔离残帧，拉起后确认块号冻结在断点前最大值、单调向前；
正式记录册以 `(session, block_no)` 唯一索引 + 下行触发器 + 服务守卫拒绝小块覆盖；
「内存与稳定看板」的恢复齐套绿必须过确认序持久面 / 正式记录册 / 恢复面三面核对；
会话级 flock + 单调 CAS 防双路恢复争抢打回旧块号。

```bash
# 真实 SIGKILL 写手/服务 + 多周期反复复现 + 墙钟预算 + 争用 + 旧算法负面对照
.venv/bin/python scripts/repro_bytefence14.py --cycles 3
.venv/bin/python -m pytest tests/test_wal_resume_14.py -q
# 起服后对 http://127.0.0.1:14711 做 21 项页面/接口巡检
.venv/bin/python scripts/live_check_14.py
```

完整口径、协议与验收证据见 [RUNBOOK-bytefence14.md](./RUNBOOK-bytefence14.md)。
冷灌库会为 `SMP-WAL-RESUME-14` 预置「块 1..6 已确认 + checkpoint 滞后在 3 + 块 7 半写残帧」现场，
服务启动即自动执行一次甲口径恢复；前端在「内存与稳定看板」页底部提供恢复台面板。