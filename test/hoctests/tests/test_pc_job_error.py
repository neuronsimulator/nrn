# An exception in a ParallelContext job is a RuntimeError whose message has the text of
# the Python exception, whatever its type. See issues #3984 and #3985.
from neuron import h

pc = h.ParallelContext()


def fail(exc):
    raise exc


def return_unpicklable():
    return lambda: None


class Unloadable:
    """Can be pickled but not unpickled"""

    def __reduce__(self):
        return int, ("not a number",)

    def __call__(self):
        pass


def job_error(*job):
    """Run the job and return the message of the error it gives"""
    pc.submit(*job)
    try:
        while pc.working():
            pass
    except RuntimeError as e:
        return str(e)
    assert False, f"no error from {job}"


def check(expected, *job):
    mes = job_error(*job)
    assert "ParallelContext[0]::working: " in mes, mes
    assert expected in mes, mes
    # the next job is not affected
    pc.submit(max, 3, 4)
    assert pc.working()
    assert pc.pyret() == 4


def test_pc_job_error():
    if pc.nhost() > 1:  # an error calls MPI_Abort
        return
    pc.runworker()
    check(
        "ValueError: the job's own message", fail, ValueError("the job's own message")
    )
    check("Traceback (most recent call last)", fail, ValueError())
    check("ValueError: 100%s %d %n", fail, ValueError("100%s %d %n"))
    check("KeyboardInterrupt", fail, KeyboardInterrupt())
    check("SystemExit: 3", fail, SystemExit(3))
    check("return_unpicklable.<locals>.<lambda>", return_unpicklable)
    check("ValueError: invalid literal for int()", Unloadable())
    pc.done()


if __name__ == "__main__":
    test_pc_job_error()
    h.quit()
