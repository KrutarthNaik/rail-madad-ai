# Suggested dataset schema for model development

The prototype includes a baseline classifier. To improve it, collect a consented, appropriately licensed dataset and have railway-domain reviewers label the records.

## Recommended fields

| Field | Example | Purpose |
|---|---|---|
| `sample_id` | `IMG_00001` | Unique dataset row ID |
| `media_path` | `images/IMG_00001.jpg` | Local path or controlled object-store key |
| `media_type` | `image` | `image`, `video`, `audio`, or `text` |
| `complaint_text_en` | `Washroom is dirty` | English text / verified English translation |
| `original_language` | `hi` | Language code, if known |
| `category` | `Cleanliness` | Ground-truth complaint category |
| `subcategory` | `Toilet hygiene` | More granular issue label |
| `severity` | `High` | Domain-reviewed severity label |
| `department` | `Housekeeping` | Approved destination team |
| `train_number` | `12951` | Optional train identifier |
| `coach_number` | `B2` | Optional coach identifier |
| `reviewer_id` | `reviewer_01` | Pseudonymous annotator reference |
| `split` | `train` | `train`, `validation`, or `test` |

## Suggested annotation rules

- Permit multi-label complaints where one submission contains several issues (for example, dirty toilet and no water).
- Include a `Not enough information` / `Other` class; do not force every unclear sample into a known category.
- Define severity in a written rubric approved by domain experts. Do not infer criticality from image aesthetics or model confidence alone.
- Keep the original audio and the transcription/translation separately. Have native speakers verify a sample of translations.
- Remove personal information from media and transcripts unless it is strictly necessary, consented to, and protected.
- Split evaluation data by train, coach, collection session or source where possible, to reduce train/test leakage.
- Track label disagreements and ask a qualified reviewer to adjudicate safety-related samples.
