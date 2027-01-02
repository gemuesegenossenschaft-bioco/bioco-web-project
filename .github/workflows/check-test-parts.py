#!/usr/bin/env python3
"""Accept the reports of a split suite only if together they are the whole, green suite (#375).

Reads REPORTS/wordpress-test-report-<part index>-<run attempt>/ and prints the accepted report
files. tests/conftest.py records in each pytest.xml which part ran and what all parts collected.
"""

import re
import sys
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET


def cases(path):
    """Names of all test cases; a missing, empty or red report stops the check."""
    if not path.is_file():
        raise ValueError(f'missing report: {path}')
    rows = list(ET.parse(path).iter('testcase'))
    if not rows:
        raise ValueError(f'no test cases in {path}')
    names = [f"{row.get('classname')}::{row.get('name')}" for row in rows]
    for name, row in zip(names, rows):
        if row.find('failure') is not None or row.find('error') is not None:
            raise ValueError(f'failed test in {path}: {name}')
    return names


def check(root):
    newest = {}
    for folder in root.iterdir():
        match = re.fullmatch(r'wordpress-test-report-(\d+)-(\d+)', folder.name)
        if not match:
            raise ValueError(f'unexpected report folder: {folder}')
        index, attempt = map(int, match.groups())
        # A part that was run again counts with its newest report only.
        newest[index] = max(newest.get(index, (0, folder)), (attempt, folder))
    accepted, names, suites = [], [], set()
    for index, (attempt, folder) in sorted(newest.items()):
        path = folder / 'pytest.xml'
        found = cases(path)
        record = {row.get('name'): row.get('value') for row in ET.parse(path).iter('property')}
        if not {'part', 'collected', 'collection'} <= set(record):
            raise ValueError(f'no part record in {path}')
        own, total = record['part'].split('/')
        if int(own) != index:
            raise ValueError(f'{path} names itself part {own}')
        suites.add((int(total), int(record['collected']), record['collection']))
        names += found
        accepted.append(path)
        if index == 0:
            cases(folder / 'forms.xml')
            accepted.append(folder / 'forms.xml')
        print(f'part {index}: attempt {attempt}, {len(found)} tests', file=sys.stderr)
    if len(suites) != 1:
        raise ValueError(f'parts collected different suites: {sorted(suites)}' if suites else 'missing reports')
    (total, collected, _), = suites
    if set(newest) != set(range(total)):
        raise ValueError(f'missing or unexpected parts: have {sorted(newest)}, expected {total}')
    repeated = [name for name, count in Counter(names).items() if count > 1]
    if repeated:
        raise ValueError(f'tests reported more than once: {repeated[:5]}')
    if len(names) != collected:
        raise ValueError(f'{len(names)} tests reported, {collected} collected')
    print(f'All {total} parts passed: {collected} tests, each exactly once', file=sys.stderr)
    return accepted


if __name__ == '__main__':
    try:
        print(*check(Path(sys.argv[1])), sep='\n')
    except (OSError, ValueError, ET.ParseError) as error:
        raise SystemExit(f'ERROR: {error}')
