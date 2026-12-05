"""条款抽取领域服务：登记条款时按当前启用模型版本分类。

评估采用凭据（实际分类所用原文、采用版本、规则快照）随风险评估
一并写出；评估跨越启用时点的，结果标记为「待重评」，不混用两套规则。
"""
from __future__ import annotations

from typing import Any

from app import evaluation
from app.services.base import BaseModuleService
from app.store import store


class ClauseService(BaseModuleService):
    MODULE = "clause"
    ENTITY = "条款"
    OPERATION_TERM = "条款确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["条款编号", "条款内容", "条款分类", "关联合同", "负责人", "附注"]
    REQUIRED_FIELDS = ["条款编号", "条款内容", "条款分类"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"条款确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        text = str(values.get("条款内容") or "")
        # 评估在写事务外开始：版本令牌先于分类取得，写出前再核对启用序号，
        # 上线切换撞上在途分类时能被检出，而不是静默混用两套规则。
        outcome = evaluation.evaluate_text(text) if text.strip() else None
        with store.edit(self.MODULE, "risk_result"):
            entry, missing = self._create_entry(values)
            if entry is not None and outcome is not None:
                self._write_evaluation(entry, outcome)
            return entry, missing

    def _write_evaluation(self, entry: dict[str, Any], outcome: dict[str, Any]) -> None:
        token: evaluation.EvaluationToken = outcome["token"]
        write_generation = evaluation.current_generation()
        switched = write_generation != token.generation
        rows = store.rows("risk_result")
        rid = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        rows.append({
            "id": rid,
            "评估编号": f"RS-{rid}",
            "条款编号": entry.get("条款编号", ""),
            "风险等级": outcome["category"],
            "置信度值": str(outcome["confidence"]),
            "采用版本": token.version,
            "采用凭据": evaluation.build_credential(
                str(entry.get("条款内容") or ""), token, write_generation),
            "负责人": entry.get("负责人", ""),
            "附注": "评估跨越版本切换，需重评后再送审" if switched else "",
            "status": "待重评" if switched else "草稿",
            "pending": True,
            "abnormal": bool(outcome["need_review"] or switched),
        })
