# buzz-offline-ko

한국어와 영어가 섞인 강의 녹음을 Mac 안에서 전사하는 [Buzz](https://github.com/chidiwilliams/buzz) 확장입니다. 녹음을 끌어다 놓으면 시작 시각과 발화자 역할이 붙은 TXT와 SRT 자막이 만들어집니다.

![녹음을 추가하면 전사, 빈 구간 보완, 역할 추정을 거쳐 녹음별 폴더에 저장됩니다](docs/images/flow.svg)

## 강점

- **녹음이 Mac을 떠나지 않습니다.** 전사와 역할 추정을 모두 로컬 모델로 처리합니다. API 키와 사용료가 없고, 설치가 끝나면 인터넷 없이도 동작합니다.
- **한국어와 영어가 섞여도 빠진 말을 다시 찾습니다.** 소리는 있는데 자막이 빈 구간을 잘라 언어를 다시 감지합니다.
- **읽기 좋은 문단으로 정리합니다.** 짧은 자막을 문단으로 묶고 강사·조교·학생 역할을 추정해 붙입니다.
- **넣어 두면 알아서 처리합니다.** 로그인하면 자동으로 시작하고, Buzz를 닫아도 새 녹음이 들어오면 다시 열어 전사합니다.

### 빈 구간 보완 예시

아래는 macOS 음성으로 만든 15초 샘플의 실제 결과입니다. 1차 전사에서 빠진 영어 두 문장이 자동으로 채워졌습니다.

![1차 전사에서 비어 있던 영어 구간이 보완 후 채워진 타임라인](docs/images/gap-repair.svg)

```text
[00:00:00] 강사
안녕하세요. 오늘은 머신러닝의 기본 개념을 살펴보겠습니다. 먼저 지도학습과 비지도학습의 차이를 설명하겠습니다. Supervised learning uses labeled examples. The model learns to map each input to the correct answer.
```

## 설치

Apple Silicon Mac과 Xcode Command Line Tools가 필요합니다. `/usr/bin/python3 --version`이 동작하지 않으면 `xcode-select --install`을 먼저 실행하세요.

1. 저장소를 계속 둘 위치를 정합니다. 아래 명령은 홈 폴더를 씁니다. 데스크탑·문서·다운로드 폴더에서는 macOS가 백그라운드 접근을 막을 수 있습니다.
2. Buzz가 열려 있으면 종료합니다.
3. 터미널에서 실행합니다.

```sh
cd ~
git clone https://github.com/djaxodnjs1234/buzz-offline-ko.git
cd buzz-offline-ko
/usr/bin/python3 setup.py
```

Buzz 1.4.5와 모델을 내려받아 SHA-256을 확인한 뒤 서비스를 시작합니다. 중간에 끊기면 같은 명령으로 이어받습니다. 다른 버전의 Buzz가 설치되어 있으면 덮어쓰지 않고 멈춥니다. Buzz의 기존 폴더 감시 설정은 이 프로젝트의 폴더로 바뀝니다.

폴더를 옮기거나 새 버전을 받은 뒤에도 Buzz를 종료하고 같은 명령을 다시 실행하세요.

## 사용법

### 1. 녹음 추가

| 방법 | 동작 |
| --- | --- |
| Buzz 창에 끌어다 놓기 | 바로 대기열에 추가 |
| Buzz의 **+** 버튼(New File Transcription) | 바로 대기열에 추가 |
| `inbox/` 폴더에 저장 | 파일이 30초간 바뀌지 않으면 자동 추가 |
| `/usr/bin/python3 watch.py submit 녹음.m4a` | 바로 대기열에 추가 |

WAV, M4A, MP3, FLAC, OGG, OPUS, MP4, MOV, MKV, WEBM, OGM, AVI, WMV를 지원합니다. `inbox/`에 넣은 파일은 처리 후 `transcripts/`로 옮겨지고, 나머지 방법은 원본을 그대로 두고 복사본을 씁니다.

### 2. 결과 확인

```text
transcripts/
└── 샘플 강의/
    ├── 샘플 강의.wav         원본 녹음
    ├── 샘플 강의.txt         시각과 역할이 붙은 문단
    ├── 샘플 강의.srt         자막
    └── 샘플 강의.역할.json   역할 정보
```

빈 구간 보완과 역할 추정은 Buzz에 완료로 표시된 뒤에 이어집니다. `역할.json`이 생기면 TXT가 최종본입니다. 같은 이름의 녹음에는 번호가 붙습니다.

### 3. 진행 상황 보기

전사 중인 녹음은 파란색으로 맨 위에, 대기 중인 녹음은 주황색으로 처리 순서대로 그 아래에 표시됩니다. 상태 칸에서 진행률과 남은 시간, 대기 순번을 볼 수 있습니다. 완료된 녹음은 선택한 정렬을 따릅니다.

모델, 작업, 완료 시각은 행에 마우스를 올리면 나옵니다. 표에 다시 표시하려면 열 제목을 오른쪽 클릭하세요.

### 4. Buzz에서 읽고 듣기

![Buzz 문단 보기 예시](docs/images/viewer.svg)

*화면 구성을 설명하는 그림이며 실제 화면과 세부 모양이 다를 수 있습니다.*

- **시작 시각 클릭**: 그 위치부터 원음을 재생합니다. 재생 중인 문단이 강조됩니다.
- **TXT 전달**: Finder에서 TXT를 선택해 줍니다. LLM 채팅창에 끌어다 첨부할 수 있습니다. 옆 화살표에서 텍스트만 복사할 수도 있습니다.
- **발화자 역할**: 추정된 역할 이름을 고치거나, 같은 녹음의 삼성 전사 TXT를 연결합니다.
- **Finder에서 열기**: 녹음별 폴더를 엽니다.
- **보기 → 자막 편집·재생**: 자막을 한 줄씩 고칩니다.

## 서비스 관리

```sh
/usr/bin/python3 watch.py status   # 실행 상태와 대기 중인 녹음 수
/usr/bin/python3 watch.py stop     # 중지. 서비스가 연 Buzz도 함께 종료
/usr/bin/python3 watch.py start    # 시작. Buzz가 꺼져 있으면 열기
/usr/bin/python3 setup.py --uninstall
```

`stop`은 다음 로그인 전까지 유지됩니다. 제거할 때는 Buzz를 먼저 종료하세요. 녹음, 전사본, Buzz 앱, 모델은 지우지 않습니다.

### 문제가 생겼을 때

| 증상 | 확인할 것 |
| --- | --- |
| 추가했는데 전사가 시작되지 않음 | `watch.py status`에서 자동 전사가 실행 중인지 확인하고 `watch.py start` 실행 |
| "Buzz가 여러 개 열려 있습니다" | Buzz를 하나만 남기고 종료 |
| Buzz에 실패로 표시됨 | `.runtime/queue/`의 파일을 `inbox/`로 옮기고 이름을 바꿔 재시도 |
| 그 밖의 오류 | `.runtime/buzz.log`와 `~/Library/Logs/Buzz/logs.txt` 확인 |

로그에는 녹음 파일 이름과 경로가 들어 있으니 이슈에 올리기 전에 지우세요.

## 처리 속도

16GB M5 MacBook Air에서 잰 값입니다. 녹음 내용과 기기에 따라 달라집니다.

| 녹음 | 길이 | Buzz 전사 시간 |
| --- | --- | --- |
| 실제 강의 | 2시간 36분 | 6분 29초 |
| 대부분 무음인 장시간 파일 | 3시간 2분 | 53초 |

빈 구간 보완과 역할 추정 시간은 별도입니다. 위 실제 강의에서는 약 5분이 더 걸렸습니다.

## 저장 공간

설치에는 약 4GB가 필요합니다. Whisper 모델 1.5GB, Core ML 인코더 1.2GB, Buzz 앱 1.3GB입니다. Buzz에 포함된 Whisper.cpp는 Core ML 인코더가 없으면 실행되지 않으므로 지우지 마세요.

## 개인정보와 한계

- 서비스가 연 Buzz와 후처리는 macOS 샌드박스에서 외부 IP 연결이 차단됩니다. **Buzz를 Dock이나 Finder에서 직접 열면 이 차단은 적용되지 않습니다.** 차단이 필요하면 Buzz를 종료하고 `watch.py start`로 여세요.
- `inbox/`, `transcripts/`, `.runtime/`은 Git에서 제외됩니다.
- 역할은 발화량과 자기소개 표현으로 추정하므로 틀릴 수 있습니다.
- 빈 구간 보완은 빠진 말만 채웁니다. 이미 있는 자막의 오인식은 고치지 않습니다.
- Buzz 1.4.5의 내부 구조에 맞춰져 있어 다른 버전은 지원하지 않습니다.

## 개발

```sh
/usr/bin/python3 -m py_compile *.py buzz_finder/*.py
/usr/bin/python3 -m unittest discover -s tests
```

테스트는 임시 폴더에서 실행되며 Buzz나 모델이 필요 없습니다. 작업 목록 테스트는 PyQt6가 설치된 Python에서만 실행됩니다.

## 라이선스

이 저장소의 코드는 [MIT 라이선스](LICENSE)를 따릅니다. 설치할 때 내려받는 [Buzz](https://github.com/chidiwilliams/buzz), [Whisper.cpp 모델](https://huggingface.co/ggerganov/whisper.cpp), [Sherpa-ONNX와 화자 구분 모델](https://k2-fsa.github.io/sherpa/onnx/speaker-diarization/models.html)에는 각각의 라이선스가 적용됩니다. 이 프로젝트는 Buzz의 공식 배포판이 아닙니다.
