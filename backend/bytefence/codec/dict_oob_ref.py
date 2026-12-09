"""切口 9：字典引用越界禁解析（bytefence-09 / SMP-DICT-OOB-09）。

当班口径（不可改口）：**甲路径 · 硬阻断**。登录主身份 fence01 为「甲台值班员」
（users.bench_lane = A），主会话 DEC-2508A 即甲台批次，README 一键登录亦为
fence01。故本切口只保留甲路径这一种可见解析结局：

- BF02 帧内 ``0x0005`` 字典引用的编号不在本帧字典表（``0x0004`` 表项）内
  （即引用编号指向表外 / id ≥ 表长）时，解析立即停住，整帧判 ``字典引用越界``；
- 正式记录册**零增**：越界引用之后的载荷即便携带业务 JSON，也绝不能写入
  ``official_records``（「表外引用进册等于睁眼说瞎话」）；
- 拒写痕迹落 ``ingest_rejects`` 与 ``isolated_drafts``，隔离草稿台可见；
- 内存与稳定看板登记本次越界批次，齐套绿闸门对越界批次一律不放行。

乙路径（越界先进隔离草稿、补表后一次性入账且不得沿用越界引用）属于乙台
DEC-2508B 的另一种口径，本切口不实现、不混用。
"""

from __future__ import annotations

import json
import struct
from typing import Any

from backend.bytefence.clock import now_text
from backend.bytefence.codec.frame import (
    TAG_DICT_ENTRY,
    TAG_DICT_REF,
    TAG_PAYLOAD,
    DecodeReject,
    body_from_text,
    decode_container,
    encode_container,
)
from backend.bytefence.lookup import require_session
from backend.bytefence.perf.telemetry import emit_event_snapshot

CUT_NO = 9
TITLE = "字典引用越界禁解析"
PATH = "/api/fence/codec/dict-oob/block"

#: 当班选定口径：甲路径（硬阻断、解析停住、正式册零增）。
LANE = "A"
LANE_LABEL = "甲台 · 字典引用越界禁解析"

SAMPLE_CODE = "SMP-DICT-OOB-09"
STREAM_ID = "cut-dict-oob-09"
OOB_REASON = "字典引用越界"

#:  canonical 复现样本规格：字典表 2 项（编号 1、2，表长 2），
#:  引用编号 9 —— 大于表长且不在表内；其后尾随一条不得入册的空洞业务记录。
DICT_TABLE_SPEC: tuple[tuple[int, bytes], ...] = (
    (1, b"dict-entry-one"),
    (2, b"dict-entry-two"),
)
OOB_REF_ID = 9
HOLLOW_RECORD: dict[str, str] = {
    "record_id": "REC-DICT-OOB-09-HOLLOW",
    "title": "SMP-DICT-OOB-09 空洞字段",
    "body": "表外引用解析停住，本条不得进入正式记录册",
}


def build_smp_dict_oob_09() -> bytes:
    """构造 SMP-DICT-OOB-09  canonical 越界帧（确定性，供种子/前端/测试共用）。"""
    pairs: list[tuple[int, bytes]] = []
    for entry_id, entry_data in DICT_TABLE_SPEC:
        pairs.append((TAG_DICT_ENTRY, struct.pack(">H", entry_id) + entry_data))
    pairs.append((TAG_DICT_REF, struct.pack(">H", OOB_REF_ID)))
    hollow_json = json.dumps(
        HOLLOW_RECORD, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    pairs.append((TAG_PAYLOAD, hollow_json))
    return encode_container(1, pairs)


#: 与 build_smp_dict_oob_09() 等价的十六进制，供前端切口按钮常量对齐。
SMP_DICT_OOB_09_HEX: str = build_smp_dict_oob_09().hex()


def _insert_reject(conn, session_code: str, reason: str, byte_len: int) -> int:
    cur = conn.execute(
        """
        INSERT INTO ingest_rejects (session_code, stream_id, reason, rejected_at, byte_len)
        VALUES (?, ?, ?, ?, ?)
        """,
        (session_code, STREAM_ID, reason, now_text(), byte_len),
    )
    return int(cur.lastrowid)


def _insert_draft(conn, session_code: str, reason: str, raw: bytes) -> int:
    cur = conn.execute(
        """
        INSERT INTO isolated_drafts (session_code, reason, hex_preview, isolated_at, byte_len)
        VALUES (?, ?, ?, ?, ?)
        """,
        (session_code, reason, raw[:120].hex(), now_text(), len(raw)),
    )
    return int(cur.lastrowid)


def _session_counts(conn, session_code: str) -> dict[str, int]:
    def count(sql: str) -> int:
        row = conn.execute(sql, (session_code,)).fetchone()
        return int(row[0] or 0) if row else 0

    return {
        "official": count(
            "SELECT COUNT(*) AS c FROM official_records WHERE session_code = ?"
        ),
        "rejects": count(
            "SELECT COUNT(*) AS c FROM ingest_rejects WHERE session_code = ?"
        ),
        "drafts": count(
            "SELECT COUNT(*) AS c FROM isolated_drafts WHERE session_code = ?"
        ),
        "dict_oob_drafts": count(
            "SELECT COUNT(*) AS c FROM isolated_drafts "
            "WHERE session_code = ? AND reason = '字典引用越界'"
        ),
    }


def _verdict_base(session_code: str, operator: str) -> dict[str, Any]:
    return {
        "pending": False,
        "decided": True,
        "enforced": True,
        "cut": CUT_NO,
        "title": TITLE,
        "lane": LANE,
        "lane_label": LANE_LABEL,
        "sample_code": SAMPLE_CODE,
        "session_code": session_code,
        "operator": operator,
        "wrote": False,
        "official_written": 0,
        "official_ids": [],
    }


def block_dict_oob(conn, session_code: str, hex_body: str, *, operator: str) -> dict[str, Any]:
    """切口 9 主入口：对投喂的 BF02 样本执行甲路径越界禁解析裁决。

    返回结构化裁决；越界时同步落拒写/隔离痕迹与看板遥测，正式记录册零增。
    会话不存在时抛 ``lookup.Missing``，由路由层映射 404。
    """
    require_session(conn, session_code)

    verdict = _verdict_base(session_code, operator)

    # 1) 字节解码（hex；与主投喂台同一套容错）。
    try:
        raw = body_from_text(hex_body or "", "hex")
    except ValueError as exc:
        verdict.update(
            {
                "ok": False,
                "outcome": "bad_input",
                "verdict": "hex_decode_failed",
                "blocked": True,
                "parse_stopped": True,
                "reason": str(exc),
                "detail": f"样本十六进制无法解码：{exc}；未解析、未入册。",
                "message": f"样本编码无效：{exc}",
                "surfaces": {
                    "dict_boundary": "not_reached",
                    "official_registry": "zero_add",
                    "completeness_board": "not_green",
                },
            }
        )
        return verdict

    # 2) 同一套 BF02 解析器；issues 带回结构化越界事实。
    issues: list[dict[str, Any]] = []
    parsed = decode_container(raw, issues=issues)

    # 3a) 越界：甲路径硬阻断 —— 停解析、零入册、留隔离痕迹、看板标红。
    if isinstance(parsed, DecodeReject) and parsed.reason == OOB_REASON:
        oob = issues[0] if issues else {
            "code": "DICT_REF_OOB",
            "ref_id": None,
            "table_len": None,
            "known_ids": [],
        }
        reject_id = _insert_reject(conn, session_code, OOB_REASON, len(raw))
        draft_id = _insert_draft(conn, session_code, OOB_REASON, raw)

        telemetry: dict[str, Any] = {}
        try:
            telemetry = emit_event_snapshot(
                conn,
                source="cut9-dict-oob-block",
                frames_ok=0,
                reject_reasons=[OOB_REASON],
                raw_len=len(raw),
            )
        except Exception:  # 遥测不得影响裁决与落痕
            telemetry = {}

        counts = _session_counts(conn, session_code)
        ref_id = oob.get("ref_id")
        table_len = oob.get("table_len")
        message = (
            f"字典引用编号 {ref_id} 指向表外（本表 {table_len} 项，"
            f"表内编号 {oob.get('known_ids')}），解析停住；"
            f"正式记录零增，越界痕迹入隔离草稿 #{draft_id}。"
        )
        verdict.update(
            {
                "ok": False,
                "outcome": "blocked",
                "verdict": "dict_ref_oob_blocked",
                "blocked": True,
                "parse_stopped": True,
                "reason": OOB_REASON,
                "reason_label": "字典引用 id 超出表长",
                "oob": oob,
                "ref_id": ref_id,
                "table_len": table_len,
                "known_ids": oob.get("known_ids", []),
                "reject_id": reject_id,
                "isolated_id": draft_id,
                "official_count": counts["official"],
                "isolated_count": counts["drafts"],
                "dict_oob_draft_count": counts["dict_oob_drafts"],
                "telemetry_green": bool(telemetry.get("green", False)),
                "green_blockers": telemetry.get("blockers", ["dict_ref_oob_batch"]),
                "detail": message,
                "message": message,
                "surfaces": {
                    "dict_boundary": "blocked_at_ref",
                    "official_registry": "zero_add",
                    "isolate_desk": f"draft#{draft_id}",
                    "completeness_board": "not_green",
                },
            }
        )
        return verdict

    # 3b) 其它解析拒收：同样停解析、零入册，留痕但不冒充字典越界。
    if isinstance(parsed, DecodeReject):
        reject_id = _insert_reject(conn, session_code, parsed.reason, parsed.byte_len)
        draft_id = _insert_draft(conn, session_code, parsed.reason, raw)
        try:
            emit_event_snapshot(
                conn,
                source="cut9-other-reject",
                frames_ok=0,
                reject_reasons=[parsed.reason],
                raw_len=len(raw),
            )
        except Exception:
            pass
        counts = _session_counts(conn, session_code)
        message = f"样本在字典裁决前已被拒收：{parsed.reason}；解析停住，正式记录零增。"
        verdict.update(
            {
                "ok": False,
                "outcome": "rejected",
                "verdict": "decode_rejected",
                "blocked": True,
                "parse_stopped": True,
                "reason": parsed.reason,
                "reject_id": reject_id,
                "isolated_id": draft_id,
                "official_count": counts["official"],
                "isolated_count": counts["drafts"],
                "detail": message,
                "message": message,
                "surfaces": {
                    "dict_boundary": "not_reached",
                    "official_registry": "zero_add",
                    "isolate_desk": f"draft#{draft_id}",
                    "completeness_board": "not_green",
                },
            }
        )
        return verdict

    # 3c) 合法帧（无越界）：切口裁决面只出结论，不替主链路写正式册。
    try:
        emit_event_snapshot(
            conn,
            source="cut9-clean",
            frames_ok=1,
            reject_reasons=[],
            raw_len=len(raw),
            tlv_count=len(parsed.nodes),
        )
    except Exception:
        pass
    counts = _session_counts(conn, session_code)
    message = (
        f"样本字典引用全部在表内（字典项 {parsed.dict_size} 个，"
        f"提取记录 {len(parsed.records)} 条），未触发越界阻断；"
        "本切口不直接写正式册，入册请走整包写入/流式投喂主链路。"
    )
    verdict.update(
        {
            "ok": True,
            "outcome": "clean",
            "verdict": "dict_ref_in_table",
            "blocked": False,
            "parse_stopped": False,
            "version": parsed.version,
            "dict_size": parsed.dict_size,
            "record_count": len(parsed.records),
            "records": parsed.records,
            "official_count": counts["official"],
            "detail": message,
            "message": message,
            "surfaces": {
                "dict_boundary": "in_table",
                "official_registry": "unchanged_via_cut",
                "completeness_board": "budget_gate",
            },
        }
    )
    return verdict
