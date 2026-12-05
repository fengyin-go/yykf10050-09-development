"""风险模型领域服务：模型版本按「草稿→预备→启用中→已停用」流转。

启用变更（启用上线）与恢复（恢复启用）在同一业务入口办理；
任一时刻只有一个启用中版本，启用新版本时旧版本自动转入已停用。
条款抽取始终采用当前启用中版本的规则内容。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class RiskModelService(BaseModuleService):
    MODULE = "risk_model"
    ENTITY = "风险模型"
    OPERATION_TERM = "启用上线"
    ACTION_HOLD = None
    LIST_FIELDS = ["模型版本", "训练样本", "准确率值", "部署日期", "规则内容", "负责人", "附注"]
    REQUIRED_FIELDS = ["模型版本", "训练样本", "准确率值"]
    STATUS_ORDER = ["草稿", "预备", "启用中", "已停用"]
    ACTION_RULES = {
        "提交预备": "预备",
        "启用上线": "启用中",
        "恢复启用": "启用中",
        "停用版本": "已停用",
    }
    NEGATIVE_ACTIONS = []

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action in ("启用上线", "恢复启用"):
            return self._switch_active(entry_id, action)
        return super()._run_action(entry_id, action)

    def _switch_active(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        status = entry.get("status")
        if action == "启用上线" and status not in ("草稿", "预备"):
            return None, f"仅草稿或预备版本可启用上线，当前状态：{status}"
        if action == "恢复启用" and status != "已停用":
            return None, f"仅已停用版本可恢复启用，当前状态：{status}"
        rows = store.rows(self.MODULE)
        retired = [
            row for row in rows
            if row["id"] != entry_id and row.get("status") == "启用中"
        ]
        for row in retired:
            row["status"] = "已停用"
            row["pending"] = False
        generation = max((int(row.get("启用序号") or 0) for row in rows), default=0) + 1
        entry["启用序号"] = generation
        entry["status"] = "启用中"
        entry["pending"] = False
        entry["abnormal"] = False
        message = (
            f"风险模型已{action}，当前启用版本：{entry.get('模型版本')}"
            f"（启用序号 {generation}）"
        )
        if retired:
            names = "、".join(str(row.get("模型版本")) for row in retired)
            message += f"；已停用旧版本：{names}"
        return entry, message
