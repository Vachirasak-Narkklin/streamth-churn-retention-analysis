# Intervention Plan & ROI

**Question:** Which retention action pays off for which customers, how much should we spend, and how do we prove it works?

Run: `python src/run_sql.py`, `python src/early_warning.py`, then `python src/intervention.py`.

## What is measured and what is assumed
| Input | Source |
|---|---|
| Churn probability for each renewal | Gradient-boosting model, test period May–Oct 2026. Well calibrated: top 5% predicted 26.7%, actual 28.1%; top 5–10% predicted 16.4%, actual 16.1% |
| Who actually cancelled | Test-period outcomes |
| Value of keeping a would-be canceller | **Measured:** plan price × expected paid months over the next 12, from renewal rates at the same tenure. **Assumed:** a saved customer stays twice as likely to churn as a typical one. Result: about **1,030 THB** per save in the top 10% (ordinary renewer: about 1,500 THB) |
| Cost and save rate of each action | **Assumed**, then varied in the sensitivity analysis |

| Action | Cost per contacted customer | Assumed save rate |
|---|---|---|
| SMS / push with a personal recommendation | 2 THB | 5% |
| Retention call | 40 THB | 15% |
| 50% off next month | 2 THB to send + half a month's price for **everyone who pays next month**, including customers who would have stayed anyway | 25% |

*Save rate* = share of customers who would have cancelled but stay because of the action.

## 1. Which action pays off at which contact tier
![Net value by risk band](../reports/figures/intervention_by_band.png)

Net value per month at the assumed save rates:

| Contact tier | Contacts / month | Would cancel | SMS | Call | 50% off |
|---|---|---|---|---|---|
| Top 5% | 855 | 28% | **+10.7k** | +3.2k | −3.5k |
| Top 10% | 1,711 | 22% | **+16.0k** | −10.2k | −39.6k |
| Top 20% | 3,422 | 17% | **+22.6k** | −48.5k | −145.0k |

Looking at each band separately, a call earns +3.2k in the top 5% but loses 13.4k in the next 5%. SMS stays positive in every band (+10.7k, +5.2k, +6.6k).

**Why the discount loses:** in the top 10%, 78% of contacted customers would have renewed anyway. They all receive half a month free, costing about 137k THB a month to keep 95 customers worth 97k.

## 2. Sensitivity: how good does each action have to be?
![Sensitivity](../reports/figures/intervention_sensitivity.png)

Break-even save rate (the save rate at which net value is zero):

| Contact tier | SMS | Call | 50% off |
|---|---|---|---|
| Top 5% | 0.7% | 13.7% | 26.5% |
| Top 10% | 0.9% | 17.6% | 36.2% |
| Top 20% | 1.2% | 23.2% | 52.1% |

SMS almost cannot lose money if it changes anyone's mind. A call needs to keep roughly one in seven of the riskiest 5%. A blanket discount needs to keep more than a quarter of the riskiest 5%, and over half at the 20% tier.

### The hidden risk: sleeping dogs
Some customers who would have stayed may cancel *because* a message reminds them they are paying. With contact at the top 10%:

| Share of would-stay customers who cancel after contact | SMS net / month | Call | 50% off |
|---|---|---|---|
| 0% | +16.0k | −10.2k | −39.6k |
| 0.5% | +6.0k | −20.2k | −49.6k |
| 1% | −4.0k | −30.2k | −59.6k |
| 2% | −24.0k | −50.2k | −79.5k |

A backfire rate of just **1%** turns SMS into a loss, because four out of five contacted customers were going to stay. This rate is unknown, so any rollout needs a holdout group.

## 3. Choosing the action per customer, within a budget
Instead of one action per tier, each customer gets the action with the best expected value per baht, until the monthly budget runs out (expected value uses predicted probabilities; results are checked against actual outcomes).

| Monthly budget | Contacts | SMS | Calls | Discounts | Spend | Net value, realised |
|---|---|---|---|---|---|---|
| 10,000 THB | 4,853 | 4,846 | 0 | 7 | 9,999 | +31.3k |
| 30,000 THB | 10,889 | 10,715 | 92 | 81 | 29,999 | +40.3k |
| 60,000 THB+ | 11,605 | 11,324 | 151 | 131 | 36,899 | +40.3k |

The optimiser stops at about 37k THB a month: beyond that no further contact is expected to pay for itself. Looking at which action has the highest expected value for each customer, the three actions serve distinct groups:
- **Discount** only to the very riskiest (predicted churn ≥ 30%, average 42%), mostly Basic and Standard plans where half a month costs little.
- **Calls** to high-risk, high-value customers (predicted churn ≥ 15%; 75% Premium).
- **SMS** to a broad group of moderate risk (predicted churn ≥ 1.6%).

With an assumed 0.5% backfire rate, the same optimiser contacts only about 1,150 customers a month for about +10.5k, which shows how much the plan depends on that unknown.

## 4. Uplift segments: who should be contacted at all
A churn model ranks customers by *risk*. What matters for spending is *uplift*: how much the action changes the outcome.

| Segment | Meaning | Action |
|---|---|---|
| **Persuadables** | Leave without contact, stay with it | Target |
| **Sure Things** | Stay either way | Do not spend on them |
| **Lost Causes** | Leave either way | Do not spend on them |
| **Sleeping Dogs** | Stay unless contacted | Never contact |

The data contain no past campaigns, so uplift cannot be estimated yet. The plan uses observable proxies as **hypotheses** for the experiment to confirm (groups can overlap):

| Hypothesis | Customers / month | Churn at next renewal | Matching action |
|---|---|---|---|
| Lost cause? Top 10%, silent 30+ days | 101 | 25.2% | Exclude from paid actions |
| Persuadable? Top 10%, price-sensitive (Basic, or promo in months 1–3) | 1,127 | 22.6% | Step-down price or group plan |
| Persuadable? Top 10%, unresolved support ticket | 147 | 23.3% | Fix the issue, then call |
| Persuadable? Top 10%, not activated, months 1–3 | 1,360 | 21.9% | Personal recommendations (SMS) |
| Persuadable? Early binge on one title | 90 | 32.8% | Recommend the next series before the finale |
| Sleeping dog? 7+ months, ≤ 2 sessions in 30 days, outside top 10% | 1,651 | 4.8% | Do not contact |
| Sure thing: lowest-risk half | 8,556 | 2.6% | Do not contact |

## 5. Discounts belong in the cancel flow, not in outreach
The discount fails as outreach because most recipients were never leaving. Offered on the **cancellation page** instead, it only reaches people who are actively cancelling. Each customer it keeps costs about half a month's price (about 93 THB for the average top-10% canceller) against roughly 1,030 THB of value, so it pays off at almost any save rate. Customers who would have stayed never see it.

## 6. Group plan for shared-account leavers
| Measure (test period) | Value |
|---|---|
| Voluntary cancellations per month | 1,191 |
| Exit-survey response rate | 64.8% |
| "Joined a shared account" share of answers | 11.5% |
| Estimated shared-account leavers per month | **≈ 137** |
| … of whom joined someone else's StreamTH account | 47% |

Illustrative price: a 4-seat group plan at **115 THB per seat** (assumption; grey-market seats sell for about 20–55 THB, but with scam risk and no guarantee). The risk is cannibalisation: a solo subscriber moving into a seat pays less.

| Solo plan | Solo price | Change if they move to a seat | New paid seats needed to offset one switcher |
|---|---|---|---|
| Basic with ads | 99 | +16 | 0 (they pay more) |
| Standard | 219 | −104 | 0.9 |
| Premium | 349 | −234 | 2.0 |

The plan pays off if each Standard subscriber who downgrades is matched by about one new paid seat from people currently using shared accounts or leaving for them. Limiting the group plan (e.g. HD only, fewer simultaneous screens) protects Premium. Price and limits should be set with a pricing test before launch.

## 7. Experiment design
Randomise the riskiest 10% each month (about 1,710 customers): **holdout / SMS / call**. The discount is tested in the cancel flow separately.

Sample size per arm (two-sided α = 0.05, power 0.8; holdout churn 22.1%):

| Arm | Effect to detect (save rate) | Churn with action | Customers per arm | Months (3 equal arms) |
|---|---|---|---|---|
| Call | 15% | 18.8% | 2,321 | 4.1 |
| Call | 17.6% (break-even) | 18.2% | 1,664 | 2.9 |
| SMS | 5% | 21.0% | 21,721 | 38 |

- **Calls** can be evaluated in about four months.
- **SMS's save rate is too small to measure** at this volume (a 5% save rate needs about 22,000 customers per arm). Since SMS breaks even at about 1%, the experiment's job for SMS is a guardrail: confirm there is no large backfire among lower-risk recipients.
- Primary metric: cancellation at the next renewal. Guardrails: churn among contacted low-risk customers (sleeping dogs), complaint rate, and 3-month retention of saved customers (to check the "twice as risky" assumption).
- The results by segment turn the hypotheses in section 4 into a real uplift model.

## Recommendation
1. **Now:** SMS / push with personal recommendations to the top 10–20%, with a 10–20% holdout to measure backfire.
2. **Calls only for the top 5%**, prioritising Premium customers and anyone with an unresolved ticket.
3. **No blanket discounts.** Move the discount to the cancel flow; use outreach discounts only for the very riskiest customers if the experiment supports it.
4. **Run the holdout / SMS / call experiment for about four months**, then replace the proxies with measured uplift.
5. **Pilot a group plan** aimed at Basic, promo and 18–24 customers, with a pricing test that tracks Standard and Premium downgrades.

## Caveats
- Costs and save rates are assumptions; the conclusions above hold across the ranges shown, but the absolute baht figures do not.
- The value of a save assumes saved customers churn at twice the normal rate; if they behave like typical customers, every action looks better (about 1,500 THB per save instead of 1,030).
- Data are synthetic.
