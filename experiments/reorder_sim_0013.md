# Simulated reorder rules on M5 (protocol: decision 0013)

Code at commit 0144988. Days d_710 to d_1073, first 28 not measured.
Series: 18,541. Every figure is simulated, not observed in a shop.

A original, B weekly target, C B plus warning, D fixed point, E daily (reported only).

## Verdicts (lead time 7)

- PASS: B loses at least 25% less than A
- FAIL: B holds at most 35% more stock than A
- FAIL: B loses at most 5% of demand
- PASS: B loses less than D
- PASS: Warning: C loses at least 10% less than B
- PASS: Warning: C holds at most 5% more stock than B

## Lead time 7 days

| rule | lost demand | average stock (units) | orders | days with lost demand |
|---|---|---|---|---|
| A | 33.36% | 170,158 | 291,475 | 849,726 |
| B | 10.74% | 265,062 | 574,852 | 288,178 |
| C | 8.71% | 270,363 | 623,053 | 230,704 |
| D | 29.47% | 243,300 | 300,493 | 723,290 |
| E | 12.22% | 143,877 | 2,055,605 | 369,141 |

## Lead time 3 days

| rule | lost demand | average stock (units) | orders | days with lost demand |
|---|---|---|---|---|
| A | 32.83% | 125,457 | 359,950 | 872,345 |
| B | 7.36% | 245,734 | 600,001 | 220,333 |
| C | 5.87% | 248,122 | 646,930 | 173,010 |
| D | 31.60% | 155,632 | 402,248 | 784,852 |
| E | 8.91% | 119,588 | 2,255,244 | 296,005 |

## Lead time 14 days

| rule | lost demand | average stock (units) | orders | days with lost demand |
|---|---|---|---|---|
| A | 27.18% | 246,349 | 302,131 | 686,326 |
| B | 12.17% | 330,801 | 527,061 | 319,400 |
| C | 10.32% | 335,945 | 590,122 | 265,674 |
| D | 26.05% | 402,860 | 204,906 | 646,582 |
| E | 14.49% | 204,275 | 1,795,737 | 399,735 |

## Group intermittent / high, lead time 7

| rule | lost demand | average stock (units) | orders | days with lost demand |
|---|---|---|---|---|
| A | 34.34% | 37,423 | 52,462 | 195,413 |
| B | 12.49% | 57,567 | 108,775 | 64,669 |
| C | 9.98% | 59,002 | 118,181 | 51,980 |
| D | 33.04% | 52,081 | 48,719 | 168,909 |
| E | 15.05% | 31,181 | 463,483 | 85,139 |

## Group intermittent / low, lead time 7

| rule | lost demand | average stock (units) | orders | days with lost demand |
|---|---|---|---|---|
| A | 32.82% | 15,595 | 76,743 | 121,084 |
| B | 15.64% | 22,354 | 133,843 | 56,969 |
| C | 12.39% | 22,835 | 146,347 | 45,003 |
| D | 35.70% | 16,410 | 98,665 | 124,039 |
| E | 18.71% | 14,973 | 269,986 | 69,606 |

## Group intermittent / medium, lead time 7

| rule | lost demand | average stock (units) | orders | days with lost demand |
|---|---|---|---|---|
| A | 33.14% | 30,570 | 100,720 | 273,549 |
| B | 12.75% | 46,326 | 202,382 | 101,862 |
| C | 10.02% | 47,643 | 221,023 | 79,770 |
| D | 31.75% | 38,504 | 100,276 | 244,320 |
| E | 15.04% | 27,820 | 630,608 | 126,229 |

## Group regular / high, lead time 7

| rule | lost demand | average stock (units) | orders | days with lost demand |
|---|---|---|---|---|
| A | 33.12% | 86,559 | 61,514 | 259,568 |
| B | 9.18% | 138,800 | 129,775 | 64,646 |
| C | 7.60% | 140,868 | 137,420 | 53,928 |
| D | 27.08% | 136,289 | 52,803 | 185,959 |
| E | 9.94% | 69,895 | 691,245 | 88,131 |

## Group regular / medium, lead time 7

| rule | lost demand | average stock (units) | orders | days with lost demand |
|---|---|---|---|---|
| A | 31.78% | 10 | 36 | 112 |
| B | 6.90% | 15 | 77 | 32 |
| C | 4.98% | 16 | 82 | 23 |
| D | 19.26% | 17 | 30 | 63 |
| E | 7.70% | 9 | 283 | 36 |
