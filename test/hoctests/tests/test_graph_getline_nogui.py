"""Graph.getline must not crash when there is no GUI.

Without a display `Graph()` has no C++ object behind it, and `getline` used
to dereference it. With no GUI there are no lines, so it returns -1 and
leaves the vectors alone.
"""

from neuron import h


def test_getline_without_gui():
    g = h.Graph()
    if not hasattr(g, "getline"):
        return  # built without InterViews: Graph.getline does not exist
    x = h.Vector([1.0, 2.0])
    y = h.Vector([3.0, 4.0])
    assert g.getline(-1, x, y) == -1
    assert x.to_python() == [1.0, 2.0]
    assert y.to_python() == [3.0, 4.0]


if __name__ == "__main__":
    test_getline_without_gui()
