# Values over 2^31 give the same numbers on every platform: C's long is 32 bits on Windows.
from neuron import h


def random123():
    r = h.Random()
    r.Random123(1, 2, 3)
    return r


def test_discunif_range():
    assert random123().discunif(0, 2**31 - 1) == 2106384885
    assert random123().discunif(0, 10**12) == 980861897352
    assert random123().discunif(-(10**12), -1) == -19138102649


def test_seed():
    # only the low 32 bits of a seed are used
    for seed in (5 * 10**9, 5 * 10**9 - 2**32):
        assert h.Random(seed).uniform(0, 1) == 0.07246584280569436


def test_mcellran4_seq():
    r = h.Random()
    r.MCellRan4(1, 1)
    assert r.seq(3 * 10**9) == 3 * 10**9


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__]))
