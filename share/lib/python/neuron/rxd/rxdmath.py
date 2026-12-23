import math
import numpy
import numbers
from .rxdException import RxDException
from . import initializer
from typing import Union, Any, Callable, Optional

# _ast_config used for two flags
# nmodl_support default to True -- will be set to False if nmodl is not
# installed of install without python bindings

# "kinetic_block" determines how to handle reactions
# set to "off" for ast to only use DERIVATIVE blocks
# set to "on" for reactions to be KINETIC blocks
# set to "mass_action" for mass action reaction to be KINETIC blocks while
#         non-mass action reactions and rates are DERIVATIVE blocks

_ast_config = {"nmodl_support": True, "kinetic_block": "off"}


if _ast_config["nmodl_support"]:
    try:
        from neuron.nmodl.ast import (
            Name,
            String,
            ReactionStatement,
            VarName,
            Integer,
            BinaryOperator,
            BinaryOp,
            BinaryExpression,
            UnaryOperator,
            UnaryOp,
            UnaryExpression,
            ReactionOperator,
            ReactVarName,
            FunctionCall,
            Double,
            LocalVar,
            ParenExpression,
        )

        OpPrecedence = {
            BinaryOp.BOP_ADDITION: 1,
            BinaryOp.BOP_SUBTRACTION: 1,
            BinaryOp.BOP_MULTIPLICATION: 2,
            BinaryOp.BOP_DIVISION: 2,
            BinaryOp.BOP_POWER: 3,
        }

        def needBrackets(parent, child):
            if OpPrecedence[child] < OpPrecedence[parent]:
                return True
            if (
                parent in (BinaryOp.BOP_DIVISION, BinaryOp.BOP_SUBTRACTION)
                and OpPrecedence[child] == OpPrecedence[parent]
            ):
                return True
            return False

        def ParenBinaryExpression(lhs, op, rhs):
            """Add parenthesis to a BinaryExpression if needed"""

            if lhs.is_binary_expression():
                if needBrackets(op, lhs.op.value):
                    lhs = ParenExpression(lhs)

            if rhs.is_binary_expression():
                if needBrackets(op, rhs.op.value):
                    rhs = ParenExpression(rhs)
            return BinaryExpression(lhs, BinaryOperator(op), rhs)

    except ModuleNotFoundError as e:
        _ast_config["nmodl_support"] = False
        _ast_config["exception"] = e


def _ast_check():
    """Raise an exception if AST is not supported, otherwise return the "kinetic_block" configuration."""
    if not _ast_config["nmodl_support"]:
        if "exception" in _ast_config:
            raise _ast_config["exception"]
        else:
            raise RxDException(
                'NMODL AST are disabled set rxd._ast_config["nmodl_support"] to True'
            )
    return _ast_config["kinetic_block"]


_pymethods = {
    "vtrap": lambda x, y: y * (1.0 - x / y / 2.0)
    if abs(x / y) < 1e-6
    else x / (math.exp(x / y) - 1.0)
}


def _vectorized(f: Callable, objs: Any) -> Any:
    if hasattr(objs, "__len__"):
        return numpy.array([f(obj) for obj in objs])
    else:
        return f(objs)


def _vectorized2(f: Callable, objs1: Any, objs2: Any) -> Any:
    if hasattr(objs1, "__len__"):
        return numpy.array([f(objA, objB) for objA, objB in zip(objs1, objs2)])
    else:
        return f(objs1, objs2)


def _erf(objs: Any) -> Any:
    return _vectorized(math.erf, objs)


def _erfc(objs: Any) -> Any:
    return _vectorized(math.erfc, objs)


def _factorial(objs: Any) -> Any:
    return _vectorized(math.factorial, objs)


def _gamma(objs: Any) -> Any:
    return _vectorized(math.gamma, objs)


def _lgamma(objs: Any) -> Any:
    return _vectorized(math.lgamma, objs)


def _power(objs1: Any, objs2: Any) -> Any:
    # TODO? assumes numpy arrays; won't work for lists
    return objs1**objs2


def _neg(objs: Any) -> Any:
    return -objs


def analyze_reaction(r: Any) -> None:
    if not isinstance(r, _Reaction):
        print(f"{r!r} is not a reaction")
    else:
        print(f"{r!r} is a reaction:")
        print(
            (
                "   lhs: ",
                ", ".join(
                    f"{sp}[{c:d}]"
                    for sp, c in zip(
                        list(r._lhs._items.keys()), list(r._lhs._items.values())
                    )
                ),
            )
        )
        print(
            (
                "   rhs: ",
                ", ".join(
                    f"{sp}[{c:d}]"
                    for sp, c in zip(
                        list(r._rhs._items.keys()), list(r._rhs._items.values())
                    )
                ),
            )
        )
        print(("   dir: ", r._dir))


# TODO: change this so that inputs are all automatically converted to numpy.array(s)
# _compile is called by the reaction (Reaction._update_rates)
# returns the rate and the species involved
def _compile(arith: Any, region: list) -> tuple:
    initializer._do_init()
    # for extracellular reactions ensure the species are _ExtracellularSpecies
    arith = _ensure_arithmeticed(arith)
    # arith = arith._ensure_extracellular(extracellular,intracellular3d)
    s_by_reg = {}
    species_dict = {}
    for reg in region:
        # Check to see if region has both 1D and 3D
        if (
            hasattr(reg, "_secs1d")
            and reg._secs1d
            and hasattr(reg, "_secs3d")
            and reg._secs3d
        ):
            for instruction in ["do_1d", "do_3d"]:
                # TODO figure out what we are catching with attribute error
                try:
                    # If it is a hybrid model, we need to do semi compile for both the 1D and the 3D
                    # Checks to make sure the all species in arith are defined on the region
                    try:
                        s = arith._semi_compile(reg, instruction)
                    except KeyError:
                        continue
                    # s_by_reg[reg] = s
                    s_by_reg.setdefault(reg, [])
                    s_by_reg[reg].append(s)
                    arith._involved_species(species_dict)
                except AttributeError:
                    species_dict = {}
                    s = str(arith)
        else:
            if hasattr(reg, "_secs1d") and reg._secs1d:
                instruction = "do_1d"
            elif hasattr(reg, "_secs3d") and reg._secs3d:
                instruction = "do_3d"
            # Do extracellular
            else:
                instruction = None
            try:
                # Non-Hybrid model so there are no additional instructions and behavior is normal
                # Checks to make sure the all species in arith are defined on the region
                try:
                    s = arith._semi_compile(reg, instruction)
                except KeyError:
                    continue
                # s_by_reg[reg] = s
                s_by_reg.setdefault(reg, [])
                s_by_reg[reg].append(s)
                arith._involved_species(species_dict)
            except AttributeError:
                species_dict = {}
                s = str(arith)

    # C-version
    # Get the index rather than the key
    return (s_by_reg, list(species_dict.values()))
    # (functools.partial(eval(command), numpy, sys.modules[__name__]), species_dict.values())


def _ensure_arithmeticed(other: Any) -> Any:
    from . import species

    if isinstance(other, species._SpeciesMathable):
        other = _Arithmeticed(other)
    elif isinstance(other, numbers.Real):
        other = _Arithmeticed(other, valid_reaction_term=False)
    elif isinstance(other, _Reaction):
        raise RxDException("Cannot do arithmetic on a reaction")
    elif not isinstance(other, _Arithmeticed):
        raise RxDException(
            f"{other} of type {type(other)} is not a valid _Arithmeticed object."
        )
    return other


def _validate_reaction_terms(r1: Any, r2: Any) -> None:
    if not (r1._valid_reaction_term or r2._valid_reaction_term):
        raise RxDException(f"lhs={r1!r} and rhs={r2!r} not valid in a reaction")
    elif not r1._valid_reaction_term:
        raise RxDException(f"lhs={r1!r} not valid in a reaction")
    elif not r2._valid_reaction_term:
        raise RxDException(f"rhs={r2!r} not valid in a reaction")


class _Function:
    def __init__(self, obj: Any, f: Callable, fname: str) -> None:
        self._obj = _ensure_arithmeticed(obj)
        self._f = f
        self._fname = fname

    def __repr__(self) -> str:
        return f"{self._fname}({self._obj!r})"

    def _short_repr(self) -> str:
        try:
            return f"{self._fname}({self._obj._short_repr()})"
        except:
            return self.__repr__()

    def _semi_compile(self, region: Any, instruction: Optional[str]) -> str:
        return f"{self._fname}({self._obj._semi_compile(region, instruction)})"

    def _evaluate(self, location, instruction):
        return eval(
            f"{self._fname}({self._obj._evaluate(location, instruction)})",
            math.__dict__,
            _pymethods,
        )

    def _involved_species(self, the_dict: dict) -> None:
        self._obj._involved_species(the_dict)

    def _ensure_extracellular(self, extracellular=None):
        if extracellular:
            from . import species

            item = self._obj
            if isinstance(item, species.Species):
                ecs_species = item[extracellular]._extracellular()
                items = ecs_species
            elif hasattr(item, "_ensure_extracellular"):
                item._ensure_extracellular(extracellular=extracellular)

    @property
    def _voltage_dependent(self):
        try:
            return self._obj._voltage_dependent
        except AttributeError:
            return False

    def ast(self, region=None, use_react_var=False):
        if _ast_config["nmodl_support"]:
            if hasattr(self._obj, "ast"):
                obj = self._obj.ast(region)
            else:
                obj = Name(String(self._obj))
            fun = Name(String(self._fname))
            return FunctionCall(fun, [obj])


class _Function2:
    def __init__(self, obj1: Any, obj2: Any, f: Callable, fname: str) -> None:
        self._obj1 = _ensure_arithmeticed(obj1)
        self._obj2 = _ensure_arithmeticed(obj2)
        self._f = f
        self._fname = fname

    def __repr__(self) -> str:
        return f"{self._fname}({self._obj1!r}, {self._obj2!r})"

    def _short_repr(self) -> str:
        try:
            return (
                f"{self._fname}({self._obj1._short_repr()}, {self._obj2._short_repr()})"
            )
        except:
            return self.__repr__()

    def _semi_compile(self, region: Any, instruction: Optional[str]) -> str:
        return f"{self._fname}({self._obj1._semi_compile(region, instruction)}, {self._obj2._semi_compile(region, instruction)})"

    def _evaluate(self, location, instruction):
        return eval(
            f"{self._fname}({self._obj1._evaluate(location, instruction)}, {self._obj2._evaluate(location, instruction)})",
            math.__dict__,
            _pymethods,
        )

    def _involved_species(self, the_dict: dict) -> None:
        self._obj1._involved_species(the_dict)
        self._obj2._involved_species(the_dict)

    def _ensure_extracellular(self, extracellular=None):
        if extracellular:
            from . import species

            for item in [self._obj1, self._obj2]:
                if isinstance(item, species.Species):
                    ecs_species = item[extracellular]._extracellular()
                    items = ecs_species
                elif hasattr(item, "_ensure_extracellular"):
                    item._ensure_extracellular(extracellular=extracellular)

    @property
    def _voltage_dependent(self):
        for item in [self._obj1, self._obj2]:
            try:
                if item._voltage_dependent:
                    return True
            except AttributeError:
                pass
        return False

    def ast(self, region=None, use_react_var=False):
        if _ast_config["nmodl_support"]:
            if hasattr(self._obj1, "ast"):
                obj1 = self._obj1.ast(region)
            else:
                obj1 = Name(String(self._obj1))
            if hasattr(self._obj2, "ast"):
                obj2 = self._obj2.ast(region)
            else:
                obj2 = Name(String(self._obj2))

            fun = Name(String(self._fname))
            return FunctionCall(fun, [obj1, obj2])


# wrappers for the functions in module math from python 2.7
def acos(obj):
    return _Arithmeticed(
        _Function(obj, "numpy.arccos", "acos"), valid_reaction_term=False
    )


def acosh(obj):
    return _Arithmeticed(
        _Function(obj, "numpy.arccosh", "acosh"), valid_reaction_term=False
    )


def asin(obj):
    return _Arithmeticed(
        _Function(obj, "numpy.arcsin", "asin"), valid_reaction_term=False
    )


def asinh(obj):
    return _Arithmeticed(
        _Function(obj, "numpy.arcsinh", "asinh"), valid_reaction_term=False
    )


def atan(obj):
    return _Arithmeticed(
        _Function(obj, "numpy.arctan", "atan"), valid_reaction_term=False
    )


def atan2(obj1, obj2):
    return _Arithmeticed(
        _Function2(obj1, obj2, "numpy.arctan2", "atan2"), valid_reaction_term=False
    )


def ceil(obj):
    return _Arithmeticed(
        _Function(obj, "numpy.ceil", "ceil"), valid_reaction_term=False
    )


def copysign(obj1, obj2):
    return _Arithmeticed(
        _Function2(obj1, obj2, "numpy.copysign", "copysign"), valid_reaction_term=False
    )


def cos(obj):
    return _Arithmeticed(_Function(obj, "numpy.cos", "cos"), valid_reaction_term=False)


def cosh(obj):
    return _Arithmeticed(
        _Function(obj, "numpy.cosh", "cosh"), valid_reaction_term=False
    )


def degrees(obj):
    return _Arithmeticed(
        _Function(obj, "numpy.degrees", "degrees"), valid_reaction_term=False
    )


def erf(obj):
    return _Arithmeticed(
        _Function(obj, "rxdmath._erf", "erf"), valid_reaction_term=False
    )


def erfc(obj):
    return _Arithmeticed(
        _Function(obj, "rxdmath._erfc", "erfc"), valid_reaction_term=False
    )


def exp(obj):
    return _Arithmeticed(_Function(obj, "numpy.exp", "exp"), valid_reaction_term=False)


def expm1(obj):
    return _Arithmeticed(
        _Function(obj, "numpy.expm1", "expm1"), valid_reaction_term=False
    )


def fabs(obj):
    return _Arithmeticed(_Function(obj, "abs", "fabs"), valid_reaction_term=False)


def factorial(obj):
    return _Arithmeticed(
        _Function(obj, "rxdmath._factorial", "factorial"), valid_reaction_term=False
    )


def floor(obj):
    return _Arithmeticed(
        _Function(obj, "numpy.floor", "floor"), valid_reaction_term=False
    )


def fmod(obj1, obj2):
    return _Arithmeticed(
        _Function2(obj1, obj2, "numpy.fmod", "fmod"), valid_reaction_term=False
    )


def frexp(obj):
    raise RxDException("frexp not supported in this context")


def fsum(obj):
    raise RxDException("fsum not supported in this context")


def gamma(obj):
    return _Arithmeticed(
        _Function(obj, "rxdmath._gamma", "gamma"), valid_reaction_term=False
    )


def hypot(obj1, obj2):
    return _Arithmeticed(
        _Function2(obj1, obj2, "numpy.hypot", "hypot"), valid_reaction_term=False
    )


def isinf(obj):
    raise RxDException("isinf not supported in this context")


def isnan(obj):
    raise RxDException("isnan not supported in this context")


def ldexp(obj1, obj2):
    return _Arithmeticed(
        _Function2(obj1, obj2, "numpy.ldexp", "ldexp"), valid_reaction_term=False
    )


def lgamma(obj):
    return _Arithmeticed(
        _Function(obj, "rxdmath.lgamma", "lgamma"), valid_reaction_term=False
    )


def log(obj):
    return _Arithmeticed(_Function(obj, "numpy.log", "log"), valid_reaction_term=False)


def log10(obj):
    return _Arithmeticed(
        _Function(obj, "numpy.log10", "log10"), valid_reaction_term=False
    )


def log1p(obj):
    return _Arithmeticed(
        _Function(obj, "numpy.log1p", "log1p"), valid_reaction_term=False
    )


def modf(obj):
    raise RxDException("modf not supported in this context")


# this seems to be okay; just have to avoid using pow in any other context
def pow(obj1, obj2):
    return _Arithmeticed(
        _Function2(obj1, obj2, "rxdmath._power", "pow"), valid_reaction_term=False
    )


def radians(obj):
    return _Arithmeticed(
        _Function(obj, "numpy.radians", "radians"), valid_reaction_term=False
    )


def sin(obj):
    return _Arithmeticed(_Function(obj, "numpy.sin", "sin"), valid_reaction_term=False)


def sinh(obj):
    return _Arithmeticed(
        _Function(obj, "numpy.sinh", "sinh"), valid_reaction_term=False
    )


def sqrt(obj):
    return _Arithmeticed(
        _Function(obj, "numpy.sqrt", "sqrt"), valid_reaction_term=False
    )


def tan(obj):
    return _Arithmeticed(_Function(obj, "numpy.tan", "tan"), valid_reaction_term=False)


def tanh(obj):
    return _Arithmeticed(
        _Function(obj, "numpy.tanh", "tanh"), valid_reaction_term=False
    )


def trunc(obj):
    return _Arithmeticed(
        _Function(obj, "numpy.trunc", "trunc"), valid_reaction_term=False
    )


def vtrap(obj1, obj2):
    return _Arithmeticed(
        _Function2(obj1, obj2, "vtrap", "vtrap"), valid_reaction_term=False
    )


class _Product:
    def __init__(self, a, b):
        self._a = a
        self._b = b

    def __repr__(self):
        return f"({self._a!r})*({self._b!r})"

    # Change any Species to _ExtracellularSpecies so _semi_compile gives the
    # _grid_id and not the species _id
    def _ensure_extracellular(self, extracellular=None, intracellular3d=None):
        p = _Product(self._a, self._b)
        if extracellular:
            from . import species

            # for item in [self._a, self._b]:
            # if isinstance(item,species.Species):
            #    ecs_species = item[extracellular]._extracellular()
            #    items = ecs_species
            # elif hasattr(item,'_ensure_extracellular'):
            # if hasattr(item,'_ensure_extracellular'):
            #    item._ensure_extracellular(extracellular=extracellular)
            if hasattr(self._a, "_ensure_extracellular"):
                p._a = self._a._ensure_extracellular(extracellular=extracellular)
            if hasattr(self._b, "_ensure_extracellular"):
                p._b = self._b._ensure_extracellular(extracellular=extracellular)

        """if intracellular3d:
            from . import species
            for item in [self._a, self._b]:
                if isinstance(item,species.Species):
                    ics_species = item._intracellular_instances[intracellular3d]
                    items = ics_species
                elif hasattr(item,'_ensure_extracellular'):
                    item._ensure_extracellular(intracellular3d=intracellular3d)"""
        if intracellular3d:
            from . import species

            if hasattr(self._a, "_ensure_extracellular"):
                p._a = self._a._ensure_extracellular(intracellular3d=intracellular3d)
            if hasattr(self._b, "_ensure_extracellular"):
                p._b = self._b._ensure_extracellular(intracellular3d=intracellular3d)
        return p

    @property
    def _voltage_dependent(self):
        for item in [self._a, self._b]:
            try:
                if item._voltage_dependent:
                    return True
            except AttributeError:
                pass
        return False

    def _semi_compile(self, region, instruction):
        return f"({self._a._semi_compile(region, instruction)})*({self._b._semi_compile(region, instruction)})"

    def _involved_species(self, the_dict):
        self._a._involved_species(the_dict)
        self._b._involved_species(the_dict)

    def ast(self, region=None, use_react_var=False):
        if _ast_config["nmodl_support"]:
            if hasattr(self._a, "ast"):
                lhs = self._a.ast(region)
            else:
                lhs = Name(String(self._a))
            if hasattr(self._b, "ast"):
                rhs = self._b.ast(region)
            else:
                rhs = Name(String(self._b))
            return ParenBinaryExpression(lhs, BinaryOp.BOP_MULTIPLICATION, rhs)

    def _evaluate(self, location, instruction):
        return self._a._evaluate(location, instruction) * self._b._evaluate(
            location, instruction
        )


class _Quotient:
    def __init__(self, a, b):
        self._a = a
        self._b = b

    def __repr__(self):
        return f"({self._a!r})/({self._b!r})"

    def ast(self, region=None, use_react_var=False):
        if _ast_config["nmodl_support"]:
            if hasattr(self._a, "ast"):
                lhs = self._a.ast(region)
            else:
                lhs = Name(String(self._a))
            if hasattr(self._b, "ast"):
                rhs = self._b.ast(region)
            else:
                rhs = Name(String(self._b))
            return ParenBinaryExpression(lhs, BinaryOp.BOP_DIVISION, rhs)

    # Change any Species to _ExtracellularSpecies so _semi_compile gives the
    # _grid_id and not the species _id
    def _ensure_extracellular(self, extracellular=None, intracellular3d=None):
        q = _Quotient(self._a, self._b)
        if extracellular:
            from . import species

            """for item in [self._a, self._b]:
                if isinstance(item,species.Species):
                    ecs_species = item[extracellular]._extracellular()
                    items = ecs_species
                elif hasattr(item,'_ensure_extracellular'):
                    item._ensure_extracellular(extracellular=extracellular)"""
            if hasattr(self._a, "_ensure_extracellular"):
                q._a = self._a._ensure_extracellular(extracellular=extracellular)
            if hasattr(self._b, "_ensure_extracellular"):
                q._b = self._b._ensure_extracellular(extracellular=extracellular)

        if intracellular3d:
            from . import species

            if hasattr(self._a, "_ensure_extracellular"):
                q._a = self._a._ensure_extracellular(intracellular3d=intracellular3d)
            if hasattr(self._b, "_ensure_extracellular"):
                q._b = self._b._ensure_extracellular(intracellular3d=intracellular3d)

        return q

    @property
    def _voltage_dependent(self):
        for item in [self._a, self._b]:
            try:
                if item._voltage_dependent:
                    return True
            except AttributeError:
                pass
        return False

    def _semi_compile(self, region, instruction):
        return f"({self._a._semi_compile(region, instruction)})/({self._b._semi_compile(region, instruction)})"

    def _involved_species(self, the_dict):
        self._a._involved_species(the_dict)
        self._b._involved_species(the_dict)

    def ast(self, region=None, use_react_var=False):
        if _ast_config["nmodl_support"]:
            if hasattr(self._a, "ast"):
                lhs = self._a.ast(region)
            else:
                lhs = Name(String(self._a))
            if hasattr(self._b, "ast"):
                rhs = self._b.ast(region)
            else:
                rhs = Name(String(self._b))
            return ParenBinaryExpression(lhs, BinaryOp.BOP_DIVISION, rhs)

    def _evaluate(self, location, instruction):
        return self._a._evaluate(location, instruction) / self._b._evaluate(
            location, instruction
        )


class _Reaction:
    def __init__(self, lhs, rhs, direction):
        self._lhs = lhs
        self._rhs = rhs
        self._dir = direction

    def __repr__(self):
        return f"{str(self._lhs)}{self._dir}{str(self._rhs)}"

    def __bool__(self):
        return False

    @property
    def _voltage_dependent(self):
        for item in [self._lhs, self._rhs]:
            try:
                if item._voltage_dependent:
                    return True
            except AttributeError:
                pass
        return False

    def ast(self, region=None, use_react_var=False):
        if _ast_config["nmodl_support"]:
            lhs = self._lhs.ast(region, use_react_var)
            rhs = self._rhs.ast(region, use_react_var)
            if region:
                rid = region._id
                rname = region.name if region.name else ""
                rint = Integer(rid, Name(String(rname)))
            else:
                rint = Integer(0, Name(String("unassigned")))

            # rates are replaced in rxd.Reaction with the actual values
            kf = Double("0.0")
            kb = Double("0.0")
            return ReactionStatement(lhs, ReactionOperator(), rhs, kf, kb)


class _Arithmeticed:
    def __init__(self, item, valid_reaction_term=True):
        if isinstance(item, dict):
            self._items = dict(item)
            self._original_items = dict(item)
        elif isinstance(item, _Reaction):
            raise RxDException("Cannot do arithmetic on a reaction")
        else:
            self._items = {item: 1}
            self._original_items = {item: 1}
        self._valid_reaction_term = valid_reaction_term
        self._compiled_form = None

    """
    def _evaluate(self, location):
        if self._compiled_form is None:
            self._compiled_form = _compile(self)
        if len(location) != 3:
            raise RxDException(
                "_evaluate needs a (region, section, normalized position) triple"
            )
        region, sec, x = location
        concentrations = [
            numpy.array(sp()[region].nodes(sec)(x).concentration)
            for sp in self._compiled_form[1]
        ]
        value = self._compiled_form[0](*concentrations)
        if len(value) != 1:
            # this could happen in 3D
            raise RxDException(f"found {len(value)} values; expected 1.")
        return value[0]
    """

    # Change any Species to _ExtracellularSpecies so _semi_compile gives the
    # _grid_id and not the species _id
    def _ensure_extracellular(self, extracellular=None, intracellular3d=None):
        new_arith = _Arithmeticed({})
        if extracellular and hasattr(self, "_items"):
            from . import species

            for item, count in zip(
                list(self._items.keys()), list(self._items.values())
            ):
                if count:
                    if isinstance(item, species.Species):
                        ecs_species = item[extracellular]._extracellular()
                        # self._items.pop(item)
                        new_arith._items[ecs_species] = count
                    elif hasattr(item, "_ensure_extracellular"):
                        new_arith._items[
                            item._ensure_extracellular(extracellular=extracellular)
                        ] = count
                    else:
                        new_arith._items[item] = count
        if intracellular3d and hasattr(self, "_items"):
            from . import species

            for item, count in self._items.items():
                if count:
                    if isinstance(item, species.Species):
                        ics_species = item._intracellular_instances[intracellular3d]
                        # self._items.pop(item)
                        new_arith._items[ics_species] = count
                        # self._items[ics_species] = count
                    elif hasattr(item, "_ensure_extracellular"):
                        new_arith._items[
                            item._ensure_extracellular(intracellular3d=intracellular3d)
                        ] = count
                    else:
                        new_arith._items[item] = count
        return new_arith

    def _short_repr(self):
        items = []
        counts = []
        for item, count in self._items.items():
            if count:
                items.append(item)
                counts.append(count)
        result = ""
        for i, c in zip(items, counts):
            try:
                short_i = f"{i._short_repr()}"
            except:
                short_i = f"{i!r}"
            if result and c > 0:
                result += "+"
            if c == -1:
                result += f"-({short_i})"
            elif c != 1:
                result += f"{c:d}*({short_i})"
            elif c == 1:
                result += short_i
        if not result:
            result = "0"
        return result

    def __repr__(self):
        from . import species

        items = []
        counts = []
        result = ""
        for item, count in zip(list(self._items.keys()), list(self._items.values())):
            if count:
                if isinstance(item, species._SpeciesMathable):
                    items.append(str(item))
                    counts.append(count)
                else:
                    items.append(repr(item))
                    counts.append(count)
        for i, c in zip(items, counts):
            if result and c > 0:
                result += "+"
            if c == -1:
                result += f"-({i})"
            elif c != 1:
                result += f"{c:d}*({i})"
            elif c == 1:
                result += i
        if not result:
            result = "0"
        return result

    def ast(self, region=None, use_react_var=False):
        if _ast_config["nmodl_support"]:
            from . import species

            nodes = None
            for item, count in zip(
                list(self._items.keys()), list(self._items.values())
            ):
                if hasattr(item, "ast"):
                    item_node = item.ast(region)
                elif isinstance(item, int):
                    item_node = Integer(item, Name(String(str(item))))
                elif isinstance(item, float):
                    item_node = Double(str(item))
                else:
                    item_node = LocalVar(Name(String(item)))

                if count == 1:
                    if use_react_var and item_node.is_var_name():
                        term_node = ReactVarName(
                            Integer(1, Name(String("1"))), item_node
                        )
                    else:
                        term_node = item_node
                elif count == -1:
                    if len(self._items) == 1:
                        term_node = UnaryExpression(
                            UnaryOperator(UnaryOp.UOP_NEGATION), item_node
                        )
                    else:
                        term_node = item_node
                else:
                    x = count if len(self._items) == 1 else abs(count)
                    if use_react_var and item_node.is_var_name():
                        term_node = ReactVarName(
                            Integer(x, Name(String(str(x)))), item_node
                        )
                    else:
                        term_node = ParenBinaryExpression(
                            Integer(x, Name(String(str(x)))),
                            BinaryOp.BOP_MULTIPLICATION,
                            item_node,
                        )

                if nodes is None:
                    nodes = term_node
                else:
                    if count < 0:
                        nodes = ParenBinaryExpression(
                            nodes, BinaryOp.BOP_SUBTRACTION, term_node
                        )
                    else:
                        nodes = ParenBinaryExpression(
                            nodes, BinaryOp.BOP_ADDITION, term_node
                        )
            return nodes

    @property
    def _voltage_dependent(self):
        for item in self._items:
            try:
                if item._voltage_dependent:
                    return True
            except AttributeError:
                pass
        return False

    def _semi_compile(self, region, instruction):
        items = []
        counts = []
        items_append = items.append
        counts_append = counts.append
        for item, count in zip(list(self._items.keys()), list(self._items.values())):
            if count:
                try:
                    items_append(item._semi_compile(region, instruction))
                except AttributeError:
                    if isinstance(item, numpy.generic):
                        item = item.item()
                    items_append(f"{item!r}")
                counts_append(count)
        result = ""
        for i, c in zip(items, counts):
            if result and c > 0:
                result += "+"
            if c == -1:
                result += f"-({i})"
            elif c != 1:
                result += f"{c:d}*({i})"
            elif c == 1:
                result += i
        if not result:
            result = "0"
        return result

    def _evaluate(self, location, instruction):
        items = []
        counts = []
        items_append = items.append
        counts_append = counts.append
        for item, count in zip(list(self._items.keys()), list(self._items.values())):
            if count:
                try:
                    items_append(item._evaluate(location, instruction))
                except AttributeError:
                    items_append(item)
                counts_append(count)
        result = 0
        for i, c in zip(items, counts):
            result += c * i
        return result

    def _involved_species(self, the_dict):
        for item, count in zip(list(self._items.keys()), list(self._items.values())):
            if count:
                try:
                    item._involved_species(the_dict)
                except AttributeError:
                    pass

    def _do_mul(self, other):
        if isinstance(other, int):
            items = dict(self._items)
            for i in items:
                items[i] *= other
            return _Arithmeticed(items, self._valid_reaction_term)
        else:
            other = _ensure_arithmeticed(other)
            return _Arithmeticed(_Product(self, other), False)

    def __mul__(self, other):
        return self._do_mul(other)

    def __rmul__(self, other):
        return self._do_mul(other)

    def __abs__(self):
        return _Arithmeticed(
            _Function(self, "numpy.abs", "fabs"), valid_reaction_term=False
        )

    def __pos__(self):
        return self

    def __neg__(self):
        return _Arithmeticed(
            _Function(self, "rxdmath._neg", "-"), valid_reaction_term=False
        )

    def __div__(self, other):
        other = _ensure_arithmeticed(other)
        return _Arithmeticed(_Quotient(self, other), False)

    def __rdiv__(self, other):
        other = _ensure_arithmeticed(other)
        return other / self

    def __truediv__(self, other):
        other = _ensure_arithmeticed(other)
        return _Arithmeticed(_Quotient(self, other), False)

    def __rtruediv__(self, other):
        other = _ensure_arithmeticed(other)
        return other / self

    def __pow__(self, other):
        return pow(self, other)

    def __ne__(self, other):
        other = _ensure_arithmeticed(other)
        _validate_reaction_terms(self, other)
        return _Reaction(self, other, "<>")

    def __gt__(self, other):
        other = _ensure_arithmeticed(other)
        _validate_reaction_terms(self, other)
        return _Reaction(self, other, ">")

    def __lt__(self, other):
        other = _ensure_arithmeticed(other)
        _validate_reaction_terms(self, other)
        return _Reaction(self, other, "<")

    def __add__(self, other):
        other = _ensure_arithmeticed(other)
        new_items = dict(self._items)
        for oitem in other._items:
            if oitem not in new_items:
                new_items[oitem] = other._items[oitem]
            else:
                new_items[oitem] += other._items[oitem]
        return _Arithmeticed(
            new_items, self._valid_reaction_term and other._valid_reaction_term
        )

    def __radd__(self, other):
        return self + other

    def __sub__(self, other):
        other = _ensure_arithmeticed(other)
        new_items = dict(self._items)
        for oitem in other._items:
            if oitem not in new_items:
                new_items[oitem] = -other._items[oitem]
            else:
                new_items[oitem] -= other._items[oitem]
        return _Arithmeticed(new_items, False)

    def __rsub__(self, other):
        other = _ensure_arithmeticed(other)
        return other.__sub__(self)


class Vm(_Arithmeticed, object):
    """represent the membrane potential in rxd rates and reactions"""

    class _Vm(object):
        def __repr__(self):
            return "v"

        @property
        def _voltage_dependent(self):
            return True

        def ast(self, region=None, use_react_var=False):
            if _ast_config["nmodl_support"]:
                return VarName(Name(String("v")), None, None)

        def _evaluate(_, location, instruction):
            _, sec, x = location
            return sec(x).v

    def __init__(self):
        super(Vm, self).__init__(Vm._Vm(), valid_reaction_term=True)


v = Vm()
