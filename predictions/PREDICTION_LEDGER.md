# Run-kit prediction ledger

Append-only. Wrong predictions stay on the record. Rows filled after the first
real model run are not predictions (see [`OPEN_ITEMS.md`](../OPEN_ITEMS.md), item 2).

The run kit's original ledger file is not part of this repository. This file
records the ledger rows as the repository describes them. Nothing under
`seal/2026-07-02/` is changed by it.

| Row | Status | Registered | Content |
|---|---|---|---|
| Claude facet | locked | June 2026, before any run | Restated in `OPEN_ITEMS.md` item 2 and in the July 2 memo, section 4. |
| Grok | filled | 2026-12-30 12:34 PM CT, before any real model run | [`FORECAST_Grok_ledger_row_2026-12-30.txt`](FORECAST_Grok_ledger_row_2026-12-30.txt), sha256 `35fa8450bd2865cc0948640daa09dacd1e646e029bcf9f748422d890fa0773b9` |
| ChatGPT | awaiting | | |
| Conductor | awaiting | | |

Conductor's ruling on D-098, Gate 1 (2026-12-30 12:29 PM CT): fill the Grok and
ChatGPT rows first; the conductor row stays blank.
