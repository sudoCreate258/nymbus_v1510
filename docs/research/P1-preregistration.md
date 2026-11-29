# P1 preregistration (stub)

Status: stub, written before any real P1 data is analysed. The owner reviews before data collection.

## Hypotheses
- **H1** The T1 p95 end-to-end delay is lower than the T3 p95 end-to-end delay.
- **H2** Sample loss on T4 is higher than on T3.
- **H3** Joint data per hour is at most 1/15 of 720p video data per hour (overhead model, research-map-2026-11-18: about 15–30×).

## Measures
Per link (T1..T5) and camera, from `tools.p1_latency` over dtom session exports: end-to-end delay (p50/p95/p99),
loss %, sample rate, and estimated MB per hour.

## Exclusion rule
A session whose clock offset is unknown is excluded. Its delays are not comparable across devices.

## Analysis
Medians per link with a bootstrap 95% confidence interval (resampling samples within link, fixed seed).
H1 compares p95 values, H2 compares loss percentages, H3 compares MB per hour against the model.
No other tests are planned. Anything added later is reported as exploratory.
