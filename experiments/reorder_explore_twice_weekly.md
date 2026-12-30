# Exploration: weekly against twice a week (rule B). Simulated. Not a pass/fail test.

| checks | buffer days | lost demand | average stock | orders |
|---|---|---|---|---|
| weekly | 0 | 20.29% | 174,710 | 581,807 |
| weekly | 1 | 16.24% | 203,265 | 582,987 |
| weekly | 2 | 13.18% | 233,096 | 578,898 |
| weekly | 3 | 10.74% | 265,062 | 574,852 |
| weekly | 4 | 8.93% | 296,948 | 569,481 |
| weekly | 6 | 6.26% | 364,530 | 559,646 |
| weekly | 8 | 4.51% | 434,528 | 549,322 |
| weekly | 10 | 3.35% | 504,819 | 537,217 |
| twice a week | 0 | 22.28% | 122,368 | 977,441 |
| twice a week | 1 | 17.29% | 148,352 | 976,193 |
| twice a week | 2 | 13.33% | 178,162 | 973,626 |
| twice a week | 3 | 10.60% | 208,382 | 961,575 |
| twice a week | 4 | 8.34% | 242,269 | 957,889 |
| twice a week | 6 | 5.54% | 310,418 | 938,329 |
| twice a week | 8 | 3.82% | 380,711 | 916,218 |
| twice a week | 10 | 2.76% | 450,687 | 891,874 |

## At the same stock (interpolated)

| stock level | checks | lost demand | orders |
|---|---|---|---|
| current rule's stock (265,062) | weekly | 10.74% | 574,852 |
| current rule's stock (265,062) | twice a week | 7.41% | 951,347 |
| 0013 stock limit (229,713) | weekly | 13.53% | 579,362 |
| 0013 stock limit (229,713) | twice a week | 9.18% | 959,255 |

Bar set beforehand (8% or less at current stock): MET.
