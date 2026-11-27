from dataclasses import replace
from datetime import datetime, timezone

import pytest

from sortyield.blend_feed.contracts import (
    BlendRules,
    Dispatch,
    FeedStock,
    Receiver,
    SourceState,
    confirm,
    switch,
)
from sortyield.blend_feed.engine import cast, inside, plan, settle

NOW = datetime(2026, 11, 20, tzinfo=timezone.utc)


def stock(lot="S1", material="PET", kg=1000, impurity=0.10, moisture=0.03,
          slices=3, coverage=1.0, lower=0.80, observed=NOW):
    return FeedStock(lot, material, "光选线", kg, impurity, moisture, slices,
                     coverage, observed, lower)


def receiver(lot="R1", material="PET", kg=2000, impurity=0.02, moisture=0.02,
             slices=3, bunker="BN-1"):
    return Receiver(lot, material, "光选线", kg, impurity, moisture, slices, bunker)


def synthetic_curve(material="PET", center_kg=2000):
    """A flat box model: predictable and wide enough for small tests."""
    return __import__("sortyield.yield_forecast.contracts", fromlist=["Curve"]).Curve(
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


def test_mixture_weights_impurity_and_moisture_by_mass():
    rules = BlendRules()
    mixture = cast(receiver(), stock(), 1000, synthetic_curve(), rules)
    assert mixture.kg == 3000
    assert mixture.impurity == pytest.approx((2000 * 0.02 + 1000 * 0.10) / 3000)


def test_blend_that_crosses_impurity_line_is_rejected():
    rules = BlendRules(impurity_upper=0.04)
    mixture = cast(receiver(), stock(), 1000, synthetic_curve(), rules)
    assert mixture.impurity > rules.impurity_upper
    assert not inside(mixture, rules)


def test_out_of_support_blend_reports_no_yield():
    # TRAP-44: a mixture outside historical support must not publish a number.
    rules = BlendRules()
    curve = synthetic_curve()
    huge = replace(stock(), kg=10_000_000)
    mixture = cast(receiver(), huge, 5_000_000, curve, rules)
    assert mixture.rate is None and mixture.notice == "料批超出训练支撑"
    assert not inside(mixture, rules)


def test_source_without_all_three_strata_never_enters_sheet():
    rules = BlendRules()
    partial = stock(slices=1, coverage=1 / 3)
    sheet = plan([partial], [receiver()], {"PET": synthetic_curve()}, rules, {"BN-1": 1_000_000})
    line = sheet.sources[0]
    assert line.state == SourceState.MISSING_STRATA
    assert line.charged_kg == 0
    assert sheet.charges == ()


def test_source_without_same_material_receiver_is_held():
    rules = BlendRules()
    curve = synthetic_curve("HDPE")
    sheet = plan([stock(material="HDPE")], [receiver(material="PET")],
                 {"HDPE": curve, "PET": synthetic_curve()}, rules, {"BN-1": 1_000_000})
    assert sheet.sources[0].state == SourceState.NO_MATERIAL_MATCH


def test_weighbill_closes_into_charge_leftover_and_residue():
    # TRAP-10: exact integer-kg conservation per source against its weighbill.
    rules = BlendRules()
    curve = synthetic_curve()
    sheet = plan([stock(kg=1000, lower=0.80)], [receiver()], {"PET": curve},
                 rules, {"BN-1": 1_000_000})
    line = sheet.sources[0]
    assert (line.charged_kg, line.leftover_kg, line.residue_kg) == (800, 0, 200)
    assert line.charged_kg + line.leftover_kg + line.residue_kg == line.weighbill_kg


def test_partial_absorption_keeps_unassigned_product():
    rules = BlendRules()
    curve = synthetic_curve()
    sheet = plan([stock(kg=1000, lower=0.80)], [receiver()], {"PET": curve},
                 rules, {"BN-1": 400})
    line = sheet.sources[0]
    assert line.state == SourceState.PARTIAL
    assert line.charged_kg == 400
    assert line.leftover_kg == 400
    assert line.charged_kg + line.leftover_kg + line.residue_kg == 1000


def test_source_outside_support_is_held_not_released():
    rules = BlendRules()
    curve = synthetic_curve()
    held = replace(stock(), notice="料批超出训练支撑")
    sheet = plan([held], [receiver()], {"PET": curve}, rules, {"BN-1": 1_000_000})
    line = sheet.sources[0]
    assert line.state == SourceState.OUT_OF_SUPPORT
    assert (line.charged_kg, line.leftover_kg, line.residue_kg) == (0, 1000, 0)


def test_oldest_source_is_released_first():
    rules = BlendRules()
    curve = synthetic_curve()
    newer = stock("S-new", observed=datetime(2026, 11, 22, tzinfo=timezone.utc))
    older = stock("S-old", observed=datetime(2026, 11, 18, tzinfo=timezone.utc))
    sheet = plan([newer, older], [receiver()], {"PET": curve}, rules, {"BN-1": 800})
    assert sheet.sources[0].source == "S-old"
    assert sheet.sources[0].charged_kg == 800
    assert sheet.sources[1].charged_kg == 0


def test_bunker_spare_caps_the_dose():
    rules = BlendRules()
    curve = synthetic_curve()
    sheet = plan([stock()], [receiver()], {"PET": curve}, rules, {"BN-1": 250})
    assert sheet.sources[0].charged_kg == 250


def test_receiver_lines_never_cross_after_blend():
    rules = BlendRules()
    curve = synthetic_curve()
    sheet = plan([stock()], [receiver()], {"PET": curve}, rules, {"BN-1": 1_000_000})
    for row in sheet.receivers:
        assert row.upper_impurity <= rules.impurity_upper
        assert row.moisture <= rules.max_moisture
        assert row.lower >= rules.min_yield


def test_duplicate_sources_are_rejected():
    rules = BlendRules()
    curve = synthetic_curve()
    with pytest.raises(ValueError):
        plan([stock(), stock()], [receiver()], {"PET": curve}, rules, {"BN-1": 1})


def test_confirming_the_same_source_twice_does_not_double_count():
    rules = BlendRules()
    curve = synthetic_curve()
    sheet = plan([stock()], [receiver()], {"PET": curve}, rules, {"BN-1": 1_000_000})
    dispatch = switch(Dispatch(None, 0), sheet)
    once = confirm(dispatch, "S1")
    twice = confirm(once, "S1")
    assert once.confirmed_kg == twice.confirmed_kg == 800
    assert "未重复计入" in twice.last_error


def test_failed_switch_keeps_previous_sheet():
    rules = BlendRules()
    curve = synthetic_curve()
    sheet = plan([stock()], [receiver()], {"PET": curve}, rules, {"BN-1": 1_000_000})
    current = switch(Dispatch(None, 0), sheet)
    failed = switch(current, None)
    assert failed.sheet == current.sheet and failed.version == current.version
    assert "切换失败" in failed.last_error


def test_raising_switch_keeps_previous_sheet():
    rules = BlendRules()
    curve = synthetic_curve()
    sheet = plan([stock()], [receiver()], {"PET": curve}, rules, {"BN-1": 1_000_000})
    current = switch(Dispatch(None, 0), sheet)

    def broken():
        raise RuntimeError("boom")

    failed = switch(current, broken)
    assert failed.sheet == current.sheet and failed.version == current.version


def test_settle_counts_each_confirmed_source_once():
    rules = BlendRules()
    curve = synthetic_curve()
    sheet = plan([stock()], [receiver()], {"PET": curve}, rules, {"BN-1": 1_000_000})
    assert settle(sheet, ["S1", "S1", "S1"]) == (("S1",), 800)
