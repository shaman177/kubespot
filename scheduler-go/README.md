# Experimental Go Scheduler & Reclamation Controller

**Status: Experimental (`SCHEDULER_LANGUAGE=go`)**

Per the project decision switch (`SCHEDULER_LANGUAGE=python` for the verified demo path),
the active in-cluster controller runs in Python under `controller/` reusing `placement.py`
and `scoring.py`. This Go implementation is kept as an experimental alternative.
