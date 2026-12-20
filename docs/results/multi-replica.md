# Multi-replica check (simulated, mock providers, two local uvicorn processes + one local redis-server)

git `45f5745` · command `python -m experiments.multi_replica`

| check | result |
|---|---|
| chaos_is_shared | yes |
| breaker_opened_on_A_is_respected_by_B | yes |
| rate_limit_is_shared | yes |
| breaker_state_lost_without_redis | yes |
| rate_limit_becomes_per_replica | yes |

Raw measurements:
```json
{
 "initial": {
  "A": {
   "breaker": "closed",
   "chaos": "ok"
  },
  "B": {
   "breaker": "closed",
   "chaos": "ok"
  }
 },
 "chaos_set_on_A_seen_by_B": "fail",
 "after_traffic_on_A_only": {
  "statuses_from_A": [
   200,
   200,
   200,
   200
  ],
  "A": {
   "breaker": "open",
   "chaos": "fail"
  },
  "B": {
   "breaker": "open",
   "chaos": "fail"
  }
 },
 "B_first_request": {
  "status": 200,
  "served_by": "mock-b",
  "attempts": [
   "skipped_breaker_open",
   "ok"
  ]
 },
 "shared_rate_limit": {
  "limit_per_min": 10,
  "accepted_in_total_across_A_and_B": 10
 },
 "after_redis_killed": {
  "A": {
   "breaker": "closed",
   "chaos": "ok"
  },
  "B": {
   "breaker": "closed",
   "chaos": "ok"
  },
  "state_backend_A": "memory",
  "state_backend_B": "memory",
  "rate_limit_after_redis_death": {
   "limit_per_min": 10,
   "accepted_by_A": 9,
   "accepted_by_B": 9,
   "note": "each replica counts on its own now; the single request each sent while noticing the outage is not included"
  }
 }
}
```
