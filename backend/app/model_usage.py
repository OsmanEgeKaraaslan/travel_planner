"""Provider-reported tokens never replace conservative run/budget limits."""

from dataclasses import dataclass
from typing import Any


@dataclass
class ModelUsage:
    input_upper_bound: int
    output_upper_bound: int
    dispatch_recorded: bool = False
    http_attempted: bool = False
    reported_input: int | None = None
    reported_output: int | None = None
    invalid: bool = False

    @property
    def status(self) -> str:
        if self.invalid:
            return "invalid"
        if self.reported_input is not None and self.reported_output is not None:
            return "reported"
        return "missing" if self.http_attempted else "not_dispatched"

    def attributes(self) -> dict[str, Any]:
        return dict(
            input_upper_bound=self.input_upper_bound,
            output_upper_bound=self.output_upper_bound,
            reported_input_tokens=self.reported_input,
            reported_output_tokens=self.reported_output,
            dispatch_recorded=self.dispatch_recorded,
            http_attempted=self.http_attempted,
            usage_status=self.status,
        )


def summarize_usage(calls: list[ModelUsage], model_calls: int) -> dict[str, Any]:
    reported = [c for c in calls if c.status == "reported"]
    # Scripted/alternate models without an observation are explicitly unknown.
    unknown = max(0, model_calls - len(calls)) + sum(c.status != "reported" for c in calls)
    return dict(
        reported_input_tokens=sum(c.reported_input or 0 for c in reported),
        reported_output_tokens=sum(c.reported_output or 0 for c in reported),
        reported_calls=len(reported),
        unknown_calls=unknown,
        invalid_calls=sum(c.invalid for c in calls),
        http_attempted_calls=sum(c.http_attempted for c in calls),
        dispatch_recorded_calls=sum(c.dispatch_recorded for c in calls),
        attempted_input_upper_bound=sum(c.input_upper_bound for c in calls),
        attempted_output_upper_bound=sum(c.output_upper_bound for c in calls),
        complete=unknown == 0,
    )
