from dataclasses import dataclass


@dataclass
class Run:
    deadline_at: int
    finished_at: int | None = None
    finish_reason: str | None = None


def finalize_before(run, accepted, now):
    if run.finished_at is not None:
        return
    required = {'received', 'confirmed'}
    if len(accepted) == 2 and all(
        required <= stages.keys() for stages in accepted
    ):
        run.finished_at = max(
            timestamp for stages in accepted for timestamp in stages.values()
        )
        run.finish_reason = 'criteria_met'
    elif now >= run.deadline_at:
        run.finished_at = run.deadline_at
        run.finish_reason = 'timeout'


def finalize_after(run, accepted, now):
    if run.finished_at is not None:
        return
    required = {'received', 'confirmed'}
    if len(accepted) == 2 and all(
        required <= stages.keys() for stages in accepted
    ):
        finished_at = max(
            timestamp for stages in accepted for timestamp in stages.values()
        )
        finish_reason = 'criteria_met'
    elif now >= run.deadline_at:
        finished_at = run.deadline_at
        finish_reason = 'timeout'
    else:
        return

    run.finished_at = finished_at
    run.finish_reason = finish_reason


def outcome(finalize, accepted, now, initial):
    run = Run(10, *initial)
    finalize(run, accepted, now)
    return run.finished_at, run.finish_reason


if __name__ == '__main__':
    complete = ({'received': 2, 'confirmed': 4}, {'received': 3, 'confirmed': 7})
    partial = ({'received': 2}, {'received': 3, 'confirmed': 7})
    cases = (
        ('criteria', complete, 8, (None, None), (7, 'criteria_met')),
        ('timeout at deadline', partial, 10, (None, None), (10, 'timeout')),
        ('still running', partial, 9, (None, None), (None, None)),
        ('criteria at deadline', complete, 10, (None, None), (7, 'criteria_met')),
        ('already finished', complete, 15, (10, 'timeout'), (10, 'timeout')),
    )
    for name, accepted, now, initial, expected in cases:
        before = outcome(finalize_before, accepted, now, initial)
        after = outcome(finalize_after, accepted, now, initial)
        assert before == after == expected, (name, before, after, expected)
        print(f'{name}: {after}')
    print(f'OK: {len(cases)} cases')
