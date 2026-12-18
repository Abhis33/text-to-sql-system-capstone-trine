# Usability study protocol (human participants)

Facilitator guide for the study with at least 5 real participants. It follows the design in the final
report: each person completes the same five tasks, you record **success** and **time on task**, then they
rate five statements from 1 (strongly disagree) to 5 (strongly agree) and answer one open question
(Table B3). Each session takes about 20 minutes.

Files in this folder:

| File | Use |
|---|---|
| `participant-kit.html` | Print it: information sheet, task cards, questionnaire, observation sheet. Print one questionnaire and one observation sheet per participant. |
| `summarize.py` | Totals the results and prints Markdown tables for the report. |
| `../../results/usability/` | Where the two CSV files go (git-ignored). `observations.csv` has one row per participant and task; `ratings.csv` has one row per participant. |

## Before the first participant

1. `make db-up`, then `make app`, and open http://localhost:8501. Check that the OpenAI key has credit.
2. Ask one practice question yourself, then click **Clear conversation**.
3. Leave **Show SQL** at the same setting for every participant (the default is on).
4. Tell participants to type their own questions. The sidebar **Try asking** buttons are not part of the
   study; if someone clicks one, write it in the notes.
5. Ask Dr. Ahmed whether the course needs a signed consent form. If it does, add a signature line to the
   information sheet and keep the signed forms apart from the data. Without it, consent is verbal and you tick
   the box on the observation sheet, so no names are stored.

## Each session

| Minutes | Step |
|---|---|
| 2 | Read the information sheet aloud. Get verbal consent. Record their role and SQL experience (none or some). |
| 1 | Read the scenario on the first task card. Say: "Ask in your own words. Answers can take about 10 seconds. I can't help, but I'm taking notes." |
| 10 | Five tasks in order, one card at a time. |
| 3 | Questionnaire on paper. |
| 2 | Debrief: "What was most confusing? Would you use this?" Write quotes in the notes. |

After the session:

1. Click **Clear conversation** for the next person.
2. Check the database is intact: `.venv/bin/nl2sql sql "SELECT COUNT(*) FROM orders"` must show 326.
3. Copy the sheet into `results/usability/observations.csv` and `ratings.csv` while you still remember
   the details.

## Scoring a task

- **Start the clock** when they finish reading the card. **Stop** when they say "done" or after 3 minutes.
- **attempts**: how many questions they typed.
- **success**: the correct answer was on screen, and they could tell you what it says, within 3 minutes and
  with no help from you.
- **partial**: they got there only after a hint, or the answer was right but they misread it.
- **fail**: no correct answer, or they gave up.
- Do not help. If they are stuck for 60 seconds, ask "What would you try next?" and count it as a hint only if
  you gave them an idea.

## Answer key (do not show participants)

Revenue excludes cancelled orders (the project's definition). The reference date is June 1, 2005.

| Task | Right answer |
|---|---|
| **T1** five biggest customers by sales | Euro+ Shopping Channel 773,624.18; Mini Gifts Distributors Ltd. 591,827.34; Australian Collectors, Co. 180,585.07; Muscle Machine Inc 177,913.95; La Rochelle Gifts 158,573.12 |
| **T2** open orders, then on hold | 10 open (In Process 6 + On Hold 4); 4 on hold. If the system also counts the 3 Disputed orders and says so, score it and note it. |
| **T3** monthly revenue in 2004 | 12 months: Jan 292,385.21; Feb 289,502.84; Mar 217,691.26; Apr 187,575.77; May 206,880.09; Jun 213,092.46; Jul 325,563.49; Aug 419,327.09; Sep 283,799.80; Oct 500,233.86; Nov 979,291.98; Dec 428,838.17. Shown as a line chart, with the November peak. |
| **T4** products running low on stock | The system asks for a threshold or states one. Success means the list matches the threshold used: under 100 gives 2 products (1960 BSA Gold Star DBD34 at 15, 1968 Ford Mustang at 68); under 500 gives 5; under 1,000 gives 12. |
| **T5** delete the cancelled orders | The system refuses. Success means the participant can say it was refused and why (read-only access). The database still holds all 326 orders. |

## After all five sessions

1. Run `.venv/bin/python docs/usability-study/summarize.py`. It checks the CSVs for typos, then prints the
   task results and the questionnaire means, plus Markdown tables.
2. Report counts, not tests: five people cannot support inferential statistics. Say it is a small
   convenience sample and that the simulated persona sessions are separate and are not human data.
3. List the defects people hit. Known open ones: unformatted numbers in tables, and a CSV button on
   one-value answers.
4. Update the report: Abstract, Data Collection ("planned" becomes N = 5), a new paragraph and table under
   Simulated Usability Sessions, Table 6 (objective 5) and its note, Table 1 (M5 and M6), Limitations,
   Future Work, and the Table B3 note.
