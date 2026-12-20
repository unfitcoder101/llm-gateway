# ADR 0007: Response cache and cost-aware routing

**Status:** accepted. **Both features are OFF by default** (`CACHE_ENABLED`, `ROUTING_MODE=off`).

## Decisions
- **Exact cache first, semantic second and opt-in.** Exact match is safe: same tenant, feature, trust level, system prompt, sampling params and user text. Semantic matching (`CACHE_SEMANTIC=true`) is separate because wrong hits are harmful.
- **Only cache** successful, non-empty, non-truncated, tool-free replies to requests with `temperature <= 0.2`. Never cache errors or streams.
- **Namespaced and bounded**: LRU, `CACHE_MAX_ENTRIES`, TTL. In-process per replica (documented: replicas do not share; a shared Redis cache would add cost and a data-leak surface).
- **Threshold comes from data**: `docs/results/semantic-sweep-*.md`. The char-trigram embedder cannot separate paraphrases from near-misses at any threshold (it is a spelling matcher). A real local embedder (all-MiniLM-L6-v2) still reused 13% of near-misses at 0.90 and 10% at 0.95 on our 60 hand-written pairs. Default threshold 0.95 and off by default, until measured on your traffic.
- **Routing**: a catalog (`core/catalog.py`) with price CONFIG, a transparent complexity score, an optional offline-trained classifier, and an optional cascade. The other tier always stays in the list as failover.
- **ML inference is pure Python**, not numpy: the net is 10x8x1 and the image stays dependency-free. (The brief said numpy-only; this is a deliberate, documented deviation.)

## Consequences
- Routing evidence is synthetic (see `docs/results/routing-synthetic.md`): it demonstrates the cost/quality trade-off mechanism, not real model quality.
- Cascade validation catches only checkable failures (empty, truncated, invalid JSON, refusal). Fluent wrong answers are not caught.
