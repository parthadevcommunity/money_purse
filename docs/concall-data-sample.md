# Concall data sample

One representative row per table. Values are generic placeholders.

## Parsed from transcript

### concall_transcripts

| id | symbol | quarter_end | fetch_status |
|----|--------|-------------|--------------|
| 1  | TCS    | 2026-09-30  | ok           |

### concall_segments

| id | concall_id | seq | speaker | role | section | text |
|----|------------|-----|---------|------|---------|------|
| 1  | 1          | 1   | CEO     | Management | MD&A | Revenue grew 5% year over year. |

### concall_qa

| id | concall_id | seq | question_speaker | question_text | answer_text |
|----|------------|-----|------------------|---------------|-------------|
| 1  | 1          | 1   | Analyst A        | What drove growth? | Management cited new deals. |

## LLM-extracted

### concall_summary

| concall_id | symbol | quarter_end | sentiment | summary |
|------------|--------|-------------|-----------|---------|
| 1          | TCS    | 2026-09-30  | positive  | Revenue grew and margins held. |

### concall_topic_stance

| symbol | quarter_end | topic | stance | summary |
|--------|-------------|-------|--------|---------|
| TCS    | 2026-09-30  | Revenue | positive | Growth was broad based. |

### concall_commitments

| symbol | quarter_end | metric | target_text | direction | quote |
|--------|-------------|--------|-------------|-----------|-------|
| TCS    | 2026-09-30  | Revenue growth | grow 5% | maintain | We aim to grow revenue 5%. |

### concall_qa_labels

| concall_id | seq | symbol | quarter_end | label | reason | quote |
|------------|-----|--------|-------------|-------|--------|-------|
| 1          | 1   | TCS    | 2026-09-30  | full  | Answered directly. | Management cited new deals. |
