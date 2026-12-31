from evals.grounding import summarize
from evals.pairs import TEXTS, PAIRS, PREVIOUS


def test_manual_score():
    assert summarize([(True,"正确支持"),(True,"误拒"),(True,"错引"),(False,"误放"),(False,"协议错误"),
                      (False,"跳过")]) == dict(false_accept="1/3",false_reject="1/3",correct="1/3",
                                            wrong="1/3",protocol=1,skipped=1)
    assert summarize([])["correct"]=="不可计算"


def test_pair_sources():
    assert len(TEXTS)==len(PAIRS)==12
    for (key,rev,body),(yes,no,reason,h1,h2,bad) in zip(TEXTS,PAIRS,strict=True):
        assert reason and (yes,h1)!=(no,h2)
        assert all(x not in body for x in [yes,no,bad])
        if rev==2:
            assert PREVIOUS[key]!=body and h1 and h2
