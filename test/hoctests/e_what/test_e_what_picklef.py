# ParallelContext.submit of a raising Python callable must not abort (call_picklef).
from neuron import h
pc = h.ParallelContext()


def ident(x):
    return x


def boom(x):
    raise RuntimeError("picklef boom")


def test_call_picklef_raise():
    pc.runworker()
    pc.submit(ident, 3.0)
    assert pc.working()
    assert pc.pyret() == 3.0
    pc.submit(boom, 1.0)
    try:
        pc.working()
    except RuntimeError as error:
        message = str(error)
        assert "Traceback" in message
        assert "RuntimeError: picklef boom" in message
    else:
        raise AssertionError("The failed ParallelContext job should raise")
    finally:
        pc.done()


if __name__ == "__main__":
    test_call_picklef_raise()
