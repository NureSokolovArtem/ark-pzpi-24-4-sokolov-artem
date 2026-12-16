from dataclasses import dataclass


class BindingError(Exception):
    pass


@dataclass(frozen=True)
class MobileBinding:
    run_id: int
    label: str
    expires_at: float


def binding_before(binding, now, active_run_id):
    if binding is None or binding[2] <= now:
        raise BindingError(401, 'Missing or expired binding')
    if active_run_id != binding[0]:
        raise BindingError(409, 'Binding belongs to a different run')
    return active_run_id, binding[1]


def binding_after(binding, now, active_run_id):
    if binding is None or binding.expires_at <= now:
        raise BindingError(401, 'Missing or expired binding')
    if active_run_id != binding.run_id:
        raise BindingError(409, 'Binding belongs to a different run')
    return active_run_id, binding.label


def outcome(resolve, binding, now, active_run_id):
    try:
        return resolve(binding, now, active_run_id)
    except BindingError as error:
        return error.args


if __name__ == '__main__':
    cases = (
        ('valid', (3, 'B', 120.0), 119.0, 3, (3, 'B')),
        ('at expiry', (3, 'B', 120.0), 120.0, 3,
         (401, 'Missing or expired binding')),
        ('stale run', (3, 'B', 120.0), 119.0, 4,
         (409, 'Binding belongs to a different run')),
        ('missing', None, 119.0, 3, (401, 'Missing or expired binding')),
    )
    for name, record, now, run_id, expected in cases:
        binding = MobileBinding(*record) if record is not None else None
        before = outcome(binding_before, record, now, run_id)
        after = outcome(binding_after, binding, now, run_id)
        assert before == after == expected, (name, before, after, expected)
        print(f'{name}: {after}')
    print(f'OK: {len(cases)} cases')
