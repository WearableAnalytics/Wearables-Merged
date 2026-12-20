"""Clinician scheduler: watch rules that review a cohort before every shift.

rule.py   the rule spec (pydantic; rule.schema.json is generated from it)
slots.py  when a rule is due: shift start minus lead, DST-safe
"""
