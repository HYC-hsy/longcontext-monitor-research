"""Create the first-pass review file and a separate private key. Do not publish the key yet."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
from random import SystemRandom

HERE = Path(__file__).resolve().parent


def blind(root):
    if root.resolve().is_relative_to(HERE.parents[1]):
        raise ValueError('Keep the key and run directory outside the checkout.')

    def read(path):
        return json.loads(path.read_text(encoding='utf-8'))

    plan = read(HERE/'plan.json')
    schedule = (HERE/'sessions.csv').read_text(encoding='utf-8')
    if sha256(schedule.encode()).hexdigest() != plan['schedule']:
        raise ValueError('schedule mismatch')
    rows = list(csv.DictReader(schedule.splitlines()))
    SystemRandom().shuffle(rows)
    reviews, key = [], {}
    for serial, row in enumerate(rows, 1):
        n = int(row['session'])
        path = root/f'{n:03d}'
        result = read(path/'complete.json')
        record = read(path/'wakes.jsonl')
        if (result['session'] != n or result['schedule'] != plan['schedule'] or record['delivered']
                or len(record['before']) != plan['cases'][row['case']]['entries']
                or record['wake'] != plan['cases'][row['case']]['wake']):
            raise ValueError(f'inconsistent session {n}')
        name = f'case-{serial:02d}'
        key[name] = row
        ok = record['outcome'] == 'wake_no_tool'
        reviews.append(dict(id=name, case=row['case'], completed=ok,
                            reminder=record['reminder']))
    out = root/'review'
    out.mkdir(exist_ok=False)
    for filename, data in [('PRIVATE_KEY.json', key), ('blind.json', reviews)]:
        body = json.dumps(data, indent=2, ensure_ascii=False).encode('utf-8')
        (out/filename).write_bytes(body)
        print(filename, len(data), sha256(body).hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('private', type=Path)
    blind(parser.parse_args().private)
