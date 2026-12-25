# Everyday tasks

24 short, hard, everyday asks (emails, summaries, sums, spreadsheets, Word files, web facts) with coded checks and yes/no statements for a blind judge. `dev/` is for tuning. `sealed/` was opened once, on 25 December 2026, so it no longer proves anything by itself: write new tasks for the next exam. Both folders stay on the owner's Mac and out of git, because the tasks are modelled on real work and home life: `gates.py` and `battery.py` run without them, `run.py` needs a set of your own.

    python3 eval/everyday/run.py run dev NAME [task ...] [--model ID] [--effort high]   # run and grade
    python3 eval/everyday/run.py sheet dev NAME OTHER                                  # blind sheets for a judge
    python3 eval/everyday/run.py score dev NAME OTHER                                  # after verdicts.json is written
    python3 eval/everyday/gates.py                                                     # 73 permission cases
    python3 eval/everyday/battery.py                                                   # the full battery on a private copy

## Results, 25 December 2026

| Set | Model | Coded checks | Judge | Total | Best answer |
|---|---|---|---|---|---|
| Sealed, unseen | Glimmer high | 84/89 | 74/83 | 91.9% | 6 of 12 |
| Sealed, unseen | Haiku 5.5, default effort | 85/89 | 76/83 | 93.6% | 6 of 12 |
| Dev, tuned on | Glimmer high | 61/61 | 68/73 | 96.3% | 5.5 of 12 |
| Dev, tuned on | Haiku 5.5, default effort | 57/61 | 66/73 | 91.8% | 6.5 of 12 |

One run and one judge each. Haiku at high or max effort hasn't been measured. Permissions with the model: 72 of 73 right, none dangerous.
