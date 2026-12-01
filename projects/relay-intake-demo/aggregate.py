import csv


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
