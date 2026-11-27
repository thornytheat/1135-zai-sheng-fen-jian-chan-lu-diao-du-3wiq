from threading import Lock

from .contracts import (
    BlendRules,
    Dispatch,
    FeedStock,
    Receiver,
    SourceState,
    confirm,
    switch,
)
from .engine import plan, settle
from ..grade_acceptance.contracts import Grade

SOURCE_GRADES = (Grade.MIXED, Grade.HOLD)


def collect(journal, audits, forecasts, grades, reservation, spare, deferred=()):
    """Turn pipeline artefacts into the back-blend problem statement.

    Sources are the backed-up lots that are *not* clean this shift; receivers
    are the clean lots already reserved into a same-material bunker. ``spare``
    is each bunker's remaining capacity after those reservations.
    """
    lots = {lot.lot: lot for lot in journal.lots}
    estimates = {row.lot: row for row in forecasts}
    locations = {row.lot: row for row in reservation.events}

    sources = tuple(
        FeedStock(
            row.lot,
            row.feed,
            lots[row.lot].line,
            row.input_kg,
            audits[row.lot].impurity,
            audits[row.lot].moisture,
            audits[row.lot].slices,
            audits[row.lot].coverage,
            lots[row.lot].last_weight,
            estimates[row.lot].lower,
            estimates[row.lot].notice,
        )
        for row in grades
        if row.grade in SOURCE_GRADES
    )
    receivers = tuple(
        Receiver(
            row.lot,
            row.feed,
            lots[row.lot].line,
            locations[row.lot].kg,
            audits[row.lot].impurity,
            audits[row.lot].moisture,
            audits[row.lot].slices,
            locations[row.lot].target,
        )
        for row in grades
        if row.grade == Grade.CLEAN
        and locations[row.lot].kg > 0
        and locations[row.lot].target is not None
    )
    return sources, receivers, dict(spare), tuple(deferred)


def build(spare, sources, receivers, curves, rules=BlendRules(), deferred=()):
    """Plan the sheet; ``spare`` is each bunker's remaining capacity (kg)."""
    return plan(sources, receivers, curves, rules, spare, deferred)


def dispatch_of(sheet, previous=None):
    """Publish a new sheet version, keeping the previous one if it fails."""
    previous = previous or Dispatch(None, 0)
    return switch(previous, sheet)


def publish(current, factory):
    """Wrap generation so a torn sheet leaves the previous version serving."""
    return switch(current, factory)


class Dispatcher:
    """Hot-swappable feed sheet that survives a failed switch.

    Keeps the last good version in service when a new sheet cannot be built,
    and lets a source be confirmed at most once even if the operator retries.
    """

    def __init__(self, initial=None):
        self._state = initial or Dispatch(None, 0)
        self._lock = Lock()

    @property
    def state(self):
        with self._lock:
            return self._state

    def apply(self, factory):
        with self._lock:
            self._state = switch(self._state, factory)
            return self._state

    def confirm(self, source):
        with self._lock:
            self._state = confirm(self._state, source)
            return self._state


def evidence(sheet, *, rules=None):
    rules = rules or sheet.rules
    return {
        "title": "回掺投料单",
        "summary": (
            f"释放 {sheet.released_kg:,} 公斤，"
            f"{len(sheet.released_lots)} 个来源批入单，"
            f"余量 {sheet.leftover_kg:,} 公斤"
        ),
        "records": [
            {
                "来源批": row.source,
                "材质": row.material,
                "原磅单（kg）": row.weighbill_kg,
                "投入量（kg）": row.charged_kg,
                "未分配（kg）": row.leftover_kg,
                "残渣（kg）": row.residue_kg,
                "状态": row.state,
                "说明": row.reason,
            }
            for row in sheet.sources
        ],
        "承接批": [
            {
                "承接批": row.target,
                "材质": row.material,
                "原预留（kg）": row.original_kg,
                "回掺（kg）": row.charged_kg,
                "回掺后（kg）": row.blended_kg,
                "杂质率": row.impurity,
                "水分": row.moisture,
                "杂质上界": row.upper_impurity,
                "产率下界": row.lower,
                "结果": row.notice,
            }
            for row in sheet.receivers
        ],
        "投入明细": [
            {
                "来源批": row.source,
                "承接批": row.target,
                "回掺（kg）": row.kg,
                "杂质上界": row.upper_impurity,
                "产率下界": row.lower,
            }
            for row in sheet.charges
        ],
        "留待下一班": [
            {"磅单": row.ticket, "料批": row.lot, "说明": row.reason}
            for row in sheet.deferred
        ],
        "验收线": {
            "杂质上界": rules.impurity_upper,
            "水分上限": rules.max_moisture,
            "产率下界": rules.min_yield,
            "支撑距离": rules.support,
        },
        "凭证": sheet.fingerprint,
        "未入单状态": [row.state for row in sheet.excluded_lines],
        "守恒": {
            "来源批": len(sheet.sources),
            "入单": len(sheet.released_lots),
            "未入单": len(sheet.excluded_lines),
        },
    }


def sheet_view(sheet, dispatch):
    """Public face of the sheet: only what the shift has actually confirmed."""
    view = evidence(sheet)
    confirmed = {name for name, _ in dispatch.confirmations}
    return {
        "version": dispatch.version,
        "receipt": sheet.fingerprint,
        "确认投入（kg）": dispatch.confirmed_kg,
        "确认来源批": sorted(confirmed),
        "错误": dispatch.last_error,
        **view,
    }


def sheet_evidence(sheet, dispatch):
    """Stage-shaped evidence of the back-blend sheet for the workbench."""
    view = sheet_view(sheet, dispatch)
    return {
        "title": view["title"],
        "summary": view["summary"],
        "records": view["records"],
        "承接批": view["承接批"],
        "投入明细": view["投入明细"],
        "留待下一班": view["留待下一班"],
        "验收线": view["验收线"],
        "凭证": view["凭证"],
        "确认投入（kg）": view["确认投入（kg）"],
        "确认来源批": view["确认来源批"],
        "错误": view["错误"],
    }


__all__ = [
    "Dispatcher",
    "SOURCE_GRADES",
    "SourceState",
    "build",
    "collect",
    "dispatch_of",
    "evidence",
    "plan",
    "publish",
    "settle",
    "sheet_evidence",
    "sheet_view",
]
