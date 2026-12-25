__version__ = "0.1.0"

import os as _os

# Local first: model libraries use what is on disk and never fetch. Set before any of them is imported (they
# read it once); an explicit HF_HUB_OFFLINE=0 in the environment still wins.
_os.environ.setdefault("HF_HUB_OFFLINE", "1")
# The LangChain libraries upload prompts and passages when a developer's tracing variables are set. Nothing is traced out.
for _name in ("LANGSMITH_TRACING", "LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING", "LANGCHAIN_TRACING_V2"):
    _os.environ[_name] = "false"
