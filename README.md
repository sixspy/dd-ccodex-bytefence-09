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

浏览器访问 `http://127.0.0.1:14719` ，工号 **fence01** / 口令 **fence01**。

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

## 切口 9 落地：字典引用越界禁解析（bytefence-09 / SMP-DICT-OOB-09）

当班口径固定为 **甲路径 · 硬阻断**（主登录 `fence01` 即「甲台值班员」，`users.bench_lane=A`，主会话 `DEC-2508A`）；不与乙路径（隔离草稿→补表→一次性入账）混用。

- 复现样本 `SMP-DICT-OOB-09` 已入样本目录与冷灌种子：字典表 2 项（编号 1、2，表长 2），`0x0005` 引用编号 `9`（表外），其后尾随不得入册的空洞载荷 `REC-DICT-OOB-09-HOLLOW`。
- 裁决入口 `POST /api/fence/codec/dict-oob/block`（`backend/bytefence/codec/dict_oob_ref.py`）：复用同一套 BF02 解析器，越界即判 `字典引用越界` 并停解析；回包带 `oob.ref_id / table_len / known_ids`，同步写 `ingest_rejects` 与 `isolated_drafts`，**`official_records` 零增**。
- 主链路 `/ingest/oneshot`、`/ingest/chunk`、`/decode/preview` 共用该闸门；结构化越界事实经 `frame.DecodeReject.detail.issues` 透出。
- 内存与稳定看板 `GET /api/fence/perf/snapshot` 新增 `dict_oob_total`、`last_batch_outcome`、`process_rss_kb`、`green_blockers`；越界/拒收批次的齐套绿被 `perf/telemetry.py` 绿闸强制为 `false`。SQLite 开启 `busy_timeout`/WAL，遥测计量为有界线程安全单例；360 路并发越界风暴下全部 200、正式册零增、服务进程 RSS 约 62 MB。
- 前端：切口坞第 9 钮直接投喂 canonical 样本，新增裁决面板 `frontend/js/cut_verdict.js` 与 `frontend/css/cut_verdict.css`；Vue 运行时本地化于 `frontend/vendor/vue.global.prod.js`，离线/沙箱亦可渲染五个页面。
- 验收：`python -m pytest tests/test_dict_oob_09.py -q`（三面契约、双路争用零双成、120 路风暴与内存线、合法字典对照）；全量 `python -m pytest` 26 项全过。