# CSV 집계 CLI 독립 검증 프로필

`summary_cli.py`로 실행하는 순수 Python CSV 과제에 쓰는 예제다. 운영자가 이 프로필의 판정 기준과 신뢰할 Linux Python 3.10 이상 기본 이미지를 승인한다. 이미 캐시된 이미지의 전체 ID를 확인하고, 운영자만 수정하는 로컬 태그에 연결한 뒤 로컬 Docker 빌더를 사용한다. 기본 이미지에는 `python3`, 표준 라이브러리와 `/usr/bin/env`가 있어야 한다. 볼륨 선언과 민감한 데이터는 없어야 한다.

```powershell
$approvedPythonId = 'sha256:<승인된-로컬-이미지-ID>'
docker image inspect $approvedPythonId --format '{{.Id}}'
docker image tag $approvedPythonId team-room-csv-python:approved
docker build --pull=false --network=none --build-arg BASE=team-room-csv-python:approved -t team-room-csv-verifier:local .\csv-verifier
$verifierImage = docker image inspect team-room-csv-verifier:local --format '{{.Id}}'
python -B verifier.py --db ROOM.sqlite --run-id 1 --image $verifierImage --minutes 15
```

프로젝트 폴더의 레지스트리 접속이 차단된 로컬 빌드 환경에서 실행한다. `inspect`가 표시한 ID가 실제 승인된 ID와 같고 각 명령이 성공했는지 확인한다. 빌드 레시피는 Python 실행기 파일만 복사하고 `RUN`·패키지 설치를 수행하지 않는다. 로컬 캐시를 사용하지 못하는 빌더에서는 작업을 중단하여 승인된 로컬 빌드 경로를 확인한다. 실행 워커는 로컬 이미지 ID로 컨테이너를 만들고 이미지를 가져오지 않는다.

## 입력, 판정과 범위

검증기 PID 1의 표준 입력에 최대 800,000바이트의 UTF-8 JSON 파일 맵을 전달하고 EOF로 닫는다. 맵에는 `summary_cli.py`와 프로젝트 파일이 들어간다. 검증기는 유효한 상대 경로만 새 `/tmp` 작업 폴더에 배타적으로 생성한다. 각 시험은 별도 작업 폴더에서 진행한다. 승인된 워커의 읽기 전용 루트, 네트워크 비활성화, 비특권 UID, 프로세스·메모리·CPU 제한이 전제다.

감독 프로그램이 합성 데이터에 넣은 구역·건수의 기대값을 직접 계산한다. 섞은 입력과 그 역순에서 정렬된 CSV와 제외 건의 ID·설명을 확인하고, 존재하지 않는 경로에서 실패 상태·오류 메시지·빈 표준 출력을 확인한다. 입력에는 셸이 아닌 Python 실행 인자를 사용한다. 후보 소스의 테스트 파일, 출력된 주장, 외부 평가 서비스는 판정 근거로 사용하지 않는다.

감독 프로그램은 Linux에서 non-dumpable로 설정한다. 후보는 제한된 단일 프로세스에서 별도 파이프로 실행되며, 감독 코드가 출력·시간을 제한한다. 프로그램이 종료된 뒤 감독 프로그램이 `{"checks": {"시험 이름": true}}` 형식만 표준 출력에 작성한다. 판정이 거짓일 때는 `false`로 출력하고, 격리 설정 실패·출력 초과·시간 초과·종료 요청 때는 영수증용 결과 없이 비정상 종료한다. PID 1과 컨테이너 밖 리소스의 종료는 [검증 워커](../verifier.py)가 확인한다.

이 프로필의 범위는 정해진 한국어 CSV 헤더·상태를 사용하는 순수 Python 단일 프로세스 CLI다. 종속 패키지 설치, 네트워크, 하위 프로세스, 다른 명령행 계약을 쓰는 과제는 운영자가 별도 시험 프로필을 승인해야 한다. 실제 Docker 동작과 운영자의 기본 이미지 적합성은 사용 전에 별도로 확인한다.

Linux 비특권 사용자로 프로젝트 폴더에서 `python3 -B csv-verifier/test_csv_verifier.py -v`를 실행하면 신뢰된 두 예제의 입출력, 잘못된 경로, 출력 한도, 감독 프로세스 파일 디스크립터 접근과 하위 프로세스 생성 차단을 확인할 수 있다. 이 시험은 Docker의 PID 1 실행 경로를 포함하지 않는다.
