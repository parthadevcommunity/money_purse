# BSE fact validation sample

- Review date: 2026-12-02
- Sample: three highest-priority extracted filings from the review queue.
- Outcome: 0 facts staged as `VERIFIED`; no candidate amount had sufficiently reliable row, column, and entity attribution from the stored text extraction.

## Findings

| Symbol | Filing | What the extracted document establishes | Why no metric was staged |
|---|---|---|---|
| HAZOOR | 2026-09-30; official BSE attachment `09c3a797-b2d9-414d-bba0-b7eae3d5fffe.pdf` | Unaudited standalone and consolidated results; half-year cash flow; tables label amounts in lakhs. | The PDF contains both bases and multiple comparative columns. Text extraction separates table labels and values, so candidate numbers cannot be assigned to the correct row and column with confidence. |
| INDOKEM | 2026-09-30; official BSE attachment `0fcda22c-3ea4-ec0c-8dd9-4981a7be5f46.pdf` | Unaudited standalone and consolidated results; six-month statements; results and cash-flow tables label amounts in lakhs. | The extraction captures narrative subsidiary figures and some table labels, but not a reliable issuer-level row-to-value mapping. The narrative subsidiary amounts are not valid substitutes for group figures. |
| ISTLTD | 2026-09-30; official BSE attachment `ff4316d2-0c7d-4e1e-8005-b44f434f8204.pdf` | Unaudited standalone and consolidated results with limited-review reports; period and basis are identifiable. | Several clean amounts occur in the auditor's component/subsidiary discussion, not necessarily the listed issuer's consolidated result. They were excluded rather than attributed to the parent. |

## Parser conclusion

The common BSE parser is working for PDF text extraction, candidate-row generation, and provenance storage. It is **not yet a reliable financial-statement parser**: numeric tokens can include dates and row numbers, and table row/column relationships are lost. These sample filings therefore yielded no safe ranking facts. `REVIEW_REQUIRED` is the correct status; none was promoted to `VERIFIED`.

To fill ranking gaps from statement amounts, the next parser stage needs layout-aware PDF extraction (table cells with coordinates) or OCR/layout reconstruction, then issuer/basis/period/unit checks and comparable-period calculations. Direct ratios can be staged only when a report explicitly gives the metric and its value unambiguously.
