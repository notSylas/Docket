"""Isolated DuckDB comparator. No API for model SQL; fixed relational templates.
Input contract: caller supplies source-authorized, verified leaf cells at a declared grain.
This is not a replacement for StructureReader authorization or semantic grounding.
"""
from dataclasses import dataclass
from decimal import Decimal
import re
import duckdb

@dataclass(frozen=True)
class Cell:
    id: str
    version: str
    group: str
    period: int
    measure: str
    value: Decimal
    unit: str
    chunks: tuple[str,...]
    leaf: bool=True

class Relational:
    def __init__(self, cells, allowed):
        self.cells=tuple(cells)
        if not self.cells or any(c.version not in allowed for c in self.cells):
            raise ValueError('unauthorized or empty input')
        if any(not c.chunks or not c.leaf for c in self.cells):
            raise ValueError('incomplete provenance or subtotal overlap')
        if len({c.id for c in self.cells})!=len(self.cells): raise ValueError('duplicate cell')
        if len({(c.version,c.group,c.period,c.measure) for c in self.cells})!=len(self.cells):
            raise ValueError('ambiguous grain')
        for c in self.cells:
            if not isinstance(c.value,Decimal) or not c.value.is_finite() or not re.fullmatch(r'-?\d{1,18}(?:\.\d{1,6})?',str(c.value)):
                raise ValueError('outside lossless DECIMAL(24,6) envelope')
            if not c.unit: raise ValueError('unknown unit')
        self.db=duckdb.connect(':memory:',config={'enable_external_access':'false','autoload_known_extensions':'false','autoinstall_known_extensions':'false','allow_unsigned_extensions':'false','threads':'1','memory_limit':'128MB','max_temp_directory_size':'0B'})
        self.db.execute('SET lock_configuration=true')
        self.db.execute('CREATE TABLE cells(id VARCHAR, version VARCHAR, grp VARCHAR, period INTEGER, measure VARCHAR, value DECIMAL(24,6), unit VARCHAR)')
        self.db.executemany('INSERT INTO cells VALUES (?,?,?,?,?,?,?)',[(c.id,c.version,c.group,c.period,c.measure,c.value,c.unit) for c in self.cells])
    def close(self): self.db.close()
    def aggregate(self, measure, *, group=False, period=False, selected_group=None, versions=None):
        chosen=[c for c in self.cells if c.measure==measure and (selected_group is None or c.group==selected_group) and (versions is None or c.version in versions)]
        if not chosen or len({c.unit for c in chosen})!=1: raise ValueError('missing or incompatible operands')
        if versions is not None and set(versions)-{c.version for c in chosen}: raise ValueError('missing source')
        # Identifiers are chosen by code, never by a model or the caller.
        dims=[x for x,yes in [('grp',group),('period',period)] if yes]
        prefix=','.join(dims)+',' if dims else ''
        where='measure=?'; params=[measure]
        if selected_group is not None: where+=' AND grp=?';params.append(selected_group)
        if versions is not None:
            where+=' AND version IN ('+','.join('?' for _ in versions)+')';params.extend(versions)
        sql=f'SELECT {prefix}sum(value),list(id ORDER BY id) FROM cells WHERE {where}'
        if dims:sql+=' GROUP BY '+','.join(dims)+' ORDER BY '+','.join(dims)
        rows=self.db.execute(sql,params).fetchall()
        return [{'key':tuple(row[:-2]),'value':row[-2],'ids':row[-1],'unit':chosen[0].unit} for row in rows]
    def ratio(self,numerator,denominator,**kwargs):
        a=self.aggregate(numerator,**kwargs);b=self.aggregate(denominator,**kwargs)
        if len(a)!=1 or len(b)!=1 or a[0]['unit']!=b[0]['unit'] or not b[0]['value']:
            raise ValueError('incompatible ratio or zero denominator')
        return {'value':a[0]['value']/b[0]['value'],'ids':sorted(set(a[0]['ids']+b[0]['ids']))}
