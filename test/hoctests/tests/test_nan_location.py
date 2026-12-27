# A NaN location is an error, as any other location outside 0 to 1 is
import pytest

from neuron import h

nan = float("nan")


def test_segment():
    s = h.Section(name="s")
    with pytest.raises(ValueError, match="segment position range is 0 <= x <= 1"):
        s(nan)


@pytest.mark.parametrize(
    "call, message",
    [
        (lambda s: h.distance(s(0.5), nan, sec=s), "Arg out of range"),
        (lambda s: h.distance(0, nan, sec=s), "Arg out of range"),
        (lambda s: h.IClamp(nan, sec=s), "Arg out of range"),
        (lambda s: h.area(nan, sec=s), "range variable domain is 0<=x<=1"),
    ],
)
def test_function_argument(call, message, capfd):
    s = h.Section(name="s")
    with pytest.raises(RuntimeError):
        call(s)
    assert message in capfd.readouterr().err


def test_fstim(capfd):
    # checks its arguments with chkarg
    s = h.Section(name="s")
    h.finitialize(-65)
    h.fstim(1)
    for num, x in ((0, nan), (nan, 0.5)):
        with pytest.raises(RuntimeError):
            h.fstim(num, x, 0, 1, 1, sec=s)
        assert "Arg out of range" in capfd.readouterr().err
    h.fadvance()
    h.fstim(0)


def test_hoc_range_variable(capfd):
    h("create nan_soma")
    h.nan_soma.v = -65
    h("nan_x = 0  nan_v = 0")
    h.nan_x = nan
    assert not h("nan_v = nan_soma.v(nan_x)")
    assert not h("nan_soma.v(nan_x) = 1")
    err = capfd.readouterr().err
    assert err.count("range variable domain is 0<=x<=1") == 2
    assert h.nan_soma(0.5).v == -65
    h.delete_section(sec=h.nan_soma)


def test_connect(capfd):
    parent = h.Section(name="parent")
    child = h.Section(name="child")
    with pytest.raises(RuntimeError):
        child.connect(parent, nan, 0)
    assert "must connect from 0<=x<=1 of parent" in capfd.readouterr().err
    assert child.parentseg() is None


if __name__ == "__main__":
    # ctest runs this file with the interpreter, not with pytest.
    raise SystemExit(pytest.main([__file__]))
