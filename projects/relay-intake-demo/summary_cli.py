import csv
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
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["구역", "처리 완료", "대기"])
    for area in sorted(counts):
        writer.writerow([area, *counts[area]])
    for ticket in excluded:
        print(f"{ticket} 제외: 유효하지 않은 상태", file=sys.stderr)


if __name__ == "__main__":
    main()
