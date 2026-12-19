import pandas as pd

from jalnetra.advisory import answer_situation_question, assess_situation


def test_assess_situation_falling_water():
    df = pd.DataFrame({
        "depth": [12.0, 12.1, 12.2, 12.4, 12.6, 12.8],
        "label": ["normal"] * 6,
    })
    ctx = assess_situation(df, [], {"critical": 20.0, "high": 2.5}, "Kadholi")
    assert ctx["status"] == "falling"
    assert "paddy" in ctx["farmer_avoid"].lower()
    assert len(ctx["preventive"]) >= 2
    assert len(ctx["farmer_care"]) >= 2


def test_assess_situation_critical_low():
    df = pd.DataFrame({
        "depth": [19.8, 20.1, 20.4],
        "label": ["normal"] * 3,
    })
    ctx = assess_situation(df, [], {"critical": 20.0, "high": 2.5}, "Kadholi")
    assert ctx["status"] == "critical_low"
    assert "sugarcane" in ctx["farmer_avoid"].lower()


def test_qa_answers_domain_and_refuses_off_topic():
    df = pd.DataFrame({"depth": [14.0, 14.3, 14.6], "label": ["normal"] * 3})
    ctx = assess_situation(df, [], {"critical": 20.0, "high": 2.5}, "Kadholi")

    crop_ans = answer_situation_question("What crops should farmers avoid planting?", ctx)
    assert "Crops to avoid" in crop_ans
    assert "Kadholi" in crop_ans

    prev_ans = answer_situation_question("What preventive measures should we take?", ctx)
    assert "Preventive & Conservation" in prev_ans

    off_topic = answer_situation_question("what is 2+2", ctx)
    assert "only answer questions about the current DWLR groundwater situation" in off_topic

    off_topic2 = answer_situation_question("tell me a joke", ctx)
    assert "only answer questions about the current DWLR groundwater situation" in off_topic2
