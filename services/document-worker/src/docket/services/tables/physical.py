"""Opt-in physical-dimension adapter, independent of financial semantics.
No currency registry, guessed units, or float arithmetic. Caller retains source cells.
"""
from decimal import Decimal
import pint
_REGISTRY=pint.UnitRegistry(non_int_type=Decimal)
_ALLOWED={'kg':'kilogram','g':'gram','kWh':'kilowatt_hour','MWh':'megawatt_hour','m/s':'meter/second','km/h':'kilometer/hour','s':'second','m':'meter'}
def factor(source,target,*,enabled=False):
    if not enabled:return None
    if source not in _ALLOWED or target not in _ALLOWED:raise ValueError('unknown or nonphysical unit; use Docket financial semantics')
    a,b=_REGISTRY.Unit(_ALLOWED[source]),_REGISTRY.Unit(_ALLOWED[target])
    if not a.is_compatible_with(b):raise ValueError('incompatible dimensions')
    # Multiplicative units only; temperature offsets deliberately outside this experiment.
    result=_REGISTRY.Quantity(Decimal(1),a).to(b).magnitude
    if not isinstance(result,Decimal):raise ValueError('non-Decimal conversion')
    return result
