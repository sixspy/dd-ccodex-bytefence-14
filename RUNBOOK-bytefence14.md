# bytefence-14 · 解码日志半写恢复 —— 当班处置手册（口径选定，不改口）

- 编号：**bytefence-14**（CUTS.md 第 14 刀 `persist/decode_journal_wal.py`）
- 复现会话：**SMP-WAL-RESUME-14**
- 主链路：**解码日志半写恢复后禁丢已确认块号 —— 确认块号只许单调向前**
- 当班选定口径：**甲路径 `A_freeze_monotonic`（断点前最大值冻结 + 正式册拒绝更小货号覆盖已成行）**
  本仓所有代码、接口回包 `policy`、前端徽标、探针与本手册均只走甲路径；
  **不实现、不混入乙路径**的“隔离草稿记恢复意图 → 核对闸 → 正式块号向前挪”流程。
  隔离草稿台在本刀只接收**半写残帧痕迹**（残写产物隔离，与其既有职责一致）。

---

## 1. 故障现象与本刀对应的三个假绿面

题面给出的失败现象，本刀逐一有可观测反制：

| 失败现象 | 机理（旧朴素算法） | 甲路径反制（终态可观测） |
| --- | --- | --- |
| 甲：块号回缩并改写旧正式行 | 半写尾让扫描器放弃 WAL，回退到滞后 checkpoint（如 3）或直接采信调用方 `last_block=3`，再按行位覆盖旧册 | 恢复高水位 `frozen = max(WAL 完整帧最大块, journal_hwm, checkpoint)`，**单调 CAS 只上不下**；正式册 `(session,block_no)` 部分唯一索引 + 下行 UPDATE 触发器 + 服务层三重守卫；恢复只补缺失行，**从不 UPDATE 旧行**。实测 6→? 永不发生，旧行 `(id,block_no,record_id)` 恢复前后逐行相等 |
| 乙：回退班次被看板标成恢复齐套绿（假绿） | 恢复函数跑完即无条件 `green=true` | 绿灯由**三面核对闸**计算并落 `journal_hwm.last_green`：确认序持久面、正式记录册、恢复面（墙钟预算 + 无越界上报）同时达标才绿；任一不达标返回 `green=false/status=gate_blocked`，看板横幅显红 |
| 争用：双路恢复争抢把块号打回更旧 | 两路恢复无锁、无 CAS 的读改写，last-writer-wins | 会话级 `flock`（跨进程/线程互斥，带 5s 等待上限）+ SQLite `busy_timeout` + 高水位单调 CAS；`POST /contend` 8 路并发实测所有 worker 终值恒为断点最大值 |

假绿三角分属三个持久/呈现面，终态**三面同时达标**才算完成：

1. **确认序持久面**：`data/journals/SMP-WAL-RESUME-14.jwal` 二进制帧（BFJW + CRC32）+ 表 `decode_journal_entries` / `journal_hwm`；
2. **正式记录册**：`official_records.block_no/journal_seq`，块 1..6 每行一条、id 稳定；
3. **恢复齐套面**：`journal_hwm.last_green/status/last_recover_ms`，并经 `GET /api/fence/perf/snapshot` 的 `journal_recovery.canonical` 映到「内存与稳定看板」与「解码日志恢复台」。

## 2. 半写现场长什么样（可反复复现）

冷灌库（`seed.py → seed_canonical_wal14`）会在全新库上为 SMP-WAL-RESUME-14 预置：

- WAL 文件含 **6 个完整 fsync 帧**，块号 1..6，每帧载荷是真实 BF02 解码出的记录 `REC-WAL14-B01..06`（经 `encode_payload_record + decode_container`）；
- `journal_hwm.hwm_block=6`，`checkpoint_block=3`（周期性 checkpoint 滞后，块 4..6 只在 WAL）；
- 文件尾部追加**块 7 完整帧的前 32 字节**（完整帧 181 字节）——帧头声明 `block=7/plen=…` 但帧体+CRC 不完整，即“半截解码日志”；
- 正式册已有块 1..6 六行（带 `block_no`）；隔离台尚无该会话残帧。

服务启动时 `bootstrap()` 会执行一次 `autorecover_on_boot`（可用 `BYTEFENCE_WAL_AUTORECOVER=0` 关闭），等价于“进程被掐断后再起即恢复”。

### 帧格式（大端）

```
magic 4 = "BFJW" | version u8=1 | flags u8=0 | seq u64 | block_no u32 |
plen u32 | payload(UTF-8 JSON, plen) | crc32 u32（覆盖 crc 前全部字节）
固定头 22 字节。
```

扫描器 `persist/journal_log.py::scan_journal` 顺序扫描，遇到「帧头不足 / 魔数错 / 声明长度超剩余 / CRC 不符 / 载荷 JSON 坏」即认定 `TornTail` 并停止；残帧块号**不计入**高水位。残帧字节按 SHA256 指纹去重后写入 `isolated_drafts`（原因 `解码日志半写残帧`，前端词汇表有中文说明），同一段残尾多次恢复只留一条草稿。

## 3. 一键复现（真实进程掐断 + 再起 + 预算 + 争用）

依赖已装在 `/workspace/.venv`（`pip install -r requirements.txt` 亦可）。

```bash
# 完整探针：3 个周期，每周期 = 写手进程写半写现场 → SIGKILL 写手 →
# 拉起 uvicorn → 全套 HTTP 断言 → SIGKILL 服务 → 同目录第二次拉起再断言；
# 外加旧算法负面对照（显式复现甲/乙/争用三类失败）。
/workspace/.venv/bin/python scripts/repro_bytefence14.py --cycles 3

# 快速单周期
/workspace/.venv/bin/python scripts/repro_bytefence14.py --cycles 1
```

- 每个周期使用独立临时目录（`/tmp/bytefence14-runs-*/cycle-0X/`，内含 `db/fence.sqlite`、`journals/`、`writer.log`、`server1.log`、`server2.log`），可反复跑、互不污染。
- 最近一次机器可读报告：`data/repro-bytefence14-report.json`（`data/` 已被 `.gitignore` 忽略）。
- 本轮实测结果：**3 周期 × 33 断言全部 PASS（99/99）**；服务端恢复墙钟 1.2–14.7 ms，8 路争用单路最大约 0.53 s（含锁等待），均远低于预算 **5000 ms**；负面对照在旧模型上复现甲（6→3 且旧行 id=6 被改写）、乙（回退却 `green=1`）、争用（20 轮中数轮终值被打回 3）。

### 自动化测试

```bash
/workspace/.venv/bin/python -m pytest -q
# 28 passed：含 tests/test_wal_resume_14.py 14 个切口专项
# （帧扫描变体、甲路径契约、小 hint 拒绝、大 hint 不假绿、
#   重复恢复/三 cycle 演练、8 路争用、册冲突红闸、触发器 ABORT、多线程服务层）
```

> 注：`tests/test_cuts.py::test_each_cut_pending` 原把 14 当空桩断言 `pending=True`；14 已真实接通，该用例已改为对 14 断言甲口径契约并 `continue`，其余 14 个切口仍是 `pending/wrote=False` 空桩。

### 对正在运行的演示服务做收工巡检

```bash
# 先起服务（见第 5 节），然后：
/workspace/.venv/bin/python scripts/live_check_14.py http://127.0.0.1:14711
# 21 项 PASS，覆盖五个可见页面的数据面与全部动作。
```

## 4. HTTP / 页面协议

| 方法与路径 | 说明 |
| --- | --- |
| `POST /api/fence/persist/decode-journal/recover` | 甲口径恢复。body `{"session_code":"SMP-WAL-RESUME-14","last_block":6}`；`last_block` 仅作交叉核对，**永不是权威写入值**：`< frozen` 记 `refused_hints` 并拒采；`> frozen` 不向前挪且三面闸变红；`=0/=6` 正常冻结 |
| `POST /api/fence/persist/decode-journal/drill` | 演练控制：`{"session_code":...,"confirmed":6,"reset":true}` 重布“1..6 完整 + checkpoint=3 + 块7 半写”现场（仅训练台使用） |
| `POST /api/fence/persist/decode-journal/contend` | `{"session_code":...,"workers":8}` 线程并发恢复争用压测，返回每 worker 终值与 `passed` |
| `GET /api/fence/persist/journal/{session_code}` | 面板状态：扫描结果/残帧、hwm、三面 `live_gate`、正式块行、最近 18 条事件 |
| `GET /api/fence/perf/snapshot` | 新增 `journal_recovery`（含 `canonical=SMP-WAL-RESUME-14` 绿/红摘要） |
| `GET /api/fence/records?session_code=SMP-WAL-RESUME-14` | 正式册行新增 `block_no/journal_seq` |
| `GET /api/fence/isolated?session_code=SMP-WAL-RESUME-14` | 半写残帧隔离草稿 |

前端：「内存与稳定看板」页底部新增 **解码日志恢复台 · bytefence-14**（`frontend/js/journal_resume.js`，样式 `jr-*`），三个按钮对应 ①演练 ②拉起恢复（可填“拉起前已知末块”，故意填 3 可看回退被拒）③八路争用；页面含块号冻结读数、三面芯片、齐套灯、墙钟预算条、残帧隔离卡、正式块行表、事件流、争用明细表。底部切口坞第 **14** 个按钮已 reroute 到该面板并直接执行恢复。「正式记录册」新增「块号」列（`B1..B6` 徽标）；「隔离草稿台」可见残帧行；「样本投喂台」目录新增 `SMP-WAL-RESUME-14` 夹具；顶部会话选择器默认选中该会话（`opened_at` 最新且前端优先匹配）。

## 5. 收工可见页面（本机已实际起服验证）

```bash
cd /workspace
pip install -r requirements.txt          # 或直接用 /workspace/.venv
BYTEFENCE_DB=data/bytefence.sqlite \
  /workspace/.venv/bin/python -m uvicorn backend.bytefence.app:app --host 127.0.0.1 --port 14711
```

浏览器开 <http://127.0.0.1:14711> ，工号 **fence01** / 口令 **fence01**（另有 fence02/fence02）。
五个收工页面均有 bytefence-14 真实数据：

1. **样本投喂台**：会话 `SMP-WAL-RESUME-14`，样本目录含同名夹具；
2. **解码预览**：可载入 `SMP-WAL-RESUME-14` 样本看 BF02 TLV 树；
3. **正式记录册**：块号列 `B1..B6` 与 `REC-WAL14-B01..06`，恢复前后行 id 不变；
4. **隔离草稿台**：`解码日志半写残帧` 一行（WAL 尾部 32 字节 hex 预览）；
5. **内存与稳定看板**：顶部恢复齐套横幅（甲口径绿，块 6、墙钟、拒回缩次数）+ 下方「解码日志恢复台」全套控件与事件流。

Compose 一键：`docker compose up -d --build` 后 <http://127.0.0.1:14724>（容器内 `BYTEFENCE_DB=/data/bytefence.sqlite`，日志目录自动落在 `/data/journals`，与数据库同卷持久化）。

## 6. 关键实现位置

- `backend/bytefence/persist/decode_journal_wal.py` —— 甲口径服务：`arm_scenario / confirm_block / run_recovery / evaluate_gate / get_journal_state / journal_contend / autorecover_on_boot / journal_board_summary`，常量 `POLICY="A_freeze_monotonic"`、`RECOVERY_BUDGET_MS=5000`。
- `backend/bytefence/persist/journal_log.py` —— BFJW 帧编解码、`scan_journal` 半写识别、`session_lock`(flock)、目录解析。
- `backend/bytefence/db.py` —— 新表 `decode_journal_entries/journal_hwm/journal_recovery_events`、`official_records` 增列、部分唯一索引 `ux_official_session_block`、下行触发器 `trg_official_block_no_down`、`busy_timeout`、旧库迁移。
- `backend/bytefence/routes_cuts.py` / `routes_read.py` / `app.py` / `seed.py` / `perf/snapshot.py` / `records.py` / `vocab.py` —— 路由、启动自恢复、冷灌现场、看板附加面、块号读出与文案。
- `frontend/js/journal_resume.js` + `shell.js` + `official_registry.js` + `stability_board.js` + `cut_actions.js` + `css/fence.css` —— 可见页面。
- `scripts/repro_bytefence14.py`、`scripts/wal14_kill_writer.py`、`scripts/live_check_14.py` —— 终端复现/巡检探针。
- `tests/test_wal_resume_14.py` —— 14 项专项测试。

## 7. 验收口径自检（与题面“只能走下列结局之一”对齐）

- [x] 选定甲路径并在代码/回包/UI/手册/报告中同一口径，无乙路径混用；
- [x] 拉起后已确认块号冻结在断点前最大值 6（真实 SIGKILL 写手 + SIGKILL 服务 + 同目录再起，3 周期重复）；
- [x] 正式记录册拒绝用更小块号覆盖已成行（小 hint=3 被拒、触发器 ABORT、冲突不覆盖、id 映射不变）；
- [x] 三面终态同时达标才绿；冲突/越界/超时任一出现即红（有专项测试与负面对照）；
- [x] 争用双路/八路争抢不打回旧值（flock + CAS + 实测）；
- [x] 半写掐断与拉起可反复复现（`--cycles N`，每周期独立现场 + 二次重启）；
- [x] 恢复墙钟压在 5000ms 预算内（实测毫秒级，争用最大亚秒）；
- [x] 五个页面可见且由真实运行服务供给，已用 HTTP 巡检与 Vue 模板编译校验，非静态读源码交差。
