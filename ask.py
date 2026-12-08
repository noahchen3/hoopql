"""Ask HoopQL a question from the terminal.

    uv run python ask.py "Which team had the best clutch net rating?"
    uv run python ask.py -v "How did OKC do against Denver?"      # show tool calls
    HOOPQL_MODEL=claude-haiku-5-5 uv run python ask.py "..."      # try another model
"""

import argparse

from dotenv import load_dotenv

load_dotenv()

from hoopql.agent import DEFAULT_MODEL, ask  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Ask HoopQL an NBA question.")
    parser.add_argument("question", nargs="+")
    parser.add_argument("-v", "--verbose", action="store_true", help="show tool calls and results")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    args = parser.parse_args()

    result = ask(" ".join(args.question), model=args.model)

    if args.verbose:
        for i, call in enumerate(result.tool_calls, 1):
            print(f"--- tool {i}: {call.name} {call.input}")
            if call.error:
                print(f"    error: {call.error}")
            elif call.result is not None:
                print(call.result.head(10).to_string(index=False))
        print("---")
    print(result.answer)
    cost = f", ~${result.est_cost_usd:.4f}" if result.est_cost_usd is not None else ""
    print(f"\n[{result.model}: {result.total_tokens:,} tokens{cost}]")


if __name__ == "__main__":
    main()
