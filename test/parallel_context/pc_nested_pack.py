# A ParallelContext call made while an object is being pickled for another call (from its
# __reduce__) must not damage the outer message. The case to run comes from the first argument.
import sys

from neuron import h

pc = h.ParallelContext()
case = sys.argv[-1]
seen = []


class Nested:
    def __init__(self, inner):
        self.inner = inner

    def __reduce__(self):
        try:
            self.inner()
        except Exception as e:
            seen.append(str(e))
        return (int, (7,))


def bad_pack():
    # a lambda can't be pickled, so this pack fails part way
    pc.pack(5, lambda: 0)


def good_pack():
    pc.pack(5)


def post_in_pickle():
    pc.post("inner", 5)


def check_outer_survives():
    pc.pack(111, Nested(inner))
    pc.post("outer")
    pc.take("outer")
    assert pc.upkscalar() == 111, "the outer message lost its first value"
    assert pc.upkpyobj() == 7, "the outer message lost its object"
    # the buffer is free again for the next message
    pc.post("next", 222)
    pc.take("next")
    assert pc.upkscalar() == 222


def job():
    return 5


def working_in_pickle():
    pc.working()


def take_in_pickle():
    pc.take("never_posted")


inner = {
    "failing": bad_pack,
    "succeeding": good_pack,
    "posting": post_in_pickle,
    "working": working_in_pickle,
    "taking": take_in_pickle,
}[case]
if case in ("working", "taking"):
    # a pending job that the nested call would run, replacing the outer message with its result
    pc.submit(job)
check_outer_survives()
if case in ("working", "taking"):
    # the refused call left the job pending
    assert pc.working() != 0 and pc.pyret() == 5

assert len(seen) == 1, seen
if case != "failing":
    # a nested call is refused with an error that says why
    assert "while an object is being pickled" in seen[0], seen[0]
print("pc_nested_pack %s: ok" % case)
