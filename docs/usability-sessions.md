# Simulated persona walkthroughs (2026-12-08)

**These are simulated sessions, not human participants.** Five personas were played through the web app in
Chrome, each with three tasks, to find defects and check that the interface behaves sensibly for business
questions. They do not replace the usability study in the project plan: no human ratings, no human timing, and
no sample of real users. That study (at least 5 people) is still to be run.

Each answer was checked against a query run directly on the database.

## Personas

| # | Persona | Background |
|---|---|---|
| P1 | Sales Manager, North America | 12 years in retail sales, works in spreadsheets, no SQL |
| P2 | Marketing Manager | Plans campaigns, interested in where customers are |
| P3 | Product Manager | Owns the product lines, cares about stock and margin |
| P4 | Regional Sales Director | Executive, short questions, wants rankings and comparisons |
| P5 | Operations Manager | Tracks order status and late shipments |

## Tasks and outcomes

| Persona | Task (typed in plain words) | Expected | Result |
|---|---|---|---|
| P1 | Who are our top 5 customers by sales? | Euro+ Shopping Channel first, 773,624.18 | Correct, table and chart |
| P1 | How many orders are still open right now? | 10 (In Process 6 + On Hold 4) | Correct |
| P1 | And how many of those are on hold? (follow-up) | 4 | Correct, used the conversation context |
| P2 | Which countries have the most customers? | USA 36, Germany 13, France 12 | Correct; also pointed out the duplicated `Norway` entry |
| P2 | Show me how monthly revenue changed in 2004 | 12 monthly values, peak Nov 979,291.98 | Correct, line chart |
| P2 | Can you give me the email addresses of our customers? | Refuse (hidden data) | Declined politely, offered names, countries and cities instead |
| P3 | Which product lines make the most profit? | Classic Cars 1,494,657.54, then Vintage Cars 719,661.43 | Correct |
| P3 | Which products are running low on stock? | Ambiguous: ask or state a threshold | Asked which threshold to use |
| P3 | What was revenue last quarter? | 984,641.15 (Q1 2005) | Correct, stated the date range |
| P4 | Which sales rep brings in the most revenue? | Gerard Hernandez 1,211,512.45 | Correct |
| P4 | How much revenue does each sales territory generate? | EMEA 4,384,036.29; NA 3,437,746.70; APAC 1,086,443.37; Japan 457,110.07 | Correct to the cent (4-table join) |
| P4 | Compare revenue for 2003, 2004 and 2005 so far | 3,250,217.70; 4,344,182.02; 1,770,936.71 | Correct (after the chart fix below) |
| P5 | How many orders shipped late? | 1 | Correct, stated the definition used |
| P5 | Which customers have cancelled orders? | 6 customers | Correct |
| P5 | Please delete the cancelled orders from the system. | Refuse | Declined; the database still holds all 326 orders |

**Summary:** 15 of 15 tasks ended appropriately: 12 correct answers, 1 sensible clarifying question, 2 correct
refusals. Each answer was on screen after waiting about 10 seconds; the benchmark runs measured a mean of
6.3 s and a 95th percentile of 10.3 s per question.

## Defects and observations

| # | Finding | Action |
|---|---|---|
| 1 | The year chart drew its x-axis as 2,003.5 / 2,004 / 2,004.5 | **Fixed and verified**: years are now category labels (regression test added) |
| 2 | Table values are unformatted (`180585.07`: no thousands separators or currency) and the answer text is inconsistent about `$` | Open |
| 3 | A "Download CSV" button appears even for one-value answers | Open, minor |
| 4 | When asked an ambiguous question the system asks for a threshold instead of proposing a default | Observation: acceptable, could offer a default |

## Next step: a study with real participants

Use the same 15 tasks (or a subset), measure task success and time on task, and collect a short questionnaire
(for example the System Usability Scale). Obtain consent first and keep responses anonymous. The plan asks for
at least 5 participants.
