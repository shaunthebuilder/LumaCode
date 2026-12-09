# Brief: customer onboarding redesign

Company: Tallyline, a B2B invoicing and payments platform for mid-size firms (200 to 2,000 staff). 1,840 paying customers. Annual recurring revenue 46.2M (USD).

## The problem
- New customers take a median of 19 days from contract signed to first invoice sent through Tallyline ("first value"). Best-in-class peers report 5 to 7 days.
- 31% of new customers never send a first invoice within 60 days. Of those, 58% churn within the first year.
- First-year churn: 14.6% in 2025, 17.9% in 2026 (rising). Customers who reach first value within 10 days churn at 6.1%; those who take longer churn at 22.4%.
- Onboarding needs 4.2 calls with our team on average. Each call costs about 180 in staff time.
- Top 3 blockers from 212 support tickets tagged "onboarding" (Jan to Oct 2026): ERP connection setup (41%), importing customer lists (27%), approval workflow configuration (19%). Other 13%.
- NPS from new customers at day 30: +12. Established customers: +41.

## What we tested
Pilot, July to October 2026, 64 new customers, against 70 in the same period on the old flow:
- Guided setup with prebuilt connectors for the 5 most common ERPs, a CSV import with auto column matching, and approval templates.
- Median time to first value: 6 days (pilot) vs 18 days (control).
- Never reached first value within 60 days: 9% (pilot) vs 30% (control).
- Onboarding calls per customer: 1.6 (pilot) vs 4.3 (control).
- Day-30 NPS: +38 (pilot) vs +14 (control).

## Options
A. Keep the current flow, add two onboarding specialists. Cost 0.3M a year. Expected effect: small; calls are the bottleneck, not people.
B. Roll out the piloted guided setup to all new customers. Cost 1.2M one-off (two squads for two quarters) plus 0.15M a year to maintain connectors. Expected: first-year churn back to about 12% within a year.
C. Rebuild onboarding as a full self-serve product with an in-app assistant. Cost 3.5M, 12 months, unproven.

## Money
- Each point of first-year churn is worth about 0.38M ARR a year at current new-customer volumes (about 520 new customers a year, average contract 25K... use 0.38M as given by Finance).
- Option B: if churn drops from 17.9% to 12%, that's 5.9 points, about 2.2M ARR a year protected. Onboarding call savings: about 0.2M a year.
- Payback for B: under two quarters after rollout.

## Risks for B
- ERP connector maintenance as ERP vendors change APIs. Mitigation: contract tests, 0.15M a year budget.
- Pilot customers may have been more motivated (self-selected). Mitigation: staged rollout with a holdout group for one quarter.
- Two squads pulled off the reporting roadmap for two quarters. Mitigation: reporting features slip one quarter; Sales agreed.

## Plan for B
- January: staffing, connector hardening.
- February to March: staged rollout to 50% of new customers, holdout 50%.
- April: full rollout if time to first value under 8 days and no rise in support tickets.
- June: review churn impact with leadership.

## The ask
Approve 1.2M one-off and 0.15M a year. Name a sponsor from Customer Success. Decision needed by 15 January 2027.

Audience: CEO, CFO, CRO, VP Customer Success. 20-minute slot.
