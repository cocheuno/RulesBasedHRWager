"""An LLM as a picks source (a benchmark beside the engine and Racing Dudes; no rule reads it).

prompt.py builds a blind pre-race request per card; batch.py submits cards to the Message Batches API and collects
the answers; store.py keeps data/out/<card>.llm.json and turns it into picks and tickets for the comparisons."""
