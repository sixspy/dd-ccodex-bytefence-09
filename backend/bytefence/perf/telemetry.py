"""解码台实时遥测：有界计量、真实内存读数与齐套绿真实性闸门。

切口 9（bytefence-09 / SMP-DICT-OOB-09，当班甲路径「字典引用越界禁解析」）的
多目标要求：越界风暴下进程不崩、内存不越线，且内存与稳定看板不得把越界拒解
标成齐套绿。本模块提供：

- 进程级有界事件计量（线程安全，recent 为定长 deque，风暴下不累积内存）；
- 进程真实 RSS（``/proc/self/status``，回退 ``resource.ru_maxrss``）；
- 每次解码请求落一条 ``memory_stability_log`` 快照，累计计数取自数据库；
- 齐套绿闸门：预算阈值全部通过，且最近批次零拒收、零字典越界、存储绿旗为真。

本模块只观测与定口径，不参与正式记录写入；正式册的唯一写入口仍是
``stream.decode_ingest._write_records`` 与既有主链路。
"""

from __future__ import annotations

import threading
from collections import deque
from typing import Any

from backend.bytefence.calc import heap_estimate_kb
from backend.bytefence.clock import now_text
from backend.bytefence.db import one

DECODE_HEAP_LIMIT_KB = 8192.0
PEAK_HEAP_LIMIT_KB = 12288.0
TTFB_LIMIT_MS = 340.0
# 进程内存线（越界风暴多目标）：512 MB，远高于本台 Python 进程常态占用。
PROCESS_RSS_LIMIT_KB = 512 * 1024
RECENT_EVENTS_MAX = 200


class FenceMeter:
    """进程内有界计量；多线程（并发投喂/争用）下用锁保护。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.recent: deque[dict[str, Any]] = deque(maxlen=RECENT_EVENTS_MAX)
        self.requests = 0
        self.frames_ok = 0
        self.rejects = 0
        self.dict_oob = 0
        self.peak_heap_kb = 0.0
        self.last_batch: dict[str, Any] | None = None

    def record(
        self,
        *,
        source: str,
        frames_ok: int = 0,
        reject_reasons: list[str] | None = None,
        raw_len: int = 0,
        tlv_count: int = 6,
        depth: int = 2,
        ttfb_ms: float = 0.0,
    ) -> dict[str, Any]:
        reasons = list(reject_reasons or [])
        oob = sum(1 for reason in reasons if reason == "字典引用越界")
        heap_kb = heap_estimate_kb(max(0, int(raw_len)), int(tlv_count), int(depth))
        event = {
            "at": now_text(),
            "source": source,
            "frames_ok": int(frames_ok),
            "rejects": len(reasons),
            "dict_oob": oob,
            "raw_len": int(raw_len),
            "heap_kb": heap_kb,
            "peak_kb": round(heap_kb * 1.35, 2),
            "ttfb_ms": float(ttfb_ms or 0.0),
        }
        with self._lock:
            self.requests += 1
            self.frames_ok += int(frames_ok)
            self.rejects += len(reasons)
            self.dict_oob += oob
            self.peak_heap_kb = max(self.peak_heap_kb, float(event["peak_kb"]))
            self.last_batch = event
            self.recent.append(event)
        return event

    def state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "requests": self.requests,
                "frames_ok_total": self.frames_ok,
                "rejects_total": self.rejects,
                "dict_oob_meter_total": self.dict_oob,
                "peak_heap_kb": round(self.peak_heap_kb, 2),
                "last_batch": dict(self.last_batch) if self.last_batch else None,
                "recent_count": len(self.recent),
            }


# 单进程单例：uvicorn 单进程 + TestClient 同进程均共用。
meter = FenceMeter()


def process_rss_kb() -> int:
    """当前进程常驻内存（KB）；Linux 读 /proc，失败回退 rusage 峰值。"""
    try:
        with open("/proc/self/status", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except Exception:
        pass
    try:
        import resource

        return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    except Exception:
        return 0


def cumulative_counts(conn) -> dict[str, int]:
    def count(sql: str) -> int:
        row = one(conn, sql)
        return int(row[0] or 0) if row else 0

    return {
        "official_total": count("SELECT COUNT(*) AS c FROM official_records"),
        "reject_total": count("SELECT COUNT(*) AS c FROM ingest_rejects"),
        "dict_oob_reject": count(
            "SELECT COUNT(*) AS c FROM ingest_rejects WHERE reason = '字典引用越界'"
        ),
        "draft_total": count("SELECT COUNT(*) AS c FROM isolated_drafts"),
        "dict_oob_draft": count(
            "SELECT COUNT(*) AS c FROM isolated_drafts WHERE reason = '字典引用越界'"
        ),
    }


def batch_budget_blockers(event: dict[str, Any]) -> list[str]:
    blockers: list[str] = []
    if float(event.get("heap_kb", 0.0)) > DECODE_HEAP_LIMIT_KB:
        blockers.append("decode_heap_over_budget")
    if float(event.get("peak_kb", 0.0)) > PEAK_HEAP_LIMIT_KB:
        blockers.append("peak_heap_over_budget")
    if float(event.get("ttfb_ms", 0.0) or 0.0) > TTFB_LIMIT_MS:
        blockers.append("ttfb_over_budget")
    return blockers


def green_gate(*, stored_green: bool, event: dict[str, Any] | None) -> tuple[bool, list[str]]:
    """齐套绿唯一真实口径。

    必须同时满足：最新快照存储绿旗为真、本批内存/延迟预算在阈、最近批次没有
    任何拒收、尤其没有字典引用越界。任一不满足即不得亮齐套绿。
    """
    blockers: list[str] = []
    if not stored_green:
        blockers.append("snapshot_green_flag_off")
    if event is not None:
        blockers.extend(batch_budget_blockers(event))
        if int(event.get("dict_oob", 0) or 0) > 0:
            blockers.append("dict_ref_oob_batch")
        if int(event.get("rejects", 0) or 0) > 0:
            blockers.append("rejected_batch")
    return len(blockers) == 0, blockers


def emit_event_snapshot(
    conn,
    *,
    source: str,
    frames_ok: int = 0,
    reject_reasons: list[str] | None = None,
    raw_len: int = 0,
    tlv_count: int = 6,
    depth: int = 2,
    ttfb_ms: float = 0.0,
) -> dict[str, Any]:
    """登记一次解码事件：更新有界计量并写一行看板快照。

    返回事件、累计计数、绿闸结论与真实 RSS。调用方应自行兜底异常，遥测绝不
    允许阻断解码/入册主链路。
    """
    event = meter.record(
        source=source,
        frames_ok=frames_ok,
        reject_reasons=reject_reasons,
        raw_len=raw_len,
        tlv_count=tlv_count,
        depth=depth,
        ttfb_ms=ttfb_ms,
    )
    budget_blockers = batch_budget_blockers(event)
    row_green = (
        not budget_blockers
        and event["dict_oob"] == 0
        and event["rejects"] == 0
    )
    counts = cumulative_counts(conn)
    conn.execute(
        """
        INSERT INTO memory_stability_log (
          captured_at, decode_heap_kb, peak_heap_kb, samples_decoded,
          rejects_count, budget_green, ttfb_ms, notes
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            now_text(),
            event["heap_kb"],
            event["peak_kb"],
            max(0, counts["official_total"] + counts["reject_total"]),
            counts["reject_total"],
            1 if row_green else 0,
            event["ttfb_ms"] or 0.0,
            f"telemetry:{source}",
        ),
    )
    green, blockers = green_gate(stored_green=row_green, event=event)
    return {
        "event": event,
        "counts": counts,
        "green": green,
        "blockers": blockers,
        "process_rss_kb": process_rss_kb(),
        "rss_limit_kb": PROCESS_RSS_LIMIT_KB,
    }


def outcome_label(event: dict[str, Any] | None) -> str:
    if not event:
        return "尚无批次"
    if int(event.get("dict_oob", 0) or 0):
        return "字典引用越界·已拦截"
    if int(event.get("rejects", 0) or 0):
        return "畸形拒收"
    if int(event.get("frames_ok", 0) or 0) > 0:
        return "齐套解码"
    return "空批次"


def live_board_block(conn) -> dict[str, Any]:
    """叠加到 /perf/snapshot 的实时三面信号（计数、计量、RSS、绿闸）。"""
    counts = cumulative_counts(conn)
    state = meter.state()
    event = state.get("last_batch")
    row = one(conn, "SELECT budget_green FROM memory_stability_log ORDER BY id DESC LIMIT 1")
    stored_green = bool(row["budget_green"]) if row is not None else False
    green, blockers = green_gate(stored_green=stored_green, event=event)
    rss = process_rss_kb()
    return {
        "meter": state,
        "counts": counts,
        "dict_oob_total": counts["dict_oob_reject"] + counts["dict_oob_draft"],
        "dict_oob_rejects": counts["dict_oob_reject"],
        "dict_oob_drafts": counts["dict_oob_draft"],
        "last_batch_outcome": outcome_label(event),
        "process_rss_kb": rss,
        "rss_limit_kb": PROCESS_RSS_LIMIT_KB,
        "memory_ok": rss <= PROCESS_RSS_LIMIT_KB,
        "live_green": green,
        "green_blockers": blockers,
        "limits": {
            "decode_heap_kb": DECODE_HEAP_LIMIT_KB,
            "peak_heap_kb": PEAK_HEAP_LIMIT_KB,
            "ttfb_ms": TTFB_LIMIT_MS,
            "process_rss_kb": PROCESS_RSS_LIMIT_KB,
        },
    }
