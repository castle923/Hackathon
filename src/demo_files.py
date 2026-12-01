"""Public synthetic sources for the offline rehearsal. Never used as model output."""

FILES = {
    "aggregate.py": '''import csv


def summarize(stream):
    counts = {}
    excluded = []
    for row in csv.DictReader(stream):
        state = row["상태"]
        if state not in ("처리 완료", "대기"):
            excluded.append(row["ID"])
            continue
        group = counts.setdefault(row["구역"], [0, 0])
        group[0 if state == "처리 완료" else 1] += 1
    return counts, excluded
''',
    "summary_cli.py": '''import csv
import sys
from aggregate import summarize


def main():
    if len(sys.argv) != 2:
        sys.exit("CSV 파일 경로가 필요합니다.")
    try:
        with open(sys.argv[1], encoding="utf-8-sig", newline="") as stream:
            counts, excluded = summarize(stream)
    except (OSError, KeyError, UnicodeError, csv.Error) as error:
        sys.exit(str(error))
    writer = csv.writer(sys.stdout, lineterminator="\\n")
    writer.writerow(["구역", "처리 완료", "대기"])
    for area in sorted(counts):
        writer.writerow([area, *counts[area]])
    for ticket in excluded:
        print(f"{ticket} 제외: 유효하지 않은 상태", file=sys.stderr)


if __name__ == "__main__":
    main()
''',
    "fixtures/intake.csv": "ID,구역,상태\nT01,A,처리 완료\nT02,A,대기\nT03,B,처리 완료\nT04,B,대기\nT05,B,처리 완료\nT06,B,\n",
    "test_summary_cli.py": '''import io
import unittest
from aggregate import summarize


class SummaryTest(unittest.TestCase):
    def test_mixed_status(self):
        stream = io.StringIO("ID,구역,상태\\nT1,A,대기\\nT2,A,\\n")
        self.assertEqual(summarize(stream), ({"A": [0, 1]}, ["T2"]))
''',
}

# The first rehearsal revision deliberately omits the excluded-ticket diagnostic.
FIRST_CANDIDATE = dict(FILES)
FIRST_CANDIDATE["summary_cli.py"] = FILES["summary_cli.py"].replace(
    'print(f"{ticket} 제외: 유효하지 않은 상태", file=sys.stderr)', "pass"
)
