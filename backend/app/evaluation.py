"""评估采用凭据与版本切换冲突处理。

条款抽取登记时按当前启用的模型版本分类，并把实际分类所用的
原文、采用版本与规则快照记入评估采用凭据，后续办理据此判断
哪些已送审结果仍能继续。

启用切换与在途分类请求的冲突约定：
- 评估开始时取一次启用版本令牌（版本号 + 规则 + 启用序号）；
- 分类执行完毕、结果写出前再核对一次启用序号；
- 序号不一致说明该评估跨越了启用时点，标记为「待重评」，
  不混用两套规则，重评出新评估后才能送审；旧记录保留依据。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

from app.model import classify, normalize_rules, should_review
from app.store import store

ACTIVE_STATUS = "启用中"
GENERATION_FIELD = "启用序号"
FALLBACK_VERSION = "内置规则"

# 测试缝：评估执行中途（分类完成、结果尚未写出）调用的钩子，
# 用来复现「上线切换撞上在途分类请求」；正常运行时为空。
MID_EVAL_HOOK: Callable[[], None] | None = None


@dataclass(frozen=True)
class EvaluationToken:
    """一次评估开始时所采用的模型版本令牌。"""

    version: str
    generation: int
    rules: dict[str, Any]


def active_model() -> dict[str, Any] | None:
    rows = [row for row in store.rows("risk_model") if row.get("status") == ACTIVE_STATUS]
    if not rows:
        return None
    return max(rows, key=lambda row: int(row.get(GENERATION_FIELD) or 0))


def current_generation() -> int:
    model = active_model()
    return int(model.get(GENERATION_FIELD) or 0) if model else 0


def parse_model_rules(model: dict[str, Any] | None) -> dict[str, Any]:
    raw = (model or {}).get("规则内容")
    if isinstance(raw, str) and raw.strip():
        try:
            return normalize_rules(json.loads(raw))
        except json.JSONDecodeError:
            pass
    if isinstance(raw, dict):
        return normalize_rules(raw)
    return normalize_rules(None)


def begin_evaluation() -> EvaluationToken:
    model = active_model()
    if model is None:
        return EvaluationToken(version=FALLBACK_VERSION, generation=0, rules=normalize_rules(None))
    return EvaluationToken(
        version=str(model.get("模型版本") or FALLBACK_VERSION),
        generation=int(model.get(GENERATION_FIELD) or 0),
        rules=parse_model_rules(model),
    )


def evaluate_text(text: str) -> dict[str, Any]:
    """分类一次：先取令牌再执行，写出前的窗口留给切换冲突检测。"""
    token = begin_evaluation()
    result = classify(text, token.rules)
    if MID_EVAL_HOOK is not None:
        MID_EVAL_HOOK()
    return {
        "token": token,
        "category": result["category"],
        "confidence": result["confidence"],
        "need_review": should_review(result["confidence"], token.rules),
    }


def build_credential(text: str, token: EvaluationToken, write_generation: int) -> str:
    """评估采用凭据：实际分类所用原文、采用版本、规则快照与启用序号。"""
    return json.dumps(
        {
            "分类原文": text,
            "采用版本": token.version,
            "启用序号": token.generation,
            "写出时启用序号": write_generation,
            "规则快照": token.rules,
        },
        ensure_ascii=False,
    )


def parse_credential(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}
