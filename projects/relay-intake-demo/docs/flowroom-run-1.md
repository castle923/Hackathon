# 접수 CSV 집계 사용법

합성 접수 CSV를 구역별 처리 완료·대기로 집계합니다. 빈 상태 행은 제외하고 접수 ID를 표준 오류로 알립니다.

## 실행

```sh
python summary_cli.py fixtures/intake.csv
```

표준 출력은 CSV이며, 제공 예제의 제외 접수 T06은 표준 오류에 표시됩니다.

## 확인

```sh
python -m unittest -v test_summary_cli
```

제공 입력은 합성 예제이며 실제 업무 데이터와 운영 환경은 검증하지 않았습니다.
