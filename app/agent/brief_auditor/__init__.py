"""Brief Auditor package: checks every case citation in a legal brief against the case database.

Pipeline (one module per step): fetch.py -> extract.py -> citations.py -> casedb.py /
gateway.py (lookup) -> checks.py (code checks) -> judge.py (AI judge) -> assemble.py.
pipeline.py runs the steps in order; config.py holds every format guess and threshold;
datatypes.py holds the shared data shapes all modules build to.
"""
