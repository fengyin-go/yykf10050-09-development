"""本地文本分类模型：规则按模型版本固化，评估可凭规则快照重跑。

每个风险模型版本携带一份规则内容（级别关键词 + 复核阈值），
条款抽取采用当前启用版本的规则；凭据里保存规则快照，
旧版本下线后仍能按原规则重跑出原等级。
"""
from __future__ import annotations

from typing import Any

DEFAULT_RULES: dict[str, Any] = {
    "级别关键词": {
        "高": ["违约金", "解除权", "赔偿", "单方终止", "不可撤销", "连带责任", "无条件"],
        "中": ["修改", "变更", "调整", "延期", "补充", "协商", "另行约定"],
        "低": ["确认", "通知", "送达", "备案", "登记", "附件"],
    },
    "复核阈值": 0.6,
}


def normalize_rules(raw: Any) -> dict[str, Any]:
    """把存储的规则内容整理成可执行结构；内容缺失或非法时回退到内置规则。"""
    if isinstance(raw, dict):
        keywords = raw.get("级别关键词")
        if isinstance(keywords, dict) and keywords:
            levels = {
                str(level): [str(word) for word in words if str(word).strip()]
                for level, words in keywords.items()
                if isinstance(words, (list, tuple))
            }
            levels = {level: words for level, words in levels.items() if words}
            if levels:
                try:
                    threshold = float(raw.get("复核阈值", DEFAULT_RULES["复核阈值"]))
                except (TypeError, ValueError):
                    threshold = DEFAULT_RULES["复核阈值"]
                return {"级别关键词": levels, "复核阈值": threshold}
    return {
        "级别关键词": {level: list(words) for level, words in DEFAULT_RULES["级别关键词"].items()},
        "复核阈值": DEFAULT_RULES["复核阈值"],
    }


def classify(text: str, rules: Any = None) -> dict[str, Any]:
    normalized = normalize_rules(rules)
    lowered = text.lower()
    scores: dict[str, int] = {}
    for category, words in normalized["级别关键词"].items():
        score = sum(1 for word in words if word.lower() in lowered)
        if score > 0:
            scores[category] = score
    if not scores:
        return {"category": "未知", "confidence": 0.0}
    total = sum(scores.values())
    best = max(scores, key=scores.get)
    return {"category": best, "confidence": round(scores[best] / total, 3)}


def should_review(confidence: float, rules: Any = None) -> bool:
    return confidence < normalize_rules(rules)["复核阈值"]
