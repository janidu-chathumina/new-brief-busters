"""Brief Auditor pipeline.

1. fetch      - download the brief from brief_url                   (fetch.py)
2. extract    - PDF/DOCX -> clean visible text                      (extract.py)
3. find       - find every citation, group by case                  (citations.py)
4. lookup     - find each case in cases.jsonl                       (casedb.py; Gateway: gateway.py)
5. checks     - code checks: name, quote, page, dissent, overruled  (checks.py)
6. judge      - small AI call for every citation with ruling text   (judge.py)
7. assemble   - verdict rules, evidence cut by code, shape check    (assemble.py)

pipeline.py runs steps 1-7 in order. main.py is the entrypoint.
"""
