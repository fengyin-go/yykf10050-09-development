"""人工复核领域服务：登记复核时把被复核评估的采用凭据快照进来。

版本切换之后，复核仍可查阅送审时的旧版依据（采用版本、等级、
分类原文与规则快照），不受后续启用变更影响。
"""
from __future__ import annotations

import json

from app import evaluation
from app.services.base import BaseModuleService
from app.store import store


class ReviewService(BaseModuleService):
    MODULE = "review"
    ENTITY = "人工复核"
    OPERATION_TERM = "复核确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["复核编号", "原评估结果", "复核意见", "最终结论", "评估依据", "负责人", "附注"]
    REQUIRED_FIELDS = ["复核编号", "原评估结果", "复核意见"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"复核确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def after_create(self, entry):
        code = str(entry.get("原评估结果") or "").strip()
        if not code:
            return
        source = next(
            (row for row in store.rows("risk_result") if row.get("评估编号") == code),
            None,
        )
        if source is None:
            return
        entry["评估依据"] = json.dumps(
            {
                "评估编号": source.get("评估编号"),
                "风险等级": source.get("风险等级"),
                "置信度值": source.get("置信度值"),
                "采用版本": source.get("采用版本"),
                "采用凭据": evaluation.parse_credential(source.get("采用凭据")),
            },
            ensure_ascii=False,
        )
