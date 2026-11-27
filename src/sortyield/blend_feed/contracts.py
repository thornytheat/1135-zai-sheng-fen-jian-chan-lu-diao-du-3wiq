from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from hashlib import sha256


class SourceState(StrEnum):
    RELEASED = "已排入投料单"
    PARTIAL = "部分排入"
    MISSING_STRATA = "抽检缺层，不入单"
    NO_CURVE = "缺拟合记录，不入单"
    OUT_OF_SUPPORT = "超出历史工况，留批复检"
    NO_MATERIAL_MATCH = "无同材质承接批"
    NO_HEADROOM = "承接批无回掺余量"


SHEET_STATES = (SourceState.RELEASED, SourceState.PARTIAL)


@dataclass(frozen=True)
class BlendRules:
    """Quality lines a receiving batch may never cross after back-blending."""

    impurity_upper: float = 0.22
    min_yield: float = 0.54
    max_moisture: float = 0.13
    support: float = 2.5
    slices_per_equivalent: int = 10

    def __post_init__(self):
        if not all(
            0 < x < 1 for x in (self.impurity_upper, self.min_yield, self.max_moisture)
        ):
            raise ValueError("回掺验收线须在 0 与 1 之间")
        if self.support <= 0 or self.slices_per_equivalent <= 0:
            raise ValueError("回掺支撑距离或等效样本数无效")


@dataclass(frozen=True, order=True)
class FeedStock:
    """A backed-up lot offered as the feeding side of a back-blend."""

    lot: str
    material: str
    line: str
    kg: int
    impurity: float | None
    moisture: float | None
    slices: int
    coverage: float
    observed: datetime
    lower: float | None
    notice: str = "已估算"

    def __post_init__(self):
        if not self.lot or not self.material or self.kg <= 0:
            raise ValueError("回掺来源批字段无效")
        if self.slices < 0 or not 0 <= self.coverage <= 1:
            raise ValueError("回掺来源抽样信息无效")
        if self.impurity is not None and not 0 <= self.impurity <= 1:
            raise ValueError("来源杂质率越界")
        if self.moisture is not None and not 0 <= self.moisture <= 1:
            raise ValueError("来源水分越界")
        if self.lower is not None and not 0 <= self.lower <= 1:
            raise ValueError("来源保守产率越界")

    @property
    def approved(self):
        """Single material plus all three sampled strata, never a partial sample."""
        return (
            self.impurity is not None
            and self.moisture is not None
            and self.slices >= 3
            and self.coverage >= 0.95
        )

    @property
    def out_of_support(self):
        return self.notice == "料批超出训练支撑"

    @property
    def output_kg(self):
        """Product expected from the whole weighbill at the conservative lower bound."""
        if self.lower is None:
            return None
        return int(self.kg * self.lower)


@dataclass(frozen=True, order=True)
class Receiver:
    """A lot already cleared for the shift that can absorb a back-blend.

    ``kg`` is the amount already reserved into ``bunker``; that bunker's spare
    capacity caps how much product it can additionally take.
    """

    lot: str
    material: str
    line: str
    kg: int
    impurity: float
    moisture: float
    slices: int
    bunker: str

    def __post_init__(self):
        if not self.lot or not self.material or not self.bunker:
            raise ValueError("承接批字段无效")
        if self.kg <= 0 or self.slices < 0:
            raise ValueError("承接批预留量或样本数无效")
        if not 0 <= self.impurity <= 1 or not 0 <= self.moisture <= 1:
            raise ValueError("承接批质量越界")


@dataclass(frozen=True)
class Mixture:
    """Quality state of a receiving batch after a proposed back-blend."""

    kg: int
    impurity: float
    moisture: float
    upper_impurity: float
    rate: float | None
    lower: float | None
    notice: str

    @property
    def supported(self):
        return self.rate is not None and self.notice == "已估算"


@dataclass(frozen=True)
class Charge:
    """One source lot's product dosed into one receiving batch."""

    source: str
    target: str
    material: str
    kg: int
    impurity: float
    moisture: float
    upper_impurity: float
    rate: float
    lower: float

    def __post_init__(self):
        if not self.source or not self.target or self.kg <= 0:
            raise ValueError("回掺投入记录字段无效")
        if not 0 <= self.lower <= self.rate <= 1:
            raise ValueError("回掺产率区间无效")


@dataclass(frozen=True)
class SourceLine:
    """One source batch reconciled against its original weighbill.

    The weighbill splits into three disjoint buckets that must close exactly:
    ``charged_kg`` (投入量) + ``leftover_kg`` (回掺后的未分配量) +
    ``residue_kg`` (残渣) == ``weighbill_kg``. When the lot is releasable the
    processed product is ``charged_kg + leftover_kg`` and the residue is
    ``weighbill_kg - processed``; a lot that cannot be released keeps its whole
    weighbill as leftover with no residue.
    """

    source: str
    material: str
    line: str
    weighbill_kg: int
    charged_kg: int
    leftover_kg: int
    residue_kg: int
    state: SourceState
    reason: str

    def __post_init__(self):
        if (
            min(self.charged_kg, self.leftover_kg, self.residue_kg) < 0
        ):
            raise ValueError("来源批回掺质量出现负数")
        if self.charged_kg + self.leftover_kg + self.residue_kg != self.weighbill_kg:
            raise ValueError("来源批投入量、未分配量与残渣未按原磅单闭合")
        if self.state == SourceState.RELEASED and self.leftover_kg:
            raise ValueError("整批排入却仍有未分配余量")
        if self.state in SHEET_STATES and not self.charged_kg:
            raise ValueError("入单来源批没有任何投入量")
        if self.state in SHEET_STATES and self.residue_kg < 0:
            raise ValueError("来源批残渣出现负数")


@dataclass(frozen=True)
class ReceiverLine:
    """Final quality of a receiving batch once all back-blends are added."""

    target: str
    material: str
    original_kg: int
    charged_kg: int
    blended_kg: int
    impurity: float
    moisture: float
    upper_impurity: float
    rate: float | None
    lower: float | None
    notice: str

    def __post_init__(self):
        if self.blended_kg != self.original_kg + self.charged_kg:
            raise ValueError("承接批回掺前后质量不闭合")
        if self.charged_kg < 0:
            raise ValueError("承接批回掺量出现负数")


@dataclass(frozen=True)
class Deferred:
    """A late correction that only touches the next shift's sheet."""

    ticket: str
    lot: str
    reason: str


@dataclass(frozen=True)
class BlendSheet:
    charges: tuple[Charge, ...]
    sources: tuple[SourceLine, ...]
    receivers: tuple[ReceiverLine, ...]
    deferred: tuple[Deferred, ...]
    rules: BlendRules

    def __post_init__(self):
        if len({line.source for line in self.sources}) != len(self.sources):
            raise ValueError("回掺投料单来源批重复")
        by_source = {}
        for charge in self.charges:
            by_source.setdefault(charge.source, []).append(charge)
        lines = {line.source: line for line in self.sources}
        for source, line in lines.items():
            entries = by_source.get(source, [])
            if sum(entry.kg for entry in entries) != line.charged_kg:
                raise ValueError("来源批投入量与明细不一致")
            if line.state in SHEET_STATES and not entries:
                raise ValueError("入单来源批缺少投入明细")
            if line.state not in SHEET_STATES and entries:
                raise ValueError("未入单来源批不应有投入明细")
        for source in by_source:
            if source not in lines:
                raise ValueError("投料单包含未登记来源批")
        known = {line.target for line in self.receivers}
        for charge in self.charges:
            if charge.target not in known:
                raise ValueError("投料单指向未登记承接批")
        for receiver in self.receivers:
            entries = [c for c in self.charges if c.target == receiver.target]
            if sum(entry.kg for entry in entries) != receiver.charged_kg:
                raise ValueError("承接批回掺量与明细不一致")

    @property
    def sheet_lines(self):
        return tuple(line for line in self.sources if line.state in SHEET_STATES)

    @property
    def excluded_lines(self):
        return tuple(line for line in self.sources if line.state not in SHEET_STATES)

    @property
    def released_kg(self):
        return sum(line.charged_kg for line in self.sources)

    @property
    def released_lots(self):
        return tuple(line.source for line in self.sheet_lines)

    @property
    def leftover_kg(self):
        return sum(line.leftover_kg for line in self.sources)

    def amount_for(self, source):
        for line in self.sources:
            if line.source == source:
                return line.charged_kg
        raise ValueError("投料单没有该来源批")

    @property
    def fingerprint(self):
        material = tuple(
            (c.source, c.target, c.kg) for c in self.charges
        )
        return sha256(repr(material).encode()).hexdigest()[:14]


@dataclass(frozen=True)
class Dispatch:
    """Versioned feed-sheet switch with idempotent source confirmation."""

    sheet: BlendSheet | None
    version: int
    last_error: str | None = None
    confirmations: tuple[tuple[str, int], ...] = ()

    @property
    def confirmed_kg(self):
        return sum(kg for _, kg in self.confirmations)

    def confirmed(self, source):
        return any(name == source for name, _ in self.confirmations)


def switch(current, candidate):
    """Publish ``candidate``; a failed switch keeps the previous version intact.

    ``candidate`` may be ``None`` (generation failed) or raise while it is being
    realised. In both cases the returned dispatcher still serves the previous
    sheet at its previous version and records the failure.
    """
    try:
        sheet = candidate() if callable(candidate) else candidate
    except Exception as error:  # noqa: BLE001 - any failure keeps the old sheet
        return replace(current, last_error=f"投料单切换失败：{error}")
    if sheet is None:
        return replace(current, last_error="投料单切换失败：无可用方案")
    return replace(current, sheet=sheet, version=current.version + 1, last_error=None)


def confirm(dispatch, source):
    """Re-confirming the same source never counts its mass twice."""
    if dispatch.sheet is None:
        raise ValueError("没有可确认的投料单")
    amount = dispatch.sheet.amount_for(source)
    if dispatch.confirmed(source):
        return replace(dispatch, last_error=f"{source} 已确认，未重复计入")
    entries = tuple(sorted((*dispatch.confirmations, (source, amount))))
    return replace(dispatch, confirmations=entries, last_error=None)
