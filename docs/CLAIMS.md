# Claims ledger

Every capability or number stated in `README.md`, `docs/INTERVIEW.md` and `docs/CONCEPTS.md`, with its evidence.
Status: **TEST** = an automated test pins it; **RESULT** = a saved run in `docs/results/` (all labelled *simulated, mock providers, local machine* or synthetic); **CODE** = true by construction, only readable in code, no test pins it; **UNVERIFIED** = never executed; do not rely on it.
`tests/test_claims.py` checks that every `tests/...::name` and `docs/results/...` path below exists, so a renamed test or deleted result breaks the build. It does not check that the *words* match the evidence: re-read when you change either.

## README: capabilities
| # | Claim | Evidence | Status |
|---|---|---|---|
| R1 | Ordered failover with breaker opening at >=5 results and >=50% failures in the last 10 | `tests/test_slice4_breaker.py::test_opens_at_50_percent_of_last_10`, `tests/test_slice4_breaker.py::test_needs_min_samples_before_opening` | TEST |
| R2 | Half-open: limited probes, success closes, failure re-opens | `tests/test_slice4_breaker.py::test_open_denies_until_cooldown_then_half_open_limits_probes`, `tests/test_slice4_breaker.py::test_probe_failure_reopens_with_fresh_timer` | TEST |
| R3 | Timeouts/5xx retried with backoff; 429 not retried and respects Retry-After; 401/403 stop with a clear 502 | `tests/test_slice3_errors.py::test_5xx_retried_then_next_provider`, `tests/test_slice3_errors.py::test_429_skips_without_retry_and_respects_retry_after`, `tests/test_slice3_errors.py::test_auth_error_no_retry_no_failover` | TEST |
| R4 | A 429 parks the provider via a cooldown, not the breaker | `tests/test_429_cooldown.py::test_one_429_parks_the_provider_and_the_breaker_stays_closed`, `docs/results/experiments.json` | TEST + RESULT |
| R5 | Retry budget stops retry storms | `tests/test_protect.py::test_retry_budget_stops_a_retry_storm`, `docs/results/experiments.json` | TEST + RESULT |
| R6 | Hedged backup call; loser cancelled; budget caps hedges | `tests/test_protect.py::test_hedge_wins_and_loser_is_cancelled`, `tests/test_protect.py::test_hedge_budget_caps_speculative_calls` | TEST |
| R7 | Per-provider concurrency limit with load shedding (503 + Retry-After) | `tests/test_protect.py::test_full_provider_is_shed_and_traffic_fails_over`, `tests/test_pipeline_http.py::test_overload_sheds_with_503_retry_after` | TEST |
| R8 | Streaming: failover only before the first chunk; mid-stream break is an explicit error event, never a duplicate | `tests/test_streaming.py::test_failover_before_first_chunk_is_invisible_to_the_client`, `tests/test_streaming.py::test_mid_stream_break_never_fails_over_and_never_duplicates` | TEST |
| R9 | Client disconnect cancels the upstream stream (real socket) | `tests/test_streaming.py::test_real_socket_disconnect_cancels_the_upstream_stream` | TEST |
| R10 | Stalled stream is cut off by the idle timeout | `tests/test_streaming.py::test_stalled_provider_mid_stream_is_cut_off_by_idle_timeout` | TEST |
| R11 | Redis with atomic Lua scripts; in-memory fallback when Redis dies | `tests/test_atomic.py::test_redis_outage_falls_back_to_per_process_memory`, `tests/test_slice6_state.py::test_kill_redis_keeps_serving_then_switches_back` | TEST (needs redis-server) |
| R12 | Sliding window blocks the 00:59/01:00 double burst | `tests/test_atomic.py::test_sliding_window_blocks_the_0059_0100_burst` | TEST |
| R13 | Tenant budgets cannot be overspent concurrently | `tests/test_pipeline_http.py::test_concurrent_requests_cannot_overspend_the_tenant_budget` | TEST |
| R14 | Idempotency keys replay without a second provider call | `tests/test_pipeline_http.py::test_idempotent_retry_replays_without_calling_the_provider_again` | TEST |
| R15 | Identical low-temperature in-flight requests share one provider call | `tests/test_pipeline_http.py::test_identical_low_temperature_requests_share_one_provider_call` | TEST |
| R16 | Run traces: steps grouped in order with attempts | `tests/test_trace.py::test_run_groups_steps_in_order_with_attempts` | TEST |
| R17 | Prompts stored as hash + redacted snippet unless opted in | `tests/test_trace.py::test_prompt_is_redacted_by_default`, `tests/test_trace.py::test_full_prompt_only_with_flag` | TEST |
| R18 | Tenant isolation of traces; closed without a token | `tests/test_trace.py::test_tenant_can_read_only_its_own_traces`, `tests/test_trace.py::test_endpoints_closed_when_no_token_configured` | TEST |
| R19 | Forensics separates the first observed failure from inferred causes; `confirmed` is never true | `tests/test_forensics.py::test_first_observed_failure_and_separate_inference`, `tests/test_forensics.py::test_invariants_hold_for_any_run` | TEST |
| R20 | Failed runs export to regression candidates (status needs_human_label), PII redacted | `tests/test_forensics.py::test_cli_find_group_export_promote`, `tests/test_forensics.py::test_export_redacts_pii` | TEST |
| R21 | 161 golden items, all labels still `draft` | `docs/results/evals-replay-baseline.json` (n=161), `STATE.md` | RESULT |
| R22 | Regression gate fails on a worse variant and passes on identical runs | `tests/test_evals_run.py::test_gate_passes_identical_runs_and_fails_the_seeded_worse_prompt`, `docs/results/evals-replay-worse.json` | TEST + RESULT |
| R23 | Judge must differ from the tested provider | `tests/test_evals_run.py::test_judge_must_differ_from_tested_provider` | TEST |
| R24 | Demo agent tools are confined (traversal, absolute paths, symlinks); NOT a production sandbox | `tests/test_agent_tools.py::test_dotdot_traversal_is_refused`, `tests/test_agent_tools.py::test_symlink_to_outside_file_is_refused_for_read_and_write` | TEST |
| R25 | Bench: expected answers never reach the agent | `tests/test_bench.py::test_perfect_policy_passes_all_tasks_and_expected_answers_never_reach_the_gateway`, `tests/test_bench.py::test_expected_answers_are_not_inside_the_workspace_or_reachable_by_tools` | TEST |
| R26 | Output contracts: invalid JSON/schema fails over as `bad_output`; each provider tried once; 502 when all invalid | `tests/test_bad_output.py::test_bad_output_fails_over_to_the_next_provider`, `tests/test_bad_output.py::test_every_provider_returns_junk_each_is_tried_once_then_none`, `tests/test_bad_output.py::test_all_providers_bad_gives_502_with_attempts_and_is_not_cached` | TEST |
| R27 | Bad output does not trip the breaker by default, and why | `tests/test_bad_output.py::test_counting_bad_output_lets_a_bad_prompt_take_a_single_provider_offline`, `docs/adr/0008-bad-output.md` | TEST |
| R28 | Streams cannot be validated before commit | `tests/test_bad_output.py::test_streaming_cannot_be_validated_and_says_so` | TEST |
| R29 | Exact cache with namespace isolation, LRU and TTL | `tests/test_cache_router.py::test_namespaces_isolate_tenant_system_prompt_and_trust`, `tests/test_cache_router.py::test_bounded_lru_and_ttl` | TEST |
| R30 | Routing modes keep the other tier as failover; cascade escalates on invalid output | `tests/test_cache_router.py::test_router_modes_pick_tiers_and_keep_failover`, `tests/test_cache_router.py::test_cascade_escalates_on_invalid_output_and_records_why` | TEST |
| R31 | Router trained offline in PyTorch; pure-Python inference matches PyTorch | `tests/test_ml_router.py::test_pure_python_matches_pytorch_when_torch_is_installed` (skipped without torch; ran in `.venv-ml`) | TEST (local only) |
| R32 | Prompt canary rolls back a bad prompt; equal variants do not | `tests/test_guardrails_prompts.py::test_gateway_canary_rolls_back_a_bad_prompt_end_to_end`, `tests/test_guardrails_prompts.py::test_equal_variants_do_not_roll_back` | TEST |
| R33 | Guardrails: flag and block modes; matched text never stored | `tests/test_guardrails_prompts.py::test_block_mode_refuses_input_and_output`, `tests/test_guardrails_prompts.py::test_findings_never_store_the_matched_text` | TEST |
| R34 | `/rollouts` is admin only | `tests/test_guardrails_prompts.py::test_rollouts_endpoint_is_admin_only_and_prompt_is_validated` | TEST |
| R35 | Public demo run/canary endpoints are mock-only, isolated, rate limited | `tests/test_demo.py::test_demo_uses_a_private_gateway_and_does_not_touch_the_real_state`, `tests/test_demo.py::test_demo_rejects_unknown_inputs_and_is_rate_limited` | TEST |
| R36 | Two real replicas share breaker/chaos/rate limit via Redis; what changes when Redis dies | `tests/test_multi_replica.py::test_breaker_opened_on_a_is_respected_by_b_and_what_changes_when_redis_dies`, `docs/results/multi-replica.md` | TEST + RESULT |
| R37 | Docker image contents (checked WITHOUT Docker) | `tests/test_image_contents.py::test_app_runs_from_a_readonly_copy_with_a_writable_data_dir` | TEST |
| R38 | SLO recording rules and burn-rate alerts are well formed | `tests/test_ops_configs.py::test_slo_rules_have_the_expected_shape` | TEST + RESULT (`promtool check rules` passes, `docs/results/docker/config-checks.txt`; Prometheus loaded the groups healthy, `docs/results/docker/prometheus-rules.json`) |
| R39 | nginx/compose/Grafana configs parse; optional services behind profiles | `tests/test_ops_configs.py::test_nginx_conf_is_structurally_sound`, `tests/test_ops_configs.py::test_optional_services_are_behind_profiles_and_grafana_files_parse` | TEST (syntax only) |
| R40 | Keys read only from env; secret scan in CI finds none | `tests/test_secret_scan.py`, `scripts/secret_scan.py` (0 findings at last run) | TEST |
| R41 | Public callers reach mock providers only; real needs key AND flag | `tests/test_slice7_safety.py::test_public_caller_only_reaches_mock`, `tests/test_slice7_safety.py::test_valid_key_without_flag_is_still_mock_only` | TEST |
| R42 | Size/token clamps; only safe fields forwarded | `tests/test_slice7_safety.py::test_input_too_long_is_413`, `tests/test_slice7_safety.py::test_output_tokens_clamped`, `tests/test_slice7_safety.py::test_only_safe_fields_are_forwarded` | TEST |
| R43 | Mock providers are always named/labelled `mock` | `tests/test_slice5_mock_chaos_status.py::test_mock_name_must_say_mock`, `tests/test_slice5_mock_chaos_status.py::test_mock_is_labelled_and_openai_shaped` | TEST |
| R44 | Prometheus metrics have no tenant/request-id labels | `tests/test_slice8_metrics.py::test_metrics_do_not_leak_tenant_or_request_ids` | TEST |
| R45 | Coverage of `core/` about 94%, gate 90% | `docs/results/coverage.md` (regenerate with the command in it) | RESULT |
| R46 | Mutation score 97.2% (381 of 392 mutants killed) on breaker/limiter/failover; the 11 survivors are listed and categorised | `docs/results/mutation.md`, `docs/results/mutation-run.log`; command `.venv/bin/mutmut run`; gaps it found are pinned by `tests/test_failover_gaps.py::test_retries_means_exactly_that_many_extra_calls` | RESULT |
| R47 | The CI workflow passed on GitHub for main commit `2f2da46` | [Run 51425753631](https://github.com/unfitcoder101/llm-gateway/actions/runs/51425753631): backend, evals-replay, frontend and Docker jobs succeeded | RESULT for this commit |
| R48 | The Docker image builds and runs; the default stack and the `replicas` + `grafana` profiles start healthy | `docs/results/docker/smoke-and-chaos.txt`, `multi-replica-compose.txt`, `grafana.txt`, `memory-usage*.txt` (mock providers, local Docker Desktop) | RESULT |
| R49 | Deployed on Render/Vercel with Upstash Redis, mock-only | [2026-12-24 deployment evidence](results/live-deployment-2026-12-24.md) | LIVE bounded smoke tests on diagnostic and restored main; controlled spoof check passed |
| R50 | The UI renders correctly in a browser | 36 screenshots in `docs/screenshots/` (headless Chromium, desktop and mobile), console logs in `desktop-console-log.json`; vitest render tests | RESULT (headless Chromium only; no other browser, no real device) |
| R51 | Local, opt-in Groq pilot: 20/20 HTTP 200, all 20 responses match the deterministic scorers, only one human-reviewed label | [2026-12-24 real pilot](results/groq-pilot-2026-12-24/README.md), baseline.json and public dataset snapshot; offline score reproduction | RESULT (small exploratory, non-random sample; not general quality) |

## README: measured results
| # | Claim | Evidence | Status |
|---|---|---|---|
| M1 | Agent bench pass rates off vs on, per scenario (table in README) | `docs/results/bench-mock-r3-contracts.json` and `.md` (command inside; `python -m bench.run --repeats 3 --out docs/results/bench-mock-r3-contracts`) | RESULT |
| M2 | `bad_json` was 0% vs 0% before contracts | `docs/results/bench-mock-r3.md` | RESULT |
| M3 | Eval harness on the synthetic cassette 88.8% (n=161) checks the harness, not any model | `docs/results/evals-replay-baseline.md` | RESULT |
| M4 | Trigram semantic cache: no useful threshold; MiniLM reuses ~13% of near-misses at 0.9 | `docs/results/semantic-sweep-trigram.md`, `docs/results/semantic-sweep-local.md` | RESULT |
| M5 | Retry budget: amplification 4.0x -> about 1.4x | `docs/results/experiments.json` (`retry_storm`) | RESULT |
| M6 | Peeking: 53/200 false rollbacks at alpha 0.05 vs 1/200 at 0.001 | `docs/results/experiments.json` (`bad_canary`) | RESULT |
| M7 | Routing comparison (synthetic tiers with INVENTED accuracies) | `docs/results/routing-synthetic.md` | RESULT (synthetic) |
| M8 | Guardrails: 21/32 attacks flagged, 1/26 benign flagged (58 hand-written prompts) | `docs/results/guardrails-eval.md` | RESULT |
| M9 | Load test against MOCK providers (200 requests per phase, concurrency 10): latency percentiles and the measured time of one failover request. Says nothing about real providers or uptime. | `docs/results/load-test-mock.txt`; command in its header | RESULT (simulated) |
| M10 | Local Groq pilot p50/p95 476.4/864.7 ms; 2,074 input and 1,485 completion tokens; paid-rate reference estimate $0.00088718 | [real pilot](results/groq-pilot-2026-12-24/README.md) | RESULT (n=20, no real failover, no TTFT, no invoice, no production latency or uptime claim) |

## docs/INTERVIEW.md
| # | Claim | Evidence | Status |
|---|---|---|---|
| I1 | "Provider outage goes from 0% to 99% pass in the simulation" | M1 (`provider_down`: 0% -> 98.6%) | RESULT |
| I2 | Contracts let the gateway fail over from HTTP-200 junk; valid-but-wrong JSON is invisible | R26, M1 | TEST + RESULT |
| I3 | "Mutation testing took the core from 79% to 97%" (breaker, limiter, failover only, not the whole core) | R46 | RESULT |
| I4 | "Experiments: one hypothesis wrong (429), one exposed a design flaw (peeking)" | `docs/EXPERIMENTS.md` | RESULT |
| I5 | Breaker 10/5/50%, 30 s open, 3 probes, redis command timeout 1.0 s (was 0.25 s before the deploy-prep change), connect timeout 5.0 s, background ping every 2 s | `tests/test_slice4_breaker.py`, `tests/test_slice6_state.py::test_hung_redis_hits_short_timeout`, `tests/test_redis_remote.py::test_documented_defaults_suit_a_remote_tls_redis`, `config.py` defaults | TEST + CODE |
| I6 | Public chaos is mock-only; real needs `x-chaos-token`, not CORS-allowed | `tests/test_slice5_mock_chaos_status.py::test_chaos_on_real_provider_needs_token`, `tests/test_slice7_safety.py::test_browser_cannot_send_chaos_token` | TEST |
| I7 | Tenant is not a Prometheus label | R44 | TEST |
| I8 | Sliding window replaced the fixed window | R12 | TEST |
| I9 | Routing/chaos evidence remains synthetic; the separate local real Groq pilot has 19 draft labels and one reviewed label | `STATE.md`, R51 | stated limit |

## docs/CONCEPTS.md
| # | Claim | Evidence | Status |
|---|---|---|---|
| C1 | Sections 1-3 (tracing, evals, forensics) describe the behaviour above | R16-R23 | TEST |
| C2 | Sections 4-8 (limiter, budgets, idempotency/coalescing, overload protection, streaming) | R5-R15, R8-R12 | TEST |
| C3 | Section 9 (agent tools) "not a production sandbox" | R24 | TEST + stated limit |
| C4 | Section 10 (benchmarking) reproducible with `docs/BENCH.md` command | M1 | RESULT |
| C5 | Sections 11-13 (cache, routing, learned router) incl. "even MiniLM reuses some near-misses" | R29-R31, M4, M7 | TEST + RESULT |
| C6 | Section 14 peeking inflates false rollbacks; stricter alpha default | R32, M6 | TEST + RESULT |
| C7 | Section 15 guardrail limits (misses listed) | M8 | RESULT |
| C8 | Sections 1-8 mention "95%" / "5%" figures only as definitions (CI level, alpha), not as measurements | `docs/CONCEPTS.md` lines containing `95%` and `5%` | CODE |

## Deploy preparation (branch deploy-prep; nothing was deployed or run against a real Upstash/Render/Vercel)
| # | Claim | Evidence | Status |
|---|---|---|---|
| D1 | Every Redis command and Lua script the gateway uses is listed in docs/DEPLOY.md with the Upstash page that documents it | `docs/DEPLOY.md` (Upstash audit); `core/state.py`, `core/atomic.py`, `core/compat.py` | CODE + docs read 2026-12-21; **not run on Upstash** |
| D2 | `rediss://` URLs select redis-py's TLS connection class; command and connect timeouts are separate and both applied | `tests/test_redis_remote.py::test_rediss_url_uses_tls_and_both_timeouts_are_applied` | TEST (no real TLS handshake) |
| D3 | A slow first connection does not push the gateway into memory fallback; a slow command afterwards still does; recovery still works | `tests/test_redis_remote.py::test_slow_first_connection_does_not_push_us_into_memory`, `tests/test_redis_remote.py::test_after_the_first_success_the_short_command_deadline_applies_again`, `tests/test_redis_remote.py::test_recovery_ping_gets_the_connect_allowance_and_switches_back` | TEST (fakes) |
| D4 | A server that rejects `EXPIRE NX` or `EVAL` gets a weaker alternative with a loud log and counters, never silently; other error replies are counted and logged, not treated as an outage | `tests/test_redis_remote.py::test_expire_nx_rejected_uses_the_plain_alternative_loudly`, `tests/test_redis_remote.py::test_lua_rejected_uses_plain_commands_loudly`, `tests/test_redis_remote.py::test_other_command_errors_are_counted_logged_and_served_from_memory` | TEST (fakes). The Lua alternative is not atomic (stated in the log line and docs) |
| D5 | `/status` makes 4 Redis commands whatever the provider count (was 3 x providers + 2); one plain chat request makes 9 commands, 13 as Upstash bills them | `tests/test_redis_load.py::test_status_makes_four_commands_whatever_the_provider_count`, `tests/test_redis_load.py::test_status_commands_do_not_grow_with_providers`, `tests/test_redis_load.py::test_one_chat_request_command_count_is_recorded` | TEST (client-side count; the 13 adds the redis.call counts read from the Lua source and Upstash's billing rule) |
| D6 | The UI polls every `VITE_POLL_MS` (default 5000, minimum 1000) and pauses while the tab is hidden | `frontend/src/lib/poller.test.js` (vitest) | TEST (fake timers; not watched in a real browser) |
| D7 | `scripts/postdeploy_check.sh` prints a PASS/FAIL table, exits non-zero on a FAIL and sends no credentials | `tests/test_postdeploy_check.py::test_clean_run_passes_every_check_and_exits_zero`, `tests/test_postdeploy_check.py::test_memory_backend_fails_the_redis_row_and_exit_code_is_nonzero`, `tests/test_postdeploy_check.py::test_script_never_sends_credentials_or_reads_secret_env` | TEST against a local mock gateway + real local redis-server; **not run against a deployment** |
| D8 | `scripts/predeploy_check.sh` catches undocumented env vars, real values in render.yaml, bad vercel.json, secrets in VITE_ variables | `tests/test_predeploy_checks.py::test_real_repo_passes_every_static_check`, `tests/test_predeploy_checks.py::test_unknown_env_var_in_render_yaml_is_caught`, `tests/test_predeploy_checks.py::test_secret_in_a_vite_variable_is_caught` | TEST |
| D9 | What Upstash does when the free 500K monthly commands are used up; the free plan's connection limit; whether `MGET` is billed as one command over TCP; Render's idle time and how Render builds `X-Forwarded-For` | none found on the pages read | **UNVERIFIED** (see docs/DEPLOY.md troubleshooting) |

## Softened or removed in this pass
- README claimed `bad_json` "is not improved" and listed "a guardrail finding does not trigger failover" as the reason: updated after ADR 0008 (contracts), PII/secret guardrails still do not trigger failover.
- INTERVIEW answer 8 said "for a demo, fixed is enough": removed; the limiter is a sliding window.
- LEARNING-ROADMAP pointed at CONCEPTS sections that did not match: fixed.
