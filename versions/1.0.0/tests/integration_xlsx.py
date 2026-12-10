"""Optional real-openpyxl adapter check using new retained fixture workbooks."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from common import ClipError, write_json
from inputs import load_topics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    root = Path(args.output).expanduser().resolve()
    try:
        if root.exists():
            raise ClipError('Select a new fixture output directory; no cleanup is performed')
        from openpyxl import Workbook, __version__
        root.mkdir(parents=True)
        literal = root / 'literal.xlsx'
        book = Workbook()
        book.active.append(['话题ID', '标题', '内容', '分类', '备注', '评分', '禁用'])
        book.active.append(['T001', '虚构标题', '虚构观点', 'test', '真实XLSX读写测试', 8, False])
        book.active.append(['T002', '禁用样例', '不导出', 'test', '', 0, True])
        book.save(literal)
        book.close()
        topics = load_topics(literal)
        if len(topics) != 2 or topics[0]['score'] != 8.0 or topics[0]['blocked'] is not False or topics[1]['blocked'] is not True:
            raise ClipError('Literal workbook did not normalize correctly')
        formula = root / 'formula.xlsx'
        book = Workbook()
        book.active.append(['编号', '标题', '禁用'])
        book.active.append(['T001', '=1+1', False])
        book.save(formula)
        book.close()
        try:
            load_topics(formula)
        except ClipError as exc:
            if 'formula' not in str(exc):
                raise
            rejection = str(exc)
        else:
            raise ClipError('A formula in a recognized topic field was not rejected')
        write_json(root / 'report.json', {'schema_version': 1, 'passed': True, 'openpyxl': __version__,
                                          'literal_rows': len(topics), 'formula_rejected': True,
                                          'formula_message': rejection})
        print(root / 'report.json')
        return 0
    except (ClipError, ImportError, OSError, ValueError) as exc:
        print(f'FAIL (fixtures retained): {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
