from dataclasses import replace

from .contracts import (
    BlendSheet,
    Charge,
    Mixture,
    ReceiverLine,
    SourceLine,
    SourceState,
)
from ..contamination_sample.engine import wilson_upper
from ..yield_forecast.engine import assess, model_vector


def _weighted(base_kg, base_value, added_kg, added_value):
    return (base_kg * base_value + added_kg * added_value) / (base_kg + added_kg)


def cast(receiver, stock, kg, curve, rules):
    """Project ``receiver`` after absorbing ``kg`` of ``stock`` product.

    Both proportions are mass-weighted. The risk bound re-uses the Wilson
    upper limit on the pooled equivalent sample count; the yield interval is
    re-fitted for the *blended* size, impurity and moisture. Nothing is
    clamped, so an out-of-support mixture honestly reports ``rate=None``.
    """
    total = receiver.kg + kg
    impurity = _weighted(receiver.kg, receiver.impurity, kg, stock.impurity)
    moisture = _weighted(receiver.kg, receiver.moisture, kg, stock.moisture)
    equivalent = (receiver.slices + stock.slices) * rules.slices_per_equivalent
    upper = wilson_upper(impurity, equivalent)
    estimate = assess(
        model_vector(total, impurity, moisture, receiver.line),
        curve,
        receiver.lot,
        receiver.material,
        rules.support,
    )
    return Mixture(
        total, impurity, moisture, upper, estimate.rate, estimate.lower, estimate.notice
    )


def inside(mixture, rules):
    """True when the blended batch keeps every contractual line."""
    return (
        mixture.supported
        and mixture.upper_impurity <= rules.impurity_upper
        and mixture.moisture <= rules.max_moisture
        and mixture.lower >= rules.min_yield
    )


def _probe(receiver, stock, cap, curve, rules):
    """Largest single dose up to ``cap`` that stays inside every line.

    Returns ``(dose, blocked, mixture)``. ``blocked`` names the binding limit
    when no dose fits: ``"support"`` means even the lightest blend leaves the
    historical operating range, ``"lines"`` means a measured line was crossed.
    """
    support_blocked = False
    line_blocked = False
    for dose in range(cap, 0, -1):
        mixture = cast(receiver, stock, dose, curve, rules)
        if inside(mixture, rules):
            return dose, "ok", mixture
        if mixture.supported:
            line_blocked = True
        else:
            support_blocked = True
    return 0, "lines" if line_blocked else "support", None


def _fed(receiver, stock, mixture):
    """Return the receiver advanced to its blended state."""
    return replace(
        receiver,
        kg=mixture.kg,
        impurity=mixture.impurity,
        moisture=mixture.moisture,
        slices=receiver.slices + stock.slices,
    )


def _dose_source(stock, pool, spare, rules):
    """Dose one source's product across same-material receivers.

    ``pool`` maps lot -> ``[receiver, curve, last_mixture]`` and is mutated in
    place so later sources see the tightened lines. ``spare`` tracks each
    bunker's remaining physical capacity. Returns the charges, the product
    still looking for a home, and the blocking reasons observed.
    """
    remaining = stock.output_kg
    charges = []
    blocked = set()
    while remaining > 0:
        best = None
        for lot in sorted(pool):
            receiver, curve, _ = pool[lot]
            if receiver.material != stock.material:
                continue
            cap = min(remaining, spare.get(receiver.bunker, 0))
            if cap <= 0:
                blocked.add("bunker")
                continue
            dose, why, mixture = _probe(receiver, stock, cap, curve, rules)
            if dose <= 0:
                blocked.add(why)
                continue
            if best is None or dose > best[0]:
                best = (dose, lot, receiver, mixture)
        if best is None:
            break
        dose, lot, receiver, mixture = best
        spare[receiver.bunker] -= dose
        pool[lot] = [_fed(receiver, stock, mixture), pool[lot][1], mixture]
        charges.append(
            Charge(
                stock.lot,
                lot,
                stock.material,
                dose,
                mixture.impurity,
                mixture.moisture,
                mixture.upper_impurity,
                mixture.rate,
                mixture.lower,
            )
        )
        remaining -= dose
    return charges, remaining, blocked


def _source_line(stock, charges, state, reason):
    """Reconcile a source against its weighbill.

    The weighbill splits into exactly three buckets:
    ``charged_kg`` (投入量) + ``leftover_kg`` (回掺后的未分配量) +
    ``residue_kg`` (残渣) == ``weighbill_kg``. A released source books its
    conservative product and the remainder as residue; a source that releases
    nothing (missing strata, no curve, no room, or a blend outside historical
    support) is kept whole, so its whole weighbill stands as unallocated.
    """
    charged = sum(entry.kg for entry in charges)
    product = stock.output_kg
    if charged <= 0 or product is None:
        return SourceLine(
            stock.lot,
            stock.material,
            stock.line,
            stock.kg,
            0,
            stock.kg,
            0,
            state,
            reason,
        )
    return SourceLine(
        stock.lot,
        stock.material,
        stock.line,
        stock.kg,
        charged,
        product - charged,
        stock.kg - product,
        state,
        reason,
    )


def _receiver_line(original, final, mixture, rules):
    equivalent = final.slices * rules.slices_per_equivalent
    return ReceiverLine(
        final.lot,
        final.material,
        original.kg,
        final.kg - original.kg,
        final.kg,
        final.impurity,
        final.moisture,
        mixture.upper_impurity
        if mixture
        else wilson_upper(original.impurity, equivalent),
        mixture.rate if mixture else None,
        mixture.lower if mixture else None,
        mixture.notice if mixture else "未回掺",
    )


def _decide(stock, pool, spare, rules):
    if not stock.approved:
        return SourceState.MISSING_STRATA, "未完成同材质三层抽检", []
    if stock.out_of_support:
        return (
            SourceState.OUT_OF_SUPPORT,
            "回掺后超出历史工况，不放出产量，保留原批等待复检",
            [],
        )
    if stock.lower is None or stock.output_kg is None:
        return SourceState.NO_CURVE, "缺保守产率下界，无法按磅单闭合", []
    if not any(pool[lot][0].material == stock.material for lot in pool):
        return SourceState.NO_MATERIAL_MATCH, "本班无同材质清洁承接批", []
    source_charges, leftover, blocked = _dose_source(stock, pool, spare, rules)
    charged = sum(entry.kg for entry in source_charges)
    if charged == 0:
        if blocked and blocked <= {"support"}:
            return (
                SourceState.OUT_OF_SUPPORT,
                "回掺后超出历史工况，不放出产量，保留原批等待复检",
                [],
            )
        return SourceState.NO_HEADROOM, "承接批质量线或仓位已无回掺余量", []
    if leftover:
        return SourceState.PARTIAL, "承接余量只吸收部分产品", source_charges
    return SourceState.RELEASED, "整批产品已排入投料单", source_charges


def plan(sources, receivers, curves, rules, spare, deferred=()):
    """Build this shift's back-blend feed sheet from every backed-up source.

    Sources are processed oldest-first so long-standing stock is released
    earliest. Each source is spread greedily over the same-material clean
    batches, always choosing the receiver that can absorb the most without
    crossing a quality line or a bunker's spare capacity.
    """
    if len({row.lot for row in sources}) != len(sources):
        raise ValueError("来源批重复")
    if len({row.lot for row in receivers}) != len(receivers):
        raise ValueError("承接批重复")
    missing = {row.bunker for row in receivers} - set(spare)
    if missing:
        raise ValueError(f"承接批仓位未登记：{'、'.join(sorted(missing))}")

    remaining = dict(spare)
    originals = {row.lot: row for row in receivers}
    pool = {
        row.lot: [row, curves.get(row.material), None]
        for row in receivers
        if row.material in curves
    }
    touched = set()
    lines = []
    charges = []

    for stock in sorted(sources, key=lambda row: (row.observed, row.lot)):
        state, reason, source_charges = _decide(stock, pool, remaining, rules)
        if source_charges:
            touched.update(entry.target for entry in source_charges)
            charges.extend(source_charges)
        lines.append(_source_line(stock, source_charges, state, reason))

    receiver_lines = tuple(
        _receiver_line(originals[lot], pool[lot][0], pool[lot][2], rules)
        for lot in sorted(touched)
    )
    return BlendSheet(tuple(charges), tuple(lines), receiver_lines, tuple(deferred), rules)


def settle(sheet, confirmed):
    """Hash-close the sheet against a set of confirmed source lots.

    Re-confirming the same source never inflates the total: each lot counts
    once, at the amount on the sheet.
    """
    released = set(sheet.released_lots)
    unique = sorted({name for name in confirmed if name in released})
    total = sum(sheet.amount_for(name) for name in unique)
    return tuple(unique), total
