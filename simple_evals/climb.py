import argparse
import asyncio
import difflib
import logging
from pathlib import Path

from openai import AsyncAzureOpenAI

from app.agents.agent import _http_client
from app.config import settings
from app.prompts.instructions import NEWS_AGENT_INSTRUCTIONS as CURRENT_PROMPT
from simple_evals.run_agent import run_task
from simple_evals.tasks import TASKS

TRIALS = 1       
MIN_GAIN = 20    
RESULTS = Path(__file__).parent / "results"




NETWORK_ERRORS = ("Connection error", "RateLimit", "429", "Timeout", "503")


def is_network_error(error: Exception) -> bool:
    """Azure / SubQ / network trouble: not the agent's fault, so it must not lower the score."""
    return any(word in repr(error) for word in NETWORK_ERRORS)


async def run_with_retry(task: dict, prompt: str) -> dict | None:
    """Run a task; on a network error wait and try again. None = still no connection."""
    for attempt in range(3):
        try:
            return await run_task(task, prompt)
        except Exception as error:
            if not is_network_error(error):
                raise                                      
            print(f"  (network error on {task['id']}, retrying...)")
            await asyncio.sleep(5 * (attempt + 1))
    return None


async def score(prompt: str) -> tuple[float, list[str]]:
    passed, total, skipped, failures = 0, 0, 0, []
    for task in TASKS:
        for trial in range(TRIALS):
            try:
                result = await run_with_retry(task, prompt)
                if result is None:                         # network never came back:
                    skipped += 1                           # don't count this run at all
                    print(f"  SKIP  {task['id']} #{trial + 1}   (no connection)")
                    continue
                failed = [s.name for s in task["scorers"] if not s(result)]
            except Exception as error:                     # a real crash counts as a failure
                result, failed = {"reply": ""}, [f"crashed: {error!r}"[:200]]
            total += 1
            if failed:
                print(f"  FAIL  {task['id']} #{trial + 1}   {'; '.join(failed)}")
                failures.append(f"Task: {task['message']}\nFailed: {'; '.join(failed)}\n"
                                f"Reply: {result['reply'][:300]}")
            else:
                passed += 1
                print(f"  pass  {task['id']} #{trial + 1}")
    if total == 0:
        raise SystemExit("Nothing could run (no connection). Is Docker/Postgres up? "
                         "Try: docker compose up -d postgres")
    percent = 100 * passed / total
    print(f"  SCORE {percent:.0f}%  ({passed}/{total} passed)")
    if skipped:
        print(f"  WARNING: {skipped} runs skipped (network). Re-run if this is more than a few.")
    print()
    return percent, failures


def is_better(old: float, new: float) -> bool:
    return new >= old + MIN_GAIN


async def propose(prompt: str, failures: list[str]) -> str:
    client = AsyncAzureOpenAI(
        api_key=settings.AZURE_OPENAI_API_KEY, azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
        api_version=settings.AZURE_OPENAI_API_VERSION, http_client=_http_client(),
    )
    question = (
        "Here is the system prompt of an AI agent:\n\n" + prompt +
        "\n\nIt failed these tests:\n\n" + "\n\n".join(failures[:8]) +
        "\n\nMake ONE small change to the prompt that fixes the most common failure. "
        "Keep everything else the same. Write general rules, not rules about these exact messages. "
        "Reply with ONLY the complete new prompt."
    )
    response = await client.chat.completions.create(
        model=settings.AZURE_OPENAI_DEPLOYMENT_NAME, temperature=0.7,
        messages=[{"role": "user", "content": question}],
    )
    return response.choices[0].message.content.strip().strip("`").strip() + "\n"


def show_diff(old: str, new: str) -> None:
    for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0):
        if not line.startswith(("---", "+++", "@@")):
            print("   ", line)


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--try", dest="try_file", help="a text file with a new prompt to test")
    parser.add_argument("--auto", type=int, help="let an LLM try this many changes")
    args = parser.parse_args()

    print(f"=== current prompt: {len(TASKS)} tasks x {TRIALS} trials")
    best_score, failures = await score(CURRENT_PROMPT)

    if args.try_file:
        new_prompt = Path(args.try_file).read_text()
        print(f"=== new prompt from {args.try_file}")
        show_diff(CURRENT_PROMPT, new_prompt)
        new_score, _ = await score(new_prompt)
        verdict = "KEEP it" if is_better(best_score, new_score) else "DON'T keep it"
        print(f"{best_score:.0f}% -> {new_score:.0f}%   (need +{MIN_GAIN})   => {verdict}")

    if args.auto:
        best = CURRENT_PROMPT
        for step in range(1, args.auto + 1):
            if not failures:
                print("Everything passes: nothing left to fix. Add harder tasks.")
                break
            print(f"=== step {step}: asking the LLM for one change")
            candidate = await propose(best, failures)
            show_diff(best, candidate)
            new_score, new_failures = await score(candidate)
            if is_better(best_score, new_score):
                print(f"  {best_score:.0f}% -> {new_score:.0f}%  KEPT\n")
                best, best_score, failures = candidate, new_score, new_failures
            else:
                print(f"  {best_score:.0f}% -> {new_score:.0f}%  THROWN AWAY\n")
        RESULTS.mkdir(exist_ok=True)
        (RESULTS / "best_prompt.txt").write_text(best)
        print(f"Best prompt ({best_score:.0f}%) saved to {RESULTS / 'best_prompt.txt'}")
        print("Read it, and if you agree, copy it into app/prompts/instructions.py yourself.")


if __name__ == "__main__":
    logging.basicConfig(level=logging.ERROR)
    asyncio.run(main())
