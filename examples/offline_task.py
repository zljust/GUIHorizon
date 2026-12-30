"""Compare control paths for one goal using the embedded Settings environment."""

from guihorizon import RunMetrics
from guihorizon.sandbox import SCENARIOS, run_demo


def main() -> None:
    print("Synthetic screens and a pixel policy. No model or Android connection.")
    print(f"{'Scenario':<16} {'Inputs':>7} {'Replans':>8} {'Fallbacks':>10}  Outcome")
    for scenario in SCENARIOS:
        metrics = RunMetrics()
        demo = run_demo(scenario, on_event=metrics)
        summary = metrics.summary()
        print(
            f"{scenario:<16} {demo.result.steps:>7} {summary['replans']:>8} "
            f"{summary['fallbacks']:>10}  {demo.result.reason}"
        )
        if demo.result.reason != "verified":
            raise SystemExit(1)


if __name__ == "__main__":
    main()
