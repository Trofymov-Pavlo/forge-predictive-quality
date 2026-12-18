# Forge · Predicting machining quality before inspection

[Technical report](REPORT.md) · [Model card](MODEL_CARD.md)

**Recommendation.** Keep Forge in shadow mode. In closed-loop simulation, the cost advantage over current practice reverses under drift. Both outcomes depend on assumed costs and unlimited inspection capacity. This independent project uses no NTN data and has no affiliation with NTN.

## SIM · What can be predicted at cycle end?

A simulated hard-turning line produces bearing rings. Only some bores are measured, and the results arrive late. Forge uses machine signals and measurements available when each cycle ends. Hidden simulator values are reserved for evaluation.

Training, validation, calibration and testing follow chronological order. Validation determines the model and alert thresholds. A separate calibration period determines prediction intervals. Coverage describes performance across parts and may fall under drift. The risk score ranks parts without claiming calibrated probabilities.

| Predictor | Mean absolute error on inspected parts (µm) |
|---|---|
| Wear trend | 1.595 |
| Selected tabular model | 1.348 |
| Convolutional network with context | 1.365 |

The tabular model combines ridge regression with a separate classifier. Its precision-recall area against simulated ground truth is 0.7588, with a block bootstrap interval of [0.456 ; 0.903]. The monitoring system also raised 100 alert episodes across 74287 cycles outside injected drift periods.

## SIM · What happens when recommendations change production?

| Scenario | Current practice, cost per 1000 parts | Forge, same unit |
|---|---|---|
| Demo | 12553 | 1363 |
| Drift | 16641 | 21555 |

A local HTTP benchmark including SQLite audit writes recorded a sequential median of 4.854 ms per cycle. It excludes measurement and event requests. Factory timing still needs validation.

## BOSCH · Anomaly detection on real milling signals

The later test period contains 17 anomalous processes among 840 files. The isolation forest selected on validation achieved a precision-recall area of 0.14 [0.08 ; 0.28] and a false alarm rate of 0.16 [0.13 ; 0.18] at the stricter operating point. Brackets show file bootstrap intervals. Files from the same session may be correlated. The high false alarm rate limits transfer to new production periods. These labels describe vibration anomalies and cannot validate the SIM bore predictions.

Before a plant trial, verify part traceability, gauge delays, sensor coverage and inspection capacity. Agree on the cost of escaped defects with operators, then benchmark against local practice on held-out machines and shifts.
