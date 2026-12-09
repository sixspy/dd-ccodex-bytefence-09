"""切口 9 / SMP-DICT-OOB-09 验收：字典引用越界禁解析（当班甲路径）。

覆盖题面的终态三面与多目标：
- 字典越界面：canonical 样本被同一套 BF02 解析器判为「字典引用越界」，
  裁决带回 ref_id / table_len / known_ids；
- 正式记录册：切口端点、整包写入、流式分片三条投喂路径都必须零增，
  空洞业务记录 REC-DICT-OOB-09-HOLLOW 永远不得入册；
- 齐套看板：越界批次后 /perf/snapshot 不得亮齐套绿，并带越界计数与闸门原因；
- 争用：两路同流同时解析越界帧，双双拦截、零双成；
- 多目标：120 路并发越界风暴全部 200、进程 RSS 不越 512MB 线、不崩。
"""

from concurrent.futures import ThreadPoolExecutor
import resource

import pytest

from backend.bytefence.codec.dict_oob_ref import (
    CUT_NO,
    LANE,
    SAMPLE_CODE,
    SMP_DICT_OOB_09_HEX,
    build_smp_dict_oob_09,
)
from backend.bytefence.codec.frame import (
    DecodeReject,
    decode_container,
    split_arbitrary,
)
from backend.bytefence.perf.telemetry import green_gate

SESSION = "DEC-2508A"
HOLLOW_RECORD_ID = "REC-DICT-OOB-09-HOLLOW"


def rss_kb() -> int:
    try:
        with open("/proc/self/status", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except Exception:
        pass
    return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)


# ---------- 字典越界面：解析器与 canonical 样本 ----------

def test_canonical_sample_is_deterministic_oob():
    raw = build_smp_dict_oob_09()
    assert raw.hex() == SMP_DICT_OOB_09_HEX
    issues: list[dict] = []
    parsed = decode_container(raw, issues=issues)
    assert isinstance(parsed, DecodeReject)
    assert parsed.reason == "字典引用越界"
    assert issues and issues[0]["code"] == "DICT_REF_OOB"
    assert issues[0]["ref_id"] == 9          # 引用编号
    assert issues[0]["table_len"] == 2        # 表长（两项）
    assert issues[0]["known_ids"] == [1, 2]  # 表内编号
    assert parsed.detail is not None and parsed.detail["issues"] == issues


def test_catalog_serves_smp_dict_oob_09_and_preview_blocks(authed):
    client, headers = authed
    samples = client.get("/api/fence/samples", headers=headers).json()
    match = [s for s in samples if s["sample_code"] == SAMPLE_CODE]
    assert len(match) == 1
    sample = match[0]
    assert sample["hex_preview"] == SMP_DICT_OOB_09_HEX  # 完整帧，非截断预览
    preview = client.post(
        "/api/fence/decode/preview",
        headers=headers,
        json={"session_code": SESSION, "body": sample["hex_preview"], "encoding": "hex"},
    ).json()
    assert preview["ok"] is False
    assert preview["reason"] == "字典引用越界"


# ---------- 正式记录册：切口端点裁决 ----------

def test_cut9_endpoint_hard_blocks_with_zero_official_add(authed):
    client, headers = authed
    before = client.get(f"/api/fence/records?session_code={SESSION}", headers=headers).json()
    before_ids = {r["record_id"] for r in before}
    assert "REC-SEED-01" in before_ids  # 正式册基线已知（甲台种子一条）

    resp = client.post(
        f"/api/fence/codec/dict-oob/block",
        headers=headers,
        json={"session_code": SESSION, "hex_body": SMP_DICT_OOB_09_HEX},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    # 切口已落地：不再是 pending 空桩
    assert data["cut"] == CUT_NO == 9
    assert data["pending"] is False
    assert data["decided"] is True
    assert data["lane"] == "A"  # 当班甲口径，不许改口
    assert data["outcome"] == "blocked"
    assert data["blocked"] is True
    assert data["parse_stopped"] is True
    # 正式册零增
    assert data["wrote"] is False
    assert data["official_written"] == 0
    assert data["official_ids"] == []
    assert data["official_count"] == len(before)
    # 结构化越界事实
    assert data["reason"] == "字典引用越界"
    assert data["ref_id"] == 9
    assert data["table_len"] == 2
    assert data["known_ids"] == [1, 2]
    # 隔离草稿落痕
    assert data["isolated_id"] > 0
    assert data["surfaces"]["official_registry"] == "zero_add"
    assert data["surfaces"]["completeness_board"] == "not_green"

    after = client.get(f"/api/fence/records?session_code={SESSION}", headers=headers).json()
    after_ids = {r["record_id"] for r in after}
    assert after_ids == before_ids
    assert HOLLOW_RECORD_ID not in after_ids

    drafts = client.get(f"/api/fence/isolated?session_code={SESSION}", headers=headers).json()
    oob_drafts = [d for d in drafts if d["reason"] == "字典引用越界"]
    assert oob_drafts and oob_drafts[0]["id"] == data["isolated_id"]


def test_cut9_bad_hex_does_not_500_and_writes_nothing(authed):
    client, headers = authed
    resp = client.post(
        "/api/fence/codec/dict-oob/block",
        headers=headers,
        json={"session_code": SESSION, "hex_body": "not-hex-zz"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["pending"] is False
    assert data["wrote"] is False and data["official_written"] == 0
    assert data["outcome"] == "bad_input"


def test_cut9_unknown_session_is_404(authed):
    client, headers = authed
    resp = client.post(
        "/api/fence/codec/dict-oob/block",
        headers=headers,
        json={"session_code": "NO-SUCH-SESSION", "hex_body": SMP_DICT_OOB_09_HEX},
    )
    assert resp.status_code == 404


# ---------- 主链路：整包与流式分片同样零增 ----------

def test_oneshot_oob_goes_isolated_and_never_official(authed):
    client, headers = authed
    before = client.get(f"/api/fence/records?session_code={SESSION}", headers=headers).json()
    before_ids = {r["record_id"] for r in before}

    resp = client.post(
        "/api/fence/ingest/oneshot",
        headers=headers,
        json={"session_code": SESSION, "body": SMP_DICT_OOB_09_HEX, "encoding": "hex"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ok"] is False
    assert data["reason"] == "字典引用越界"
    assert data["official_ids"] == []
    assert data["isolated_id"] > 0

    after = client.get(f"/api/fence/records?session_code={SESSION}", headers=headers).json()
    assert {r["record_id"] for r in after} == before_ids
    assert HOLLOW_RECORD_ID not in {r["record_id"] for r in after}


def test_chunk_split_oob_reassembles_then_blocks(authed):
    client, headers = authed
    raw = build_smp_dict_oob_09()
    # 切点落在首个 TLV 的长度域之前：首片是半包（PARTIAL），越界引用随末片
    # 重组后才被裁决，验证流式重组与终态零增。
    parts = split_arbitrary(raw, [7])
    assert len(parts) == 2
    stream_id = "oob09-split"
    all_reasons: list[str] = []
    last = None
    for part in parts:
        resp = client.post(
            "/api/fence/ingest/chunk",
            headers=headers,
            json={
                "session_code": SESSION,
                "stream_id": stream_id,
                "body": part.hex(),
                "encoding": "hex",
            },
        )
        assert resp.status_code == 200, resp.text
        last = resp.json()
        all_reasons.extend(r["reason"] for r in last["rejects"])
    assert last["frames_ok"] == 0
    assert "字典引用越界" in all_reasons
    assert last["official_ids"] == []
    records = client.get(f"/api/fence/records?session_code={SESSION}", headers=headers).json()
    assert HOLLOW_RECORD_ID not in {r["record_id"] for r in records}
    buffers = client.get(f"/api/fence/buffers?session_code={SESSION}", headers=headers).json()
    assert not any(b["stream_id"] == stream_id for b in buffers)  # 越界帧不留半包残留


# ---------- 齐套看板：越界不得标绿 ----------

def test_perf_board_not_green_after_oob_and_reports_counts(authed):
    client, headers = authed
    for _ in range(3):
        r = client.post(
            "/api/fence/codec/dict-oob/block",
            headers=headers,
            json={"session_code": SESSION, "hex_body": SMP_DICT_OOB_09_HEX},
        )
        assert r.status_code == 200

    perf = client.get("/api/fence/perf/snapshot", headers=headers).json()
    assert "decode_heap_kb" in perf and "budget" in perf
    assert perf["budget_green"] is False
    assert perf["stored_budget_green"] is False
    assert perf["dict_oob_total"] >= 3 * 2  # 每次：reject 行 + draft 行
    assert perf["dict_oob_rejects"] >= 3
    assert perf["dict_oob_drafts"] >= 3
    assert "dict_ref_oob_batch" in perf["green_blockers"]
    assert perf["last_batch_outcome"] == "字典引用越界·已拦截"
    assert perf["memory_ok"] is True
    assert perf["process_rss_kb"] <= perf["rss_limit_kb"]
    # budget 子结构与前端字段保持兼容
    assert perf["budget"]["heap_ok"] is True
    assert perf["budget"]["peak_ok"] is True
    assert perf["budget"]["ttfb_ok"] is True
    assert perf["budget"]["budget_green"] is False


def test_green_gate_unit():
    bad, blockers = green_gate(
        stored_green=True,
        event={"dict_oob": 1, "rejects": 1, "heap_kb": 1.0, "peak_kb": 1.3, "ttfb_ms": 10},
    )
    assert bad is False
    assert "dict_ref_oob_batch" in blockers
    good, blockers2 = green_gate(
        stored_green=True,
        event={"dict_oob": 0, "rejects": 0, "heap_kb": 1.0, "peak_kb": 1.3, "ttfb_ms": 10},
    )
    assert good is True and blockers2 == []
    over, blockers3 = green_gate(
        stored_green=True,
        event={"dict_oob": 0, "rejects": 0, "heap_kb": 9000, "peak_kb": 1.3, "ttfb_ms": 10},
    )
    assert over is False and "decode_heap_over_budget" in blockers3


# ---------- 争用 + 越界风暴：不崩、不双成、内存不越线 ----------

def test_two_paths_race_same_oob_buffer_no_double_entry(authed):
    client, headers = authed
    before = client.get(f"/api/fence/records?session_code={SESSION}", headers=headers).json()
    before_ids = {r["record_id"] for r in before}
    payload = {
        "session_code": SESSION,
        "stream_id": "race-dict-oob-09",
        "body": SMP_DICT_OOB_09_HEX,
        "encoding": "hex",
    }
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(client.post, "/api/fence/ingest/chunk", headers=headers, json=payload)
                   for _ in range(2)]
        responses = [f.result() for f in futures]
    for resp in responses:
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["frames_ok"] == 0
        assert body["official_ids"] == []
        assert any(r["reason"] == "字典引用越界" for r in body["rejects"])
    after = client.get(f"/api/fence/records?session_code={SESSION}", headers=headers).json()
    assert {r["record_id"] for r in after} == before_ids  # 两路都没有入册


@pytest.mark.parametrize("n", [120])
def test_oob_storm_concurrent_all_blocked_memory_bounded(authed, n):
    client, headers = authed
    rss_before = rss_kb()

    def fire(_idx: int):
        resp = client.post(
            f"/api/fence/codec/dict-oob/block",
            headers=headers,
            json={"session_code": SESSION, "hex_body": SMP_DICT_OOB_09_HEX},
        )
        return resp.status_code, resp.json()

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(fire, range(n)))

    rss_after = rss_kb()
    assert all(code == 200 for code, _ in results), [r for r in results if r[0] != 200][:5]
    assert all(data["blocked"] is True and data["outcome"] == "blocked" for _, data in results)

    records = client.get(f"/api/fence/records?session_code={SESSION}", headers=headers).json()
    assert not any(r["record_id"] == HOLLOW_RECORD_ID for r in records)
    perf = client.get("/api/fence/perf/snapshot", headers=headers).json()
    assert perf["budget_green"] is False
    assert perf["dict_oob_total"] >= n * 2
    # 多目标内存线：测试进程即服务进程（TestClient 同进程），RSS 不得越过 512MB。
    assert perf["memory_ok"] is True
    assert rss_after < 512 * 1024, f"RSS {rss_after} KB crossed 512MB line (before {rss_before})"


# ---------- 对照组：合法字典引用不得被新闸门误伤 ----------

def test_valid_dict_ref_still_decodes_and_can_enter_registry(authed):
    from backend.bytefence.codec.frame import encode_with_dict_entry

    client, headers = authed
    raw = encode_with_dict_entry(
        7,
        b"ok-dict-bytes",
        {"record_id": "REC-DICT-OK-09", "title": "合法字典对照", "body": "引用在表内"},
    )
    resp = client.post(
        "/api/fence/ingest/oneshot",
        headers=headers,
        json={"session_code": SESSION, "body": raw.hex(), "encoding": "hex"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ok"] is True
    assert data["official_ids"]
    records = client.get(f"/api/fence/records?session_code={SESSION}", headers=headers).json()
    assert any(r["record_id"] == "REC-DICT-OK-09" for r in records)

    cut = client.post(
        f"/api/fence/codec/dict-oob/block",
        headers=headers,
        json={"session_code": SESSION, "hex_body": raw.hex()},
    ).json()
    assert cut["outcome"] == "clean"
    assert cut["blocked"] is False
    assert cut["record_count"] >= 1
