"""Run a spec several times in a row: a loop test (stress or stability)."""

from collections.abc import Callable
from dataclasses import dataclass, field

from tvpilot.spec.runner import RunResult

MAX_ROUNDS = 1000


@dataclass
class Rounds:
    """The results of each round, in order."""

    planned: int
    results: list[RunResult] = field(default_factory=list)

    @property
    def passed(self) -> int:
        return sum(result.passed for result in self.results)

    @property
    def failed(self) -> int:
        return sum(not result.passed and not result.stopped for result in self.results)

    @property
    def stopped(self) -> bool:
        return any(result.stopped for result in self.results)

    @property
    def all_passed(self) -> bool:
        return len(self.results) == self.planned and self.passed == self.planned

    @property
    def first_failure(self) -> tuple[int, RunResult] | None:
        """The first failed round (numbered from 1) and its result."""
        for number, result in enumerate(self.results, 1):
            if not result.passed and not result.stopped:
                return number, result
        return None

    def summary(self) -> str:
        done = len(self.results)
        text = f"{self.passed}/{self.planned} rounds passed"
        failure = self.first_failure
        if failure is not None:
            text += f", first failure in round {failure[0]}"
        if done < self.planned:
            text += f" ({'stopped' if self.stopped else 'stopped at the failure'} after {done})"
        return text


def run_rounds(
    run_once: Callable[[], RunResult],
    rounds: int,
    *,
    stop_on_failure: bool = False,
    on_round: Callable[[int, int], None] | None = None,
    should_stop: Callable[[], bool] = lambda: False,
) -> Rounds:
    """Call ``run_once`` up to ``rounds`` times; ``on_round(number, rounds)`` before each."""
    if not 1 <= rounds <= MAX_ROUNDS:
        raise ValueError(f"rounds must be from 1 to {MAX_ROUNDS}")
    result = Rounds(rounds)
    for number in range(1, rounds + 1):
        if should_stop():
            break
        if on_round is not None:
            on_round(number, rounds)
        outcome = run_once()
        result.results.append(outcome)
        if outcome.stopped or (stop_on_failure and not outcome.passed):
            break
    return result
