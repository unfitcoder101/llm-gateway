# Exercise 1: header validation

Every chat request must say WHO (`x-tenant`), WHAT FOR (`x-feature`) and carry a trace id (`x-request-id`).
Headers arrive as a mapping of lowercase name -> string.

Write three functions in `my_headers.py`:

1. `missing_header(headers)` -> the NAME of the first required header that is absent or blank
   (empty or only spaces), checked in the order tenant, feature, request-id; `None` if all are fine.
2. `too_long_header(headers)` -> the name of the first required header longer than 128 characters, else `None`.
   (A missing header counts as length 0 here: that case belongs to function 1.)
3. `run_headers(headers)` -> `(run_id, step, bad_header_name)` for the OPTIONAL `x-run-id` and `x-step`:
   - no run headers at all: `(None, None, None)`
   - `x-run-id` must match letters, digits and `_ . : -`, 1 to 128 characters, else `(None, None, "x-run-id")`
   - `x-step`, if present, must be only digits and at most 6 characters long, else `(None, None, "x-step")`;
     it becomes an `int`
   - a step without a run id makes no sense: `(None, None, "x-run-id")`

Why: a bad header is a client mistake, so the gateway answers 400 naming it, instead of failing later in a confusing way.
