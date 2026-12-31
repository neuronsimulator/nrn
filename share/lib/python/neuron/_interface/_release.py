"""When a wrapper gives its C object back (gap-97, gap-98).

A wrapper releases what it holds in ``__del__``. When the cyclic gc frees a
cycle, CPython runs every finalizer in it before it frees any object, so a
finalizer that runs later in the pass can still use a wrapper whose
``__del__`` has already run. Inside a gc pass a release therefore waits for
the end of the pass (``gc.callbacks``), and runs there only if the pass freed
the wrapper. A wrapper that a finalizer kept alive gets a token instead: an
object only the wrapper's slot holds, whose death releases. So does a wrapper
whose class has its own ``__del__``, which need not call ours. Plain wrappers
pay nothing while they live.
"""
import gc
import sys
import weakref
from threading import get_ident

# The thread running a gc pass, from its start to its end, else 0 (read by
# every __del__). Only that thread defers and drains, so the list needs no
# lock.
IN_GC = [0]
_DEFERRED = []


def defer(wrapper, release, arg, revive=None):
    """From *wrapper*'s ``__del__`` in a gc pass: ``release(arg)`` after the
    pass if it freed *wrapper*; if not, ``revive(wrapper, arg)`` and a token."""
    if IN_GC[0] != get_ident():
        # Another thread's pass, which this __del__ is not a finalizer of, or
        # that pass ended since the caller looked.
        release(arg)
        return
    if _gc_phase not in gc.callbacks:  # removed during the pass: "stop" must run
        gc.callbacks.append(_gc_phase)
    _DEFERRED.append((weakref.ref(wrapper), release, arg, revive))


def _drain():
    if sys.is_finalizing():  # a dead thread may hold HOC_LOCK
        _DEFERRED.clear()
        return
    error = None
    while _DEFERRED:
        ref, release, arg, revive = _DEFERRED.pop()
        wrapper = ref()
        try:
            if wrapper is None:
                release(arg)
            else:  # a finalizer kept it, and __del__ won't run again
                if revive is not None:
                    revive(wrapper, arg)
                keep(wrapper, release, arg)
        except BaseException as exc:  # the others still release, on Ctrl-C too
            error = error or exc
    if error is not None:
        raise error  # reported as an exception ignored in the gc callback


def _gc_phase(phase, info):
    IN_GC[0] = get_ident() if phase == "start" else 0
    if _DEFERRED and not IN_GC[0]:
        _drain()


gc.callbacks.append(_gc_phase)


# The _nrn_guard slot descriptors, taken out of their classes by hide(): a
# subclass's own self._nrn_guard then lands in its __dict__ instead of
# replacing the token, which would release a live wrapper.
_GUARD_SLOTS = {}


def hide(cls):
    _GUARD_SLOTS[cls] = cls.__dict__["_nrn_guard"]
    del cls._nrn_guard


def _slot(wrapper):
    for klass in type(wrapper).__mro__:
        desc = _GUARD_SLOTS.get(klass)
        if desc is not None:
            return desc
    raise AttributeError("_nrn_guard")


def keep(wrapper, release, arg):
    """Release with a token in *wrapper*'s ``_nrn_guard`` slot."""
    _slot(wrapper).__set__(wrapper, _token(release, arg))


def has_token(wrapper):
    try:
        return _slot(wrapper).__get__(wrapper) is not None
    except AttributeError:
        return False


# The token is a code object: on GIL builds it is not gc-tracked, so it is
# never in a pass's unreachable set, and its weak reference's callback runs
# when the wrapper's slots are cleared, after every finalizer of the pass.
_CODE = (lambda: None).__code__
_CODE_UNTRACKED = not gc.is_tracked(_CODE)


class _TokenRef(weakref.ref):
    # Identity hash: all tokens compare equal.
    __slots__ = ("release", "arg")
    __hash__ = object.__hash__
    __eq__ = object.__eq__


_TOKEN_REFS = set()  # keeps each ref reachable, so never in a pass


def _token_dead(ref, _refs=_TOKEN_REFS, _finalizing=sys.is_finalizing):
    _refs.discard(ref)
    if not _finalizing():
        ref.release(ref.arg)


class _TrackedToken:
    """Where code objects are tracked (free-threaded builds): a plain
    finalizer, so a cycle's other finalizers may run after it."""

    __slots__ = ("release", "arg")

    def __init__(self, release, arg):
        self.release = release
        self.arg = arg

    def __del__(self):
        if not sys.is_finalizing():
            self.release(self.arg)


def _token(release, arg):
    if not _CODE_UNTRACKED:
        return _TrackedToken(release, arg)
    tok = _CODE.replace()
    ref = _TokenRef(tok, _token_dead)
    ref.release = release
    ref.arg = arg
    _TOKEN_REFS.add(ref)
    return tok
