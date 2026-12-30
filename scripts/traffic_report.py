#!/usr/bin/env python3
"""Render a self-contained, offline traffic optimization report."""
import argparse
import json
from pathlib import Path


def render(data):
    if not isinstance(data, dict) or data.get('kind') != 'traffic_optimization' or data.get('schema_version') != 1:
        raise ValueError('需要 schema_version=1 的 traffic_optimization JSON')
    template = (Path(__file__).parent / 'traffic_ui' / 'report.html').read_text(encoding='utf-8')
    # JSON is placed in an inert script element: prevent closing the element even
    # when user-supplied names contain HTML or JavaScript source.
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    return template.replace('<!-- TRAFFIC_DATA -->', payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True)
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    data = json.loads(Path(args.input).read_text(encoding='utf-8-sig'))
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render(data), encoding='utf-8')
    print(output.resolve())


if __name__ == '__main__':
    main()
