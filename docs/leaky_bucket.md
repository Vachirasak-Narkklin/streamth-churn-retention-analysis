# Leaky Bucket: What Churn Costs

**Question:** How much revenue does churn take away, where does it leak, and what is each fix worth?

Run: `python src/run_sql.py`, `python src/survival.py`, `python src/intervention.py`, then `python src/leaky_bucket.py`.

**MRR** (monthly recurring revenue) = list price of every active subscription, annual plans divided by 12. Promo discounts are left out to show the underlying business.

## 1. The bucket over the last 12 months (facts)
![MRR bridge](../reports/figures/leaky_bucket_waterfall.png)

`sql/07_mrr_bridge.sql` splits every month into money in and money out. The bridge reconciles to the baht in all 34 months (checked in `tests/test_leaky_bucket.py`).

| Nov 2025 – Oct 2026 | MRR (THB) | Subscriptions |
|---|---|---|
| Opening (1 Nov 2025) | 2,990,765 | 14,877 |
| + New customers | +4,497,744 | +22,666 |
| + Win-backs | +394,401 | +2,039 |
| − Cancelled (voluntary) | −2,580,496 | −13,169 |
| − Payment failed (involuntary) | −612,649 | −3,286 |
| = Closing (31 Oct 2026) | 4,689,765 | 23,127 |

MRR grew 57%, but **65 THB of every 100 THB won only replaced what churn took away**. Without churn, the same acquisition effort would have taken MRR to about 7.9M instead of 4.7M.

## 2. Where it leaks (facts)
Share of the 3.19M THB of MRR lost in the last 12 months:

| By | Biggest leak | | Other |
|---|---|---|---|
| Tenure at churn | **Months 1–3: 50%** | | Months 4–6: 16%, 7–12: 16%, 13+: 18% |
| Type | Voluntary: 81% | | **Payment failure: 19%** |
| Plan | Standard: 43% | | Premium: 34%, Basic: 20%, Annual: 3% |
| How they joined | Full price: 64% | | **Promo: 29%**, win-back: 7% |
| Channel | Organic: 31% | | Social ads: 27%, search: 15%, telco bundle: 15%, referral: 12% |

Half of all lost revenue walks out in the first three months.

## 3. Revenue at risk (estimate)
If the customers who churned in the last 12 months had instead renewed and then behaved like an average customer of the same tenure, they would have paid on average 8.7 more months over the following year: about **27.6M THB** of revenue. This is an upper bound on what retention could recover, since no programme keeps everyone.

## 4. The bucket has a ceiling
Projecting the monthly-plan business forward with today's acquisition (about 1,670 new monthly-plan customers a month, adding 335k THB of MRR) and today's renewal rates:

| | Monthly-plan MRR | Net MRR added that month |
|---|---|---|
| Oct 2026 (now) | 3.82M | |
| Nov 2026 | 3.91M | +87k |
| Oct 2027 | 4.61M | +51k |
| Oct 2028 | 5.08M | +30k |
| Long run | **5.76M** | 0 |

Monthly growth falls by 40% within a year even though acquisition stays the same, because churn rises with the base: by Oct 2027 it removes 330k THB of MRR a month against 335k added. At current churn the monthly-plan business can never exceed about **5.76M THB MRR**; today it is at 66% of that ceiling. Acquisition alone only raises the ceiling in proportion; lower churn raises it for every future customer.

## 5. What each fix is worth (projection, Nov 2026 – Oct 2027)
![Scenarios](../reports/figures/leaky_bucket_scenarios.png)

| Scenario | Extra MRR in Oct 2027 | Extra revenue, 12 months (after cost) | Same as extra signups / month | Long-run ceiling |
|---|---|---|---|---|
| Month-3 churn −2 pts (15.9% → 13.9%) | +46k | +327k | 31 | +2% |
| Month-3 churn −5 pts (15.9% → 10.9%) | +114k | +818k | 77 | +5% |
| **Payment recovery 35% → 60%** | **+219k** | **+1,509k** | **148** | **+13%** |
| Activation +10 pts for new customers (38% → 48%) | +56k | +312k | 38 | +5% |
| Retention outreach plan | +109k | +325k (cost 443k) | 74 | +6% |
| All five combined* | +501k | +2,960k | 339 | +33% |

*Combined is approximate: the effects overlap, e.g. outreach saves some of the same month-3 customers.

**How the scenarios were built**
- *Month-3 churn:* voluntary renewal loss at the third renewal, measured at 15.9% of MRR over the last 12 months, lowered by 2 or 5 points.
- *Payment recovery:* 34.6% of failed payments are recovered by a retry within 5 days today (measured from `payments`). Raising that to 60% (smarter retries, card-expiry reminders, PromptPay / TrueMoney as backup) cuts payment-failure churn by 39%.
- *Activation:* 38.4% of new customers watch 3+ titles in their first week. The Cox model's hazard ratio for activation (0.57) is applied to 10 points more new customers; existing customers are unchanged.
- *Retention outreach:* the budget-optimal plan from the intervention analysis keeps about 62 of 1,144 monthly cancellations (5.5%) for 36.9k THB a month.
- *Signup equivalent:* how many extra new customers per month would produce the same MRR in Oct 2027.

## What this means
1. **Fix billing first.** Recovering failed payments is the largest single gain, worth as much as about 150 extra signups a month, and it needs no discount. This matches the competitor review analysis, where money-and-trust problems were the strongest churn signal.
2. **The first 90 days are half the leak.** Cutting month-3 churn by 5 points is worth 77 signups a month; onboarding and activation work belong here.
3. **Outreach is the smallest lever** once its cost is counted. It is worth running, but it should not be the centrepiece.
4. **Together, the fixes raise the ceiling by about a third.** That is the difference between a business that stalls at 5.8M MRR and one that keeps growing on the same acquisition budget.

## Caveats
- Month-3, recovery and activation changes are targets, not measured effects; outreach uses the intervention plan's assumed save rates.
- The projection holds acquisition, prices and plan mix at the last 12 months' level and treats a 30-day billing period as a month. Annual plans (about 19% of MRR, 0.87M THB) are held flat, as no scenario targets them.
- Data are synthetic.
