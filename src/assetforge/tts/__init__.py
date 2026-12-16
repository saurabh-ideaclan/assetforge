"""Narration (text-to-speech) for picture books: Gemini TTS through the Batch API, with a durable ledger.

- `voices.py`: the 30 built-in voices, the vocal tags a children's book may use, and the owner's locked cast.
- `provider.py`: the Gemini adapter (batch + one-off calls) and an offline fake for tests and dry runs.
- `batches.py`: the ledger: page takes keyed by fingerprint, batches written ahead before submission, adopted after a
  crash (never resubmitted blindly), downloaded and ingested idempotently, reconciled so nothing is lost.
Plan: Fablewood `docs/NARRATION_TTS_PLAN.md`.
"""
