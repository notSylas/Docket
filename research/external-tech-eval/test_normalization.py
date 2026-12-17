import calendar
from datetime import datetime
from hypothesis import given,settings,strategies as st
import pytest
from normalization import canonical,hybrid_grounded
from decimal import Decimal
import pint

@given(st.integers(1,12),st.integers(1,28),st.integers(2001,2035))
@settings(max_examples=50,deadline=None,derandomize=True,database=None)
def test_explicit_dates_and_changed_operands(m,d,y):
    label=f'{y}-{m:02}-{d:02}'
    assert hybrid_grounded(label,f'{calendar.month_name[m]} {d}, {y}')
    assert not hybrid_grounded(label,f'{calendar.month_name[m]} {d}, {y+1}')

@pytest.mark.parametrize('text',['June','May','Apr'])
def test_unknown_year_never_filled(text):
    assert canonical(text).startswith('XXXX-')
    assert not hybrid_grounded(text,text+' 2025')

@pytest.mark.parametrize('text',['03/04/2025','FY2025-26','last year','tomorrow'])
def test_uncertain_inputs_defer(text):assert canonical(text) is None

def test_percent_not_percentage_points():
    u=pint.UnitRegistry(non_int_type=Decimal)
    assert u.Unit('percent').is_compatible_with(u.Unit('dimensionless'))
    # Therefore Pint dimensionality cannot decide these financial meanings.
    assert u.Quantity(Decimal(1),'percent').to('dimensionless').magnitude==Decimal('.01')

@pytest.mark.parametrize('a,b,want',[('kg','g','1000'),('kWh','MWh','.001'),('m/s','km/h','3.6')])
def test_opt_in_physical_factor(a,b,want):
    from physical_units import factor
    assert factor(a,b) is None
    assert factor(a,b,enabled=True)==Decimal(want)

@pytest.mark.parametrize('a,b',[('kg','s'),('USD','EUR'),('%','dimensionless'),('kg','')])
def test_nonphysical_or_incompatible_never_authorized(a,b):
    from physical_units import factor
    with pytest.raises(ValueError):factor(a,b,enabled=True)
