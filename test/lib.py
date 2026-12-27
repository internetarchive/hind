""" Things the tests share """

import importlib.machinery
import importlib.util
import os
import sys

HIND = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))

# loads bin/podman-filter as a module
_loader = importlib.machinery.SourceFileLoader('podman_filter', f'{HIND}/bin/podman-filter')
pf = importlib.util.module_from_spec(importlib.util.spec_from_loader('podman_filter', _loader))
_loader.exec_module(pf)

_counts = {'tests': 0, 'fails': 0}


def ok(what, passed, got=''):
  _counts['tests'] += 1
  if not passed:
    _counts['fails'] += 1
    print(f'FAIL: {what}   got: {got}')


def done():
  print(f'{_counts["tests"] - _counts["fails"]} of {_counts["tests"]} tests passed')
  sys.exit(1 if _counts['fails'] else 0)
