# Executive Summary: Reducing Revenue Lost to Churn

**StreamTH (fictional Thai streaming service) · data to 31 Oct 2026 · all customer data synthetic**

## The problem
StreamTH grew monthly recurring revenue (MRR) by 57% in the last 12 months, to **4.69M THB**. But churn removed **3.19M THB** of MRR over the same period: **65 THB of every 100 THB won only replaced what was lost.** At current churn, the monthly-plan business will stop growing at about **5.76M THB MRR** even if acquisition continues at today's pace. It is already at 66% of that ceiling. More acquisition spend alone will not fix this.

## Where the revenue leaks
- **The first 90 days.** Half (50%) of lost MRR comes from customers in months 1–3. Churn peaks at the third renewal (15.1% of remaining customers), and month-3 retention has stayed between 62% and 70% in every cohort since Jan 2024: a structural onboarding problem, not a seasonal one.
- **Failed payments.** 19% of lost MRR is involuntary. Only 34.6% of failed payments are recovered today.
- **Promo signups.** Customers who joined on a 50%-off offer churn faster from month 2 onward and account for 29% of lost MRR.
- **Engagement, not genre.** Customers who watch 3+ titles in their first week are 43% less likely to churn. What people watch barely differs between churners and renewers; how much they watch does.
- **Unresolved problems.** Two or more unresolved support tickets double churn risk.

## What each fix is worth (next 12 months, after programme cost)
| Fix | Extra revenue | Equal to extra signups / month |
|---|---|---|
| **Recover failed payments: 35% → 60%** (smart retries, PromptPay / TrueMoney backup) | **+1.51M THB** | 148 |
| Cut month-3 churn by 5 points (onboarding, step-down price after promo) | +0.82M THB | 77 |
| Raise first-week activation by 10 points (personal recommendations) | +0.31M THB | 38 |
| Targeted retention outreach (SMS / calls from the early-warning list) | +0.33M THB | 74 |
| **All fixes together** (effects overlap) | **+2.96M THB** | 339; growth ceiling +33% |

## Retention outreach: what works and what does not
- An early-warning model scores every customer 21 days before renewal. Its top 5% list is **4.2× more likely** to contain a canceller than random, and alerts arrive a median of 10 days before the cancel request. A simple SQL scorecard gets most of the way there and is kept as a fallback.
- **SMS / push** pays off if it keeps just 0.9% of would-be cancellers in the top 10%.
- **Calls** pay off only for the riskiest 5%, prioritising Premium customers and those with open tickets.
- **Blanket discounts lose money at every level** because 78% of recipients would have stayed anyway. Offer the discount on the cancellation page instead, where it reaches only people who are leaving.
- About half of cancellations give no behavioural warning, so outreach cannot replace product and billing fixes.

## Recommendations
1. **Now:** fix payment recovery (retry logic, card-expiry reminders, local wallet backup). It is the largest gain and needs no discount.
2. **Next quarter:** redesign the first 90 days around activation, and replace the month-2 full-price jump for promo customers with a step-down price.
3. **Run a 4-month experiment** on the riskiest 10% each month: holdout vs SMS vs call. Measure saves and any backfire before scaling.
4. **Pilot a group plan** for Basic-plan, promo and 18–24 customers, who most often leave for shared accounts.

## Caveats
Costs, save rates and scenario sizes are assumptions; the conclusions hold across the ranges tested, but the baht figures do not. The data are simulated to test the method, not to describe a real company. Details: [README](../README.md).
