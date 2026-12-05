# 版本切换与评估采用凭据：上线动作、在途冲突、复核依据、凭据重跑。
import json

import pytest

from app import evaluation
from app.model import classify
from app.services import SERVICES
from app.store import store

# 只命中「解除权」一个关键词，两个版本分别给出高/中，便于核对。
CLAUSE_TEXT = "守约方有权行使解除权。"

RULES_OLD = json.dumps({
    "级别关键词": {
        "高": ["解除权", "赔偿"],
        "中": ["变更", "协商"],
        "低": ["通知", "备案"],
    },
    "复核阈值": 0.6,
}, ensure_ascii=False)

RULES_NEW = json.dumps({
    "级别关键词": {
        "高": ["赔偿"],
        "中": ["解除权", "变更", "协商"],
        "低": ["通知", "备案"],
    },
    "复核阈值": 0.6,
}, ensure_ascii=False)


def _make_model(tag, version, rules):
    svc = SERVICES["risk_model"]
    entry, missing = svc.create_entry({
        "模型版本": version,
        "训练样本": f"样本集{tag}",
        "准确率值": "0.9",
        "部署日期": "2026-12-05",
        "规则内容": rules,
        "负责人": "算法组",
        "附注": "",
    })
    assert not missing
    return entry


def _enable(entry_id, action="启用上线"):
    entry, message = SERVICES["risk_model"].run_action(entry_id, action)
    assert entry is not None, message
    return entry


def _register_clause(code, text=CLAUSE_TEXT):
    entry, missing = SERVICES["clause"].create_entry({
        "条款编号": code,
        "条款内容": text,
        "条款分类": "解除",
        "关联合同": "CONT-T",
        "负责人": "法务",
        "附注": "",
    })
    assert not missing
    return entry


def _latest_result(clause_code):
    rows = [row for row in store.rows("risk_result") if row.get("条款编号") == clause_code]
    assert rows, f"条款 {clause_code} 没有写出风险评估"
    return rows[-1]


@pytest.fixture()
def model_pair():
    """每个用例一对独立版本：旧版解除权为高、预备版为中。"""
    tag = id(object()) % 100000
    old = _make_model(tag, f"RM-{tag}-旧版", RULES_OLD)
    new = _make_model(tag, f"RM-{tag}-预备版", RULES_NEW)
    return old, new


class TestVersionSwitch:
    def test_same_text_graded_by_each_enabled_version(self, model_pair):
        """同一段文本先后在两版启用后登记，分别核对等级和版本号。"""
        old, new = model_pair
        _enable(old["id"])
        _register_clause("CLAU-SW-A")
        first = _latest_result("CLAU-SW-A")
        assert first["风险等级"] == "高"
        assert first["采用版本"] == old["模型版本"]
        assert first["status"] == "草稿"
        credential = evaluation.parse_credential(first["采用凭据"])
        assert credential["分类原文"] == CLAUSE_TEXT
        assert credential["启用序号"] == credential["写出时启用序号"]

        _enable(new["id"])
        # 切换后旧版自动转入已停用
        assert SERVICES["risk_model"].get_entry(old["id"])["status"] == "已停用"
        _register_clause("CLAU-SW-B")
        second = _latest_result("CLAU-SW-B")
        assert second["风险等级"] == "中"
        assert second["采用版本"] == new["模型版本"]
        assert second["status"] == "草稿"

    def test_switch_mid_evaluation_marks_reevaluable(self, model_pair):
        """评估过程中切换版本：写出清楚的可重评状态，不混用两套规则。"""
        old, new = model_pair
        _enable(old["id"])

        def switch_mid_flight():
            SERVICES["risk_model"].run_action(new["id"], "启用上线")

        evaluation.MID_EVAL_HOOK = switch_mid_flight
        try:
            _register_clause("CLAU-SW-MID")
        finally:
            evaluation.MID_EVAL_HOOK = None

        result = _latest_result("CLAU-SW-MID")
        assert result["status"] == "待重评"
        # 凭据记录实际分类所用版本（旧版），并留下切换痕迹
        assert result["采用版本"] == old["模型版本"]
        credential = evaluation.parse_credential(result["采用凭据"])
        assert credential["启用序号"] != credential["写出时启用序号"]

        # 待重评不能送审，重评后按当前启用版本重算新评估
        denied, message = SERVICES["risk_result"].run_action(result["id"], "提交确认")
        assert denied is None and "重评" in message
        fresh, message = SERVICES["risk_result"].run_action(result["id"], "重评")
        assert fresh["status"] == "草稿"
        assert fresh["风险等级"] == "中"
        assert fresh["采用版本"] == new["模型版本"]
        assert SERVICES["risk_result"].get_entry(result["id"])["status"] == "已重评"
        confirmed, _ = SERVICES["risk_result"].run_action(fresh["id"], "提交确认")
        assert confirmed is not None and confirmed["status"] == "待确认"

    def test_review_keeps_old_basis_after_switch(self, model_pair):
        """旧版判定送进人工复核后再切换：复核仍可查阅旧版依据，下一份条款采用新版。"""
        old, new = model_pair
        _enable(old["id"])
        _register_clause("CLAU-SW-REV")
        result = _latest_result("CLAU-SW-REV")
        review, missing = SERVICES["review"].create_entry({
            "复核编号": "REVI-SW-1",
            "原评估结果": result["评估编号"],
            "复核意见": "解除权等级存疑",
            "最终结论": "",
            "负责人": "法务",
            "附注": "",
        })
        assert not missing

        _enable(new["id"])

        basis = json.loads(SERVICES["review"].get_entry(review["id"])["评估依据"])
        assert basis["采用版本"] == old["模型版本"]
        assert basis["风险等级"] == "高"
        assert basis["采用凭据"]["分类原文"] == CLAUSE_TEXT
        assert "解除权" in basis["采用凭据"]["规则快照"]["级别关键词"]["高"]

        _register_clause("CLAU-SW-REV2")
        following = _latest_result("CLAU-SW-REV2")
        assert following["采用版本"] == new["模型版本"]
        assert following["风险等级"] == "中"

    def test_rerun_from_credential_reproduces_level(self, model_pair):
        """回查评估采用凭据的原文和规则，重跑得到原等级，切换后依然成立。"""
        old, new = model_pair
        _enable(old["id"])
        _register_clause("CLAU-SW-RERUN")
        result = _latest_result("CLAU-SW-RERUN")

        credential = evaluation.parse_credential(result["采用凭据"])
        again = classify(credential["分类原文"], credential["规则快照"])
        assert again["category"] == result["风险等级"] == "高"

        verified, message = SERVICES["risk_result"].run_action(result["id"], "重跑核验")
        assert verified is not None and "一致" in message

        # 版本切换后，凭据里的规则快照仍能重跑出原等级
        _enable(new["id"])
        verified, message = SERVICES["risk_result"].run_action(result["id"], "重跑核验")
        assert verified is not None and "一致" in message

    def test_restore_retired_version_in_same_entry(self, model_pair):
        """启用变更与恢复在同一业务入口办理：已停用版本可恢复启用。"""
        old, new = model_pair
        _enable(old["id"])
        _enable(new["id"])
        assert SERVICES["risk_model"].get_entry(old["id"])["status"] == "已停用"

        # 启用中版本不能走恢复，已停用版本不能走上线
        denied, message = SERVICES["risk_model"].run_action(new["id"], "恢复启用")
        assert denied is None and "已停用" in message
        denied, message = SERVICES["risk_model"].run_action(old["id"], "启用上线")
        assert denied is None and "草稿或预备" in message

        restored = _enable(old["id"], "恢复启用")
        assert restored["status"] == "启用中"
        assert SERVICES["risk_model"].get_entry(new["id"])["status"] == "已停用"

        _register_clause("CLAU-SW-RESTORE")
        result = _latest_result("CLAU-SW-RESTORE")
        assert result["采用版本"] == old["模型版本"]
        assert result["风险等级"] == "高"
