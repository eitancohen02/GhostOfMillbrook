"""Tool check 2: ask d3 one choice question through Ollama and print each option's probability.

Run:  uv run checks/d3_check.py [model]     (default d3:2b; use d3:4b with 16 GB+ of memory)
Needs Ollama 0.40.9+ running in WSL, and `ollama pull d3:2b`.
The first call can take half a minute while the model loads.
"""

import sys
import time

import ollama

MODEL = sys.argv[1] if len(sys.argv) > 1 else "d3:2b"

STATE = {
    "resident": "Mara, a nervous baker",
    "time": "00:12, night",
    "place": "her bedroom in House 2",
    "perceived": "a scream from the house next door",
}

QUESTIONS = {
    "reaction": {
        "type": "choice",
        "instructions": "What does Mara do next?",
        "criteria": {
            "investigate": "goes outside to see what happened",
            "hide": "locks the door and hides",
            "ignore": "goes back to sleep",
        },
    },
}


def main():
    start = time.monotonic()
    try:
        response = ollama.systemone(model=MODEL, state=STATE, questions=QUESTIONS)
    except ConnectionError:
        sys.exit("Ollama is not running. Install it in WSL (0.40.9+), start it, then `ollama pull d3:2b`.")
    except ollama.ResponseError as e:
        sys.exit(f"Ollama refused: {e.error} (did you `ollama pull {MODEL}`?)")
    elapsed = time.monotonic() - start
    answer = response.answers["reaction"]
    print(f"model:      {response.model}   ({elapsed:.1f}s)")
    print(f"question:   {QUESTIONS['reaction']['instructions']}")
    for option, p in sorted(answer.probabilities.items(), key=lambda kv: -kv[1]):
        print(f"  {option:<12} {p:6.1%}  {'#' * round(p * 40)}")
    print(f"choice:     {answer.choice}  (confidence {answer.confidence:.2f})")
    print(f"tokens:     in {response.usage.input_tokens}, out {response.usage.output_tokens}")


if __name__ == "__main__":
    main()
