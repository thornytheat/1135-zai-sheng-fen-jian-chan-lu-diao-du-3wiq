from datetime import datetime, timezone

from sortyield.blend_feed.contracts import BlendRules, Dispatch, FeedStock, Receiver, switch
from sortyield.blend_feed.diagnostics import report
from sortyield.blend_feed.engine import plan
from sortyield.blend_feed.service import evidence, sheet_evidence, sheet_view
from sortyield.yield_forecast.contracts import Curve

NOW = datetime(2026, 11, 20, tzinfo=timezone.utc)


def curve(material="PET"):
    return Curve(
        material,
        center=(7.6, 0.05, 0.05, 0.0),
        scale=(1.0, 0.1, 0.1, 1.0),
        limits=((6.0, 9.5), (0.0, 0.2), (0.0, 0.2), (0.0, 1.0)),
        params=(0.0, 0.0, 0.0, 0.0),
        rate=0.85,
        loss_radius=0.05,
        count=40,
        validation=10,
    )


def sheet():
    stock = FeedStock("S1", "PET", "光选线", 1000, 0.10, 0.03, 3, 1.0, NOW, 0.80)
    slot = Receiver("R1", "PET", "光选线", 2000, 0.02, 0.02, 3, "BN-1")
    stage = plan([stock], [slot], {"PET": curve()}, BlendRules(), {"BN-1": 1_000_000})
    return stage


def test_evidence_reports_released_and_held_sources():
    stage = sheet()
    report = evidence(stage)
    assert report["records"][0]["投入量（kg）"] == 800
    assert report["records"][0]["未分配（kg）"] == 0
    assert report["records"][0]["残渣（kg）"] == 200
    assert report["承接批"][0]["回掺后（kg）"] == 2800


def test_sheet_view_reports_only_confirmed_mass():
    stage = sheet()
    dispatch = switch(Dispatch(None, 0), stage)
    view = sheet_view(stage, dispatch)
    assert view["确认投入（kg）"] == 0
    assert view["确认来源批"] == []
    stage_evidence = sheet_evidence(stage, dispatch)
    assert set(stage_evidence).issuperset({"records", "凭证", "验收线"})


def test_diagnostics_keeps_counts_conserved():
    stage = sheet()
    dispatch = switch(Dispatch(None, 0), stage)
    result = report(sheet_evidence(stage, dispatch))
    assert result["有效"] + result["未知"] == len(evidence(stage)["records"])
    assert result["有效"] == len(evidence(stage)["records"])
    assert result["未知"] == 0
    assert result["关注"] == 0
