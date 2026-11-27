from sortyield.pipeline import run

RULES = None


def feed_sheet(result):
    return result["feed_sheet"]


def test_sheet_lists_only_same_material_three_layer_sources():
    result = run(18)
    sources = feed_sheet(result)["records"]
    listed = [row for row in sources if row["状态"] in ("已排入投料单", "部分排入")]
    held = [row for row in sources if row["状态"] not in ("已排入投料单", "部分排入")]
    assert listed and held
    # Missing-strata batches never enter the sheet.
    for row in held:
        assert row["投入量（kg）"] == 0


def test_every_source_closes_against_its_weighbill():
    # TRAP-10: charged + leftover + residue == the original weighbill, per lot.
    for capacity in (1, 6, 18, 35, 100):
        for row in feed_sheet(run(capacity))["records"]:
            assert (
                row["投入量（kg）"] + row["未分配（kg）"] + row["残渣（kg）"]
                == row["原磅单（kg）"]
            )


def test_blended_receivers_stay_inside_quality_lines():
    result = run(18)
    rules = feed_sheet(result)["验收线"]
    for row in feed_sheet(result)["承接批"]:
        assert row["杂质上界"] <= rules["杂质上界"]
        assert row["水分"] <= rules["水分上限"]
        if row["产率下界"] is not None:
            assert row["产率下界"] >= rules["产率下界"]


def test_more_capacity_never_releases_less_stock_than_a_tighter_shift():
    tight = run(1)["feed_sheet"]
    loose = run(100)["feed_sheet"]
    bound_tight = {row["来源批"]: row["投入量（kg）"] for row in tight["records"]}
    bound_loose = {row["来源批"]: row["投入量（kg）"] for row in loose["records"]}
    assert all(bound_loose[row] >= bound_tight[row] for row in bound_tight)


def test_sheet_is_the_seventh_stage_and_matches_the_view():
    result = run(18)
    assert len(result["stages"]) == 7
    assert result["stages"][-1]["title"] == "回掺投料单"
    assert result["stages"][-1]["凭证"] == feed_sheet(result)["凭证"]
    assert result["metrics"]["回掺投入（kg）"] == sum(
        row["投入量（kg）"] for row in feed_sheet(result)["records"]
    )


def test_confirming_sources_twice_does_not_double_count():
    once = run(18, confirmed=("P-255",))
    twice = run(18, confirmed=("P-255", "P-255"))
    assert once["feed_sheet"]["确认投入（kg）"] == twice["feed_sheet"]["确认投入（kg）"]
    assert twice["feed_sheet"]["确认来源批"] == ["P-255"]


def test_unconfirmed_sheet_is_unchanged_by_reconfirmation():
    first = run(18)
    second = run(18, confirmed=())
    assert first["feed_sheet"]["确认投入（kg）"] == 0
    assert second["feed_sheet"]["凭证"] == first["feed_sheet"]["凭证"]
