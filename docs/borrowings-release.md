# Borrowings reader: release checks

The new reader is off unless `SAAKSHYA_BORROWINGS_V2=1`. Gate thresholds and scoring are unchanged.

pdfplumber is not a dependency. Tables are read with the PDF word boxes already stored for each page, plus PyMuPDF, which the project already uses. A download was not made.

## Resolver

```
shortlist balance-sheet, borrowings-note and capitalisation pages with BM25, plus the page before and after
for each page:
    bind each year header to its own month and day, including a day glued to the year
    a blank header stays unbound, so a missing middle year cannot take the next year's amount
    read total, current and non-current cells; a printed dash is zero; a blank cell is unknown
for each period:
    if printed totals disagree beyond the coarser printed precision: conflict, emit nothing
    else if a printed total exists: use it
    else if both components exist for the same period, scope and unit: total = current + non-current (Decimal)
    else: unknown
emit a candidate only when gate 2 can see the value in a quote on the page
a derived sum that the page never prints is not emitted
```

## Candidate-selection prompt

Used only when two rows could be the total and the labels do not decide. The model returns an id or null. Python reads the number.

```
These are labelled cells from one page. Return only the id of the cell that is total borrowings
for the stated period, or null if none is. Do not return a number.
Period: {period}
Cells:
- {id}: label="{label}" parent="{parent}" period_end="{period_end}" scope="{scope}" unit="{unit}"
```

The current reader does not call a model. Ambiguous rows stay unemitted.

## Acceptance

- Flag off: Tonbo and Govindah extraction match the cached baseline.
- Flag on: Tonbo `financial.total_borrowings` is 129.716, 116.064, 78.135 and 95.626 for Q1FY2027, FY2026, FY2025 and FY2024, each from the printed Total Borrowings.
- Flag on: Govindah Q1FY2027 is 49.961 from `Total debts (C) 4996.10`. FY years stay missing when the page prints no total, because gate 2 requires the value in the quote.
- Reversing year order or leaving a middle header blank does not move a value into another year.
- A missing component stays unknown. Disagreeing printed totals stay unemitted.
- Usable-wrong stays 0. Formula mismatches stay 0.
- Cash-flow extension waits until these checks pass.
- Anchor OCR is deferred. Price-band and anchor filings dated after the case cutoff are not read. `[●]` stays undisclosed. Shares times price is already gate 4.
