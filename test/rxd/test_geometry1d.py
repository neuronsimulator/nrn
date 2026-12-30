import numpy
from neuron.rxd.geometry import (
    ScalableBorder,
    Shell,
    _surface_areas1d,
    _volumes1d,
)


def _reference_volumes1d(sec):
    arc3d = [sec.arc3d(i) for i in range(sec.n3d())]
    diam3d = [sec.diam3d(i) for i in range(sec.n3d())]
    vols = numpy.zeros(sec.nseg)
    dx = sec.L / sec.nseg
    for iseg in range(sec.nseg):
        lo = iseg * dx
        hi = (iseg + 1) * dx
        pts = [lo] + [x for x in arc3d if lo < x < hi] + [hi]
        diams = numpy.interp(pts, arc3d, diam3d)
        volume = 0.0
        for i in range(len(pts) - 1):
            diam0, diam1 = diams[i : i + 2]
            pt0, pt1 = pts[i : i + 2]
            volume += (
                numpy.pi
                * (pt1 - pt0)
                / 12.0
                * (diam0**2 + diam0 * diam1 + diam1**2)
            )
        vols[iseg] = volume
    return vols


def _reference_surface_areas1d(sec, scale=numpy.pi, diam_scale=1.0):
    arc3d = [sec.arc3d(i) for i in range(sec.n3d())]
    diam3d = [sec.diam3d(i) * diam_scale for i in range(sec.n3d())]
    sas = numpy.zeros(sec.nseg)
    dx = sec.L / sec.nseg
    for iseg in range(sec.nseg):
        lo = iseg * dx
        hi = (iseg + 1) * dx
        pts = [lo] + [x for x in arc3d if lo < x < hi] + [hi]
        diams = numpy.interp(pts, arc3d, diam3d)
        sa = 0.0
        for i in range(len(pts) - 1):
            diam0, diam1 = diams[i : i + 2]
            pt0, pt1 = pts[i : i + 2]
            sa += (
                scale
                * 0.5
                * (diam0 + diam1)
                * numpy.sqrt(0.25 * (diam0 - diam1) ** 2 + (pt1 - pt0) ** 2)
            )
        sas[iseg] = sa
    return sas


def test_geometry1d_matches_reference(neuron_nosave_instance):
    h, _, _ = neuron_nosave_instance

    # 1. Stylized 2-point section (no interior pt3d points)
    stylized = h.Section(name="stylized")
    stylized.pt3dadd(0, 0, 0, 2.0)
    stylized.pt3dadd(10, 0, 0, 4.0)

    # 2. Tapered 3D section with points both inside segments and exactly on boundaries
    tapered = h.Section(name="tapered")
    for x, d in [(0, 2.0), (2.5, 3.0), (5.0, 1.5), (6.0, 2.5), (10.0, 1.0)]:
        tapered.pt3dadd(x, 0, 0, d)

    # 3. 3D section with a duplicate arc3d (step change in diameter)
    stepped = h.Section(name="stepped")
    for x, d in [(0, 2.0), (5.0, 2.0), (5.0, 6.0), (10.0, 6.0)]:
        stepped.pt3dadd(x, 0, 0, d)

    shell = Shell(lo=0.4, hi=0.9)
    border = ScalableBorder(diam_scale=0.5)

    for sec in (stylized, tapered, stepped):
        for nseg in (1, 2, 4, 11):
            sec.nseg = nseg
            ref_vol = _reference_volumes1d(sec)
            ref_sa = _reference_surface_areas1d(sec)
            ref_border = _reference_surface_areas1d(sec, scale=numpy.pi, diam_scale=0.5)

            numpy.testing.assert_allclose(
                _volumes1d(sec), ref_vol, rtol=1e-12, atol=1e-14
            )
            numpy.testing.assert_allclose(
                _surface_areas1d(sec), ref_sa, rtol=1e-12, atol=1e-14
            )
            numpy.testing.assert_allclose(
                shell.volumes1d(sec),
                (0.9**2 - 0.4**2) * ref_vol,
                rtol=1e-12,
                atol=1e-14,
            )
            numpy.testing.assert_allclose(
                border.volumes1d(sec), ref_border, rtol=1e-12, atol=1e-14
            )


def test_geometry1d_cache_shared_and_refreshed(neuron_nosave_instance):
    h, rxd, _ = neuron_nosave_instance

    sec = h.Section(name="cached_sec")
    sec.L = 10
    sec.diam = 2
    sec.nseg = 3

    calls = [0]

    class CountingGeometry(rxd.geometry.RxDGeometry):
        def volumes1d(self, s):
            calls[0] += 1
            return _volumes1d(s)

        def surface_areas1d(self, s):
            return _surface_areas1d(s)

        def neighbor_areas1d(self, s):
            return rxd.geometry._neighbor_areas1d(s)

        def is_volume(self):
            return True

        def is_area(self):
            return False

    reg = rxd.Region([sec], geometry=CountingGeometry())
    species = [rxd.Species(reg, d=0, initial=1, name=f"sp_{i}") for i in range(10)]

    _ = species[0].nodes
    # During initialization, _do_init5 and _update_node_data each run one sweep,
    # so volumes1d should be called once per sweep (2), not once per species (20).
    assert calls[0] <= 2

    expected_vol = numpy.pi * (sec.diam / 2.0) ** 2 * (sec.L / sec.nseg)
    for sp in species:
        numpy.testing.assert_allclose(sp.nodes.volume, expected_vol, rtol=1e-12)

    # Verify geometry changes invalidate properly on the next update sweep
    # while still sharing the recomputed result across all 10 species.
    calls_before = calls[0]
    sec.diam = 4
    sec.nseg = 5
    h.finitialize(-65)
    assert 1 <= calls[0] - calls_before <= 2

    expected_vol_new = numpy.pi * (sec.diam / 2.0) ** 2 * (sec.L / sec.nseg)
    for sp in species:
        assert len(sp.nodes) == 5
        numpy.testing.assert_allclose(sp.nodes.volume, expected_vol_new, rtol=1e-12)
