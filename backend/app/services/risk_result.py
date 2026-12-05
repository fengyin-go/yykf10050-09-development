"""风险评估领域服务：评估采用凭据随记录保存。

- 待重评：评估跨越启用时点写出，规则依据不完整，不能送审，需先重评；
- 重跑核验：按凭据中的分类原文与规则快照复算，校验是否仍得原等级；
- 重评：阈值或规则范围调整后，按当前启用版本重算出新评估，
  旧记录转入已重评并保留依据。
"""
from __future__ import annotations

from typing import Any

from app import evaluation
from app.model import classify, should_review
from app.services.base import BaseModuleService
from app.store import store


class RiskResultService(BaseModuleService):
    MODULE = "risk_result"
    ENTITY = "风险评估"
    OPERATION_TERM = "评估确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["评估编号", "条款编号", "风险等级", "置信度值", "采用版本", "采用凭据", "负责人", "附注"]
    REQUIRED_FIELDS = ["评估编号", "条款编号", "风险等级"]
    STATUS_ORDER = ["草稿", "待重评", "待确认", "已确认", "已重评", "已撤回"]
    ACTION_RULES = {
        "评估确认": "已确认",
        "提交确认": "待确认",
        "重评": "已重评",
        "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action == "重跑核验":
            return self._rerun(entry_id)
        if action == "重评":
            return self._reevaluate(entry_id)
        entry = store.find(self.MODULE, entry_id)
        if entry is not None and entry.get("status") == "待重评" and action in ("提交确认", "评估确认"):
            return None, "该评估跨越版本切换写出，规则依据不完整，请先重评再送审"
        return super()._run_action(entry_id, action)

    def _rerun(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        credential = evaluation.parse_credential(entry.get("采用凭据"))
        text = str(credential.get("分类原文") or "")
        rules = credential.get("规则快照")
        if not text.strip() or not isinstance(rules, dict):
            return None, "评估采用凭据不完整，缺少分类原文或规则快照，无法重跑"
        result = classify(text, rules)
        origin = str(entry.get("风险等级") or "")
        consistent = result["category"] == origin
        entry["附注"] = f"重跑核验：{result['category']}，与原等级{'一致' if consistent else '不一致'}"
        return entry, (
            f"凭据重跑得到等级 {result['category']}，"
            f"与原等级 {origin} {'一致' if consistent else '不一致'}"
        )

    def _reevaluate(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("status") in ("已重评", "已撤回"):
            return None, f"评估 {entry.get('评估编号')} 已终结，不能重评"
        credential = evaluation.parse_credential(entry.get("采用凭据"))
        text = str(credential.get("分类原文") or "")
        if not text.strip():
            return None, "评估采用凭据缺少分类原文，无法重评"
        token = evaluation.begin_evaluation()
        result = classify(text, token.rules)
        rows = store.rows(self.MODULE)
        rid = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        fresh = {
            "id": rid,
            "评估编号": f"RS-{rid}",
            "条款编号": entry.get("条款编号", ""),
            "风险等级": result["category"],
            "置信度值": str(result["confidence"]),
            "采用版本": token.version,
            "采用凭据": evaluation.build_credential(
                text, token, evaluation.current_generation()),
            "负责人": entry.get("负责人", ""),
            "附注": f"重评自 {entry.get('评估编号')}",
            "status": "草稿",
            "pending": True,
            "abnormal": should_review(result["confidence"], token.rules),
        }
        rows.append(fresh)
        entry["status"] = "已重评"
        entry["pending"] = False
        return fresh, (
            f"已按当前启用版本 {token.version} 重算为新评估 {fresh['评估编号']}，"
            "旧记录保留依据"
        )
