"""Research-only worker substitution; all QueryService and TableQuery checks retained."""
from budget import instrument
instrument()
from operators import OperatorQuery
from docket.services.query import service
service.TableQuery=OperatorQuery
from docket.interfaces.worker import run
run()
