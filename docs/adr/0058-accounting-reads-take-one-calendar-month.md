# ADR 0058: Accounting reads take one calendar month, and a month's estimates are final before they carry numbers

- **Status:** Proposed
- **Date:** 2026-12-25
- **Deciders:** Software architect (The Architect); approval: the tech lead (Morpheus). The Security engineer (The
  Keymaker) wrote the rule (C-SN-07, C-SN-08); the Backend engineer (Tank) builds it, and the Frontend engineer
  (Trinity) moves the console's reads to it
- **Applies:** D986; C-SN-07, C-SN-08; AB-100, AB-101; TM-39; OQ-171, OQ-172; R36.2, R36.8; D1019 (a day's time
  waits for the replay bound)
- **Amends:** the parameters of `accountingTime`, `accountingEstimates` and `accountingExport`, a breaking change made
  before v1 is released

## Context

The threat model's "Accounting figures by difference" shows that the accounting reads let a reader learn one
person's time without reading it: two estimates reports over periods that differ by one finished step, one report
read before and after a step finishes, a time report's total minus its shown groups, and two time reports whose
periods overlap. The 3-person minimum of R36.2 held inside each answer, never between answers. Each read took any
`from` and `to`, to the second, and a kind of work's estimate row was its last 20 samples, a window that moves with
every finished step.

## Decision

1. **One partition: the calendar month.** The three reads take `month=YYYY-MM`, required, in the organization's time
   zone. `from`, `to` and `tz` answer 422 validation, and `group_by=week` too, since weeks do not nest in months.
2. **Estimates: final months, canonical rows, fixed blocks.** A month's rows are the steps and runs whose first close
   falls in it, their items, and one row per kind of work, built once per project and month; filters select rows of
   that set and never rebuild one. A kind of work's row is its last complete block of 20 samples, blocks fixed from
   the kind's first sample in the project. A run is a sample at its end, and a step of a done run at its first close,
   or at its run's end when that is later: a step whose run ends after its month is final joins the month the run
   ends, and never changes or renumbers a final month's block. A kind's row appears only in a month where work of
   that kind closed: a step sampled in the month its run ends counts toward its kind's blocks there, but adds no
   row when that month has no other work of its kind (D1041). Rows carry numbers only once the month is final: ended,
   and 7 days past, the longest replay the server accepts for activity (the outage buffer's limit, R8.12, D643;
   OQ-172). A row whose work spans months carries numbers only when each month's part is empty, the reader's own, or
   covers at least 3 people.
3. **Time: ended days and a total that cannot be subtracted.** The time report and the export cover the month through
   its last ended day. The total carries a number only when the groups the answer withholds together are none, the
   reader's own, or cover at least 3 people, and, in the current month, when each ended day's part is so too. An
   ended day counts others' time only once 7 days have passed after its end, in the organization's time zone, the
   same replay bound as the estimates (D1019): a younger day is a group of the reader's own time with suppressed
   "the day is not final", and the total and the other groups count only the reader's own time of it.
4. **A run's calibration uses the same blocks (OQ-171).** `Run.calibration` takes the last complete block of 20, so a
   run start and an estimates report count the same samples, and two run starts cannot be subtracted.

## Options considered

| Option | Gains | Costs | Verdict |
| --- | --- | --- | --- |
| **A. One calendar month, final figures, fixed blocks (chosen)** | Closes every difference the threat model found; one rule for three reads | A month's estimates wait 7 days after it ends; a week view is gone | Chosen (D986) |
| B. Any period, with a minimum length | Flexible | Two overlapping periods still differ by a slice of one person's time | Rejected |
| C. Add noise to the figures | Keeps any period | Figures no longer add up, and accounting exports must be exact | Rejected |

## Consequences

- Clients change: the console's item page reads `accountingTime` without a period today and must send the month; the
  server's web tests send `from` and `to`. Both move with the server build.
- A month's estimates appear 7 days after it ends, in the organization's time zone.
- A replay that arrives later than 7 days is refused for activity, as the outage buffer already drops it.
- Others' time on a day appears 7 days after the day ends, so a replay inside the bound can no longer change a day
  someone already read with others' time in it, and two reads cannot be subtracted to show one person's late time.
  The reader's own time shows at once. A month's time report changes for 7 days after the month ends, as its
  estimates wait for the same bound.
