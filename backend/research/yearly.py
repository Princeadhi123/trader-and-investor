"""Once a year: trains the AI Stock Ranker and the Trend Encoder again, with the newest year added.

    python -m research.yearly        (about 20 minutes, needs requirements-dev.txt)

It makes the models for this year and the next one. The running engine picks them up by itself.
"""
import subprocess
import sys
from datetime import date


def main() -> None:
    year = date.today().year
    for command in (["research.train_trend_encoder", "--years", str(year), str(year + 1)], ["research.train_ranker", "--only-models"]):
        subprocess.run([sys.executable, "-m", *command], check=True)


if __name__ == "__main__":
    main()
