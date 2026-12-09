Notes for the memo (messy, from a planning call)

- decision: which way to move our internal reporting off the old warehouse. Old one's licence renews 30 June 2027, renewal quote is 410K/yr, up from 290K.
- three options on the table
  - 1) renew and stay. 410K/yr. no migration work. but we keep hitting the concurrency limit at month end (12 incidents last close cycle), and vendor lock-in gets worse.
  - 2) move to a managed cloud warehouse (the one Data Eng prefers). est 240K/yr run cost + 350K one-off migration (3 engineers x 5 months). month-end concurrency solved. team already knows SQL dialect mostly.
  - 3) open lakehouse on object storage + open table format + our own query engine. est 150K/yr run + 600K one-off (4 engineers x 7 months), plus need 1 platform engineer ongoing (~140K). most flexible, no lock-in, but we've never run this ourselves.
- finance wants payback under 3 yrs. option 2: saves 170K/yr vs renew so payback ~2.1 yrs. option 3: saves 260K/yr minus 140K eng = 120K/yr net, payback 5 yrs.
- risks: migration slips past 30 June (then we pay a 6-month extension at 230K). mitigate by starting by 1 Feb and moving the month-end reports first. data quality drift during dual-run. need 2 close cycles of dual-run to sign off.
- Priya (Data Eng lead) owns migration plan, due 20 Jan. Marco (Finance) owns business case sign off by 27 Jan. Steering decision 3 Feb.
- recommendation from the call: option 2, revisit open lakehouse in 2029 when we have platform people.
- someone asked about security review, needs to happen before contract, ~3 weeks, owner: security team (Lena).
