# Simple hill climbing

**Hill climbing:** change one thing, test it, keep it only if the score goes up. Repeat.

```
current prompt ──► score it ──► 80%
                                  │
change ONE thing ──► score it ──► 100%
                                  │
                 100% ≥ 80% + 20 ?
                 ├─ yes → keep it (it becomes the new "current")
                 └─ no  → throw it away
                                  │
                           repeat ◄┘
```

## The 4 files

| File | Job |
|---|---|
| `tasks.py` | **The tests.** What the user says, and what must be true afterwards |
| `scorers.py` | **The checks.** Small functions that answer one yes/no question |
| `run_agent.py` | **Runs the real agent** on one task and records what happened |
| `climb.py` | **The loop.** Scores prompts and decides keep or throw away |

## Step by step

### 1. A task = a message + scorers

```python
{
    "id": "save-one",
    "message": "I really like Formula 1",
    "scorers": [
        saved("f1|formula"),        # F1 is in memory afterwards
        asked_approval(1),          # the user got 1 approval prompt
        reply_lacks("would you like"),  # the agent didn't ask in the text
    ],
}
```

`saved` sets up interests the user already has. `reject` makes the fake user click "no" on matching approval prompts.

### 2. Run the agent → a `result`

`run_task()` in `run_agent.py`:

1. Puts the prompt being tested into the agent.
2. Creates an **empty test database**, so tests don't affect each other or your real data.
3. Sends the message, and answers approval prompts like a user would.
4. Returns what happened:

```python
result = {
    "reply":     "Saved Formula 1 to your interests.",
    "approvals": ["Save interest 'Formula 1'"],
    "saved":     ["formula-1: Formula 1"],
}
```

### 3. Scorers check the result

A scorer is a function: **result in, True or False out.**

```python
def saved(pattern):
    def check(result):
        return any(re.search(pattern, item, re.I) for item in result["saved"])
    return check
```

A task **passes only if every one of its scorers returns True.**

| Scorer | Passes when |
|---|---|
| `saved("x")` / `not_saved("x")` | Memory has / doesn't have x |
| `asked_approval(n)` | The user saw exactly n approval prompts |
| `reply_has("x")` / `reply_lacks("x")` | The reply contains / doesn't contain x |
| `has_link()` | The reply has a link |
| `every_bullet_has_link()` | Every bullet line has a link |

Patterns are regexes, so `"f1|formula"` matches "F1" or "Formula 1", in any case.

### 4. Score = % of runs that passed

Every task runs `TRIALS = 1` time. 10 tasks = 10 runs, and each run is worth 10 points.
9 of 10 passed = **90%**. (Set `TRIALS = 3` for a more reliable score: the agent answers a bit differently each time.)

### 5. Keep or throw away

```python
def is_better(old, new):
    return new >= old + MIN_GAIN      # MIN_GAIN = 20
```

**Why not just "new > old"?** Scoring the *same* prompt twice can give 90% and then 87%. A small
rise might be luck. Requiring +20 points (2 more of the 10 tasks passing) filters most of the luck out.

## How to use it

Start the database first: `docker compose up -d postgres`

**Score the current prompt** (the one in `app/prompts/instructions.py`):
```bash
uv run python -m simple_evals.climb
```

**Test your own change:** copy the prompt into a text file, change one thing, then:
```bash
uv run python -m simple_evals.climb --try my_prompt.txt
# 80% -> 100%   (need +20)   => KEEP it
```
Your real prompt isn't touched. If it says KEEP, paste the new prompt into `instructions.py` yourself.

**Let an LLM do the changes:**
```bash
uv run python -m simple_evals.climb --auto 3
```
For each step, the LLM reads the failures, proposes one change, and the change is scored and then kept
or thrown away. The best prompt is saved to `simple_evals/results/best_prompt.txt`. Read it before you use it.

## Adding a new test

Add a dict to `TASKS` in `tasks.py`. To check something new, add a scorer to `scorers.py` in the same pattern:
a function that takes `result` and returns True or False.

**Rule:** while you compare two prompts, **don't change the tests**. If the tests change too, you can't
tell what moved the score.

## What this simple version leaves out

The full version in `git stash` handles these. Learn the basics here first.

- **No holdout tests.** An LLM climbing on the same 10 tests can learn tricks that only work for those
  10. Real setups keep some tests hidden for a final check.
- **No LLM judge.** Every scorer is plain code, so they're fast and predictable, but they can't judge
  things like "is this news relevant?".
- **One message per task.** No multi-turn conversations.
- **Simple noise rule.** A fixed +20 instead of statistics.
