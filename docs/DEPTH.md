# 再生分拣产率调度的业务深度

AI/ML / 传统ML

## 功能模块

| 模块 | 职责 | 使用的计算或裁决 | 核心文件 | 独立测试 |
|---|---|---|---|---|
| M1 称重归批 | 称重归批 | 统一公斤和时点、同版冲突隔离 | `src/sortyield/weighbridge/contracts.py` `src/sortyield/weighbridge/engine.py` `src/sortyield/weighbridge/service.py` | `tests/test_weighbridge.py` |
| M2 杂质取样 | 杂质取样 | 分层平均与 Wilson 风险提示 | `src/sortyield/contamination_sample/contracts.py` `src/sortyield/contamination_sample/engine.py` `src/sortyield/contamination_sample/service.py` | `tests/test_contamination_sample.py` |
| M3 产率拟合 | 产率拟合 | 材质独立岭回归和留出残差区间 | `src/sortyield/yield_forecast/contracts.py` `src/sortyield/yield_forecast/engine.py` `src/sortyield/yield_forecast/service.py` | `tests/test_yield_forecast.py` |
| M4 分级验收 | 分级验收 | 样本完整性与合同界值优先 | `src/sortyield/grade_acceptance/contracts.py` `src/sortyield/grade_acceptance/engine.py` `src/sortyield/grade_acceptance/service.py` | `tests/test_grade_acceptance.py` |
| M5 仓位分派 | 仓位分派 | 整批最佳适配，与额度、预扫占位对账 | `src/sortyield/bunker_slots/contracts.py` `src/sortyield/bunker_slots/engine.py` `src/sortyield/bunker_slots/service.py` | `tests/test_bunker_slots.py` |
| M6 磅单结转 | 磅单结转 | 逐批守恒与材质产率漂移 | `src/sortyield/material_recovery/contracts.py` `src/sortyield/material_recovery/engine.py` `src/sortyield/material_recovery/service.py` | `tests/test_material_recovery.py` |
| M7 回掺投料单 | 压仓料当班回掺 | 同材质三层抽检准入、回掺后杂质上界与水分线、保守产率下界、逐批磅单闭合、超支持留批复检、幂等确认与投料单回滚 | `src/sortyield/blend_feed/contracts.py` `src/sortyield/blend_feed/engine.py` `src/sortyield/blend_feed/service.py` | `tests/test_blend_feed.py` `tests/test_blend_sheet.py` `tests/test_blend_feed_diagnostics.py` |

## 边界与证据

| 编号 | 触发条件 | 风险 | 处理规则 | 位置 | 验证 |
|---|---|---|---|---|---|
| TRAP-15 | 吨与公斤混用 | 产生错误的业务记录或评分 | 转换为整数公斤后运算 | `src/sortyield/weighbridge/engine.py` | `tests/test_weighbridge.py::test_kg_and_t_are_the_same_integer_unit` |
| TRAP-14 | 更正版本冲突 | 产生错误的业务记录或评分 | 同版异值整张隔离 | `src/sortyield/weighbridge/engine.py` | `tests/test_weighbridge.py::test_ambiguous_correction_does_not_double_enter` |
| TRAP-42 | 样本标签成熟晚于交易日 | 产生错误的业务记录或评分 | 只使用截点前成熟产率 | `src/sortyield/yield_forecast/engine.py` | `tests/test_yield_forecast.py::test_cutoff_discards_pending_labels` |
| TRAP-32 | 有常数列 | 产生错误的业务记录或评分 | 中心化并设尺度地板 | `src/sortyield/yield_forecast/engine.py` | `tests/test_yield_forecast.py::test_raw_scale_constant_columns_do_not_divide_by_zero` |
| TRAP-53 | 大小批一起推断 | 产生错误的业务记录或评分 | 冻结历史尺度 | `src/sortyield/yield_forecast/engine.py` | `tests/test_yield_forecast.py::test_per_lot_features_are_independent_of_batch_size` |
| TRAP-44 | 料批超出历史区间 | 产生错误的业务记录或评分 | 超支持距离拒绝出数 | `src/sortyield/yield_forecast/engine.py` | `tests/test_yield_forecast.py::test_out_of_support_skips_false_precision` |
| TRAP-19 | 覆盖缺失同时水分高 | 产生错误的业务记录或评分 | 先留样，保留所有原因 | `src/sortyield/grade_acceptance/engine.py` | `tests/test_grade_acceptance.py::test_evidence_gaps_precede_quality_thresholds` |
| TRAP-10 | 三路质量汇总 | 产生错误的业务记录或评分 | 整数公斤将余量留在残渣或未分配账 | `src/sortyield/material_recovery/engine.py` | `tests/test_material_recovery.py::test_exact_kg_conservation_tracks_unassigned_output_and_residue` |
| TRAP-61 | 来源材质不一致或缺层 | 错误料进入投料单 | 同材质且上中下三层齐全才准入，否则整批保留 | `src/sortyield/blend_feed/engine.py` | `tests/test_blend_feed.py::test_source_without_all_three_strata_never_enters_sheet` |
| TRAP-62 | 回掺越线 | 承接批杂质上界、水分或保守产率下界越线 | 每次投料重新加权杂质、水分并按合并样本重算 Wilson 上界与产率下界，越线剂量不采纳 | `src/sortyield/blend_feed/engine.py` | `tests/test_blend_feed.py::test_blend_that_crosses_impurity_line_is_rejected` `tests/test_blend_sheet.py::test_blended_receivers_stay_inside_quality_lines` |
| TRAP-63 | 回掺超历史工况 | 放出不可信产量 | 超支持距离时不出产率、整批保留等待复检 | `src/sortyield/blend_feed/engine.py` | `tests/test_blend_feed.py::test_out_of_support_blend_reports_no_yield` |
| TRAP-64 | 来源批三路质量不闭合 | 磅单与残渣、未分配对不上 | 投入量+未分配+残渣按原磅单逐批闭合 | `src/sortyield/blend_feed/contracts.py` | `tests/test_blend_sheet.py::test_every_source_closes_against_its_weighbill` |
| TRAP-65 | 重复确认同一来源 | 回掺量被重复计入 | 同一来源重试确认只按投料单金额计一次 | `src/sortyield/blend_feed/service.py` | `tests/test_blend_feed.py::test_confirming_the_same_source_twice_does_not_double_count` |
| TRAP-66 | 投料单切换失败 | 新旧版本混用 | 新方案构建失败时保留上一版并记录错误 | `src/sortyield/blend_feed/contracts.py` | `tests/test_blend_feed.py::test_failed_switch_keeps_previous_sheet` |
| TRAP-67 | 晚到更正混入当班 | 当班回掺被事后篡改 | 晚到更正只登记为下一班任务，不改当班投料单 | `src/sortyield/weighbridge/engine.py` | `tests/test_weighbridge.py::test_late_correction_is_listed_for_the_next_shift_only` |
