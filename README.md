# video-frames 3.9.1

YouTube 영상 링크를 하나 보내면 Mac에서 초당 한 장씩 전체 화면을 저장하고, 원음 전사·화자 구분·자막·화면 하단 문자를 시간순으로 대조합니다. 전사가 불확실한 구간은 다른 음성 모델로 재검토합니다. 분석 결과는 작업 폴더에 남습니다.

## Mac에 설치하기

macOS에서 Python 3.12, ffmpeg, ffprobe와 Node가 필요합니다. 아래 명령은 저장소 루트에서 실행합니다. 처음 설치하면 Python 패키지와 공개 모델을 내려받습니다. 다른 플랫폼의 기존 영상 묶음 작업은 [기존 사용법](skills/video-frames/references/bundle-workflows.md)을 참고하세요.

```sh
skills/video-frames/scripts/setup-mac
skills/video-frames/scripts/analyze --check
skills/video-frames/scripts/analyze 'https://youtu.be/VIDEO_ID_11'
```

- 3.8.0과 3.8.1의 분석 환경과 묶음을 그대로 읽습니다. 새로 설치하는 경우에도 호환 런타임 경로는 `~/.local/share/video-frames/3.8.0`입니다. 설치가 중단되었거나 다른 환경이 필요하면 새 경로를 `VF_RUNTIME`으로 지정해 설치와 실행에 사용하세요.
- Codex에서 쓰려면 `skills/video-frames` 폴더를 사용자 스킬 경로 `~/.codex/skills/video-frames`에 설치하세요. 기존 설치가 있다면 변경 사항을 먼저 보존하세요.
- 일반 영상 스킬과 선택이 겹치는 경우 아래 한 줄을 사용자 또는 프로젝트의 `AGENTS.md`에 둘 수 있습니다. 설치 프로그램은 개인 지침을 편집하지 않습니다.

> 메시지 전체가 YouTube 단일 영상 주소 하나이면 일반 영상 도구나 웹 요약을 시작하기 전에 video-frames 스킬을 읽고 전체 로컬 분석을 실행한다. 인용·재생목록·다른 목적이 있는 요청은 제외하며, 실행 승인과 접근 제한은 유지한다.

## 결과 확인

`ytframes_out/<영상 ID>/review.html`에서 프레임, 원음, 자동 자막과 전사를 함께 검토합니다. 같은 주소는 같은 작업 폴더의 결과를 재사용합니다. 새 분석은 `--fresh`로 별도 폴더에 만듭니다. 원어 자막과 오디오 유무에 따라 일부 분석만 가능할 수 있습니다. 영상과 자막을 내려받을 권한이 있는 자료만 사용하세요.

### 앱에서 재생하기

```sh
skills/video-frames/scripts/preview --reuse-address ytframes_out/VIDEO_ID_11/review.html
```

출력된 `/watch`와 `/report` 주소를 같은 Mac의 앱 내부 브라우저에서 엽니다. 별도 검증 문서를 함께 보려면 `--validation validation.md`를 추가합니다. 같은 보고서에서 영상과 문서를 오갈 때는 상단 메뉴를 이용하세요. 서버가 종료되면 같은 명령을 실행해 기존 주소를 복구할 수 있습니다. 해당 포트를 쓸 수 없으면 `--reuse-address`를 생략합니다. 원본 속도의 `playback.mp4`와 1fps로 읽은 OCR, 원음 전사, 추정 화자, YouTube 자막이 같은 재생 시각을 따릅니다. 소리가 없는 영상도 재생됩니다. 분석 데이터와 미디어는 Mac에 남습니다. 서버는 마지막 요청 후 120분 뒤 종료됩니다. 로컬 브라우저에서 HTML 파일을 직접 열려면 결과 폴더를 함께 보관하세요.

[스킬 사용법](skills/video-frames/SKILL.md) · [환경과 결과 파일](skills/video-frames/references/local-analysis.md) · [음성 유무 비교 방법](docs/audio-comparison.md) · [변경 기록](docs/버전별_정리.md) · [테스트](dev/README.md)
