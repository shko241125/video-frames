# 원음 분석이 추가하는 정보 비교

먼저 전체 분석을 끝낸 뒤, 아래 명령에 결과 폴더와 새 대조 폴더를 지정한다. 대조 폴더는 처음 실행할 때 존재하지 않아야 한다. 추가 네트워크 요청 없이 영상 트랙을 재인코딩하지 않고 복사하고, 오디오 트랙을 빼고, 같은 YouTube 자막을 유지한다. 전체 1fps 추출과 하단 OCR을 다시 실행한다. 두 번째 호출부터는 `--make-muted`를 빼고 저장된 두 결과를 비교한다.

```sh
runtime="${VF_RUNTIME:-$HOME/.local/share/video-frames/3.8.0}"
export PATH="$runtime/bin:$PATH"
"$runtime/bin/python" -I -B skills/video-frames/scripts/compare_audio.py \
  ytframes_out/VIDEO_ID_11 controls/VIDEO_ID_11 --make-muted --html
```

`--html`은 원본 분석 폴더에 `compare.html`을 저장한다. 이 페이지에서 ‘화면만’과 ‘+ YouTube 자막’은 같은 원본 플레이어를 음소거한다. 조건을 바꿔도 시각은 그대로 유지된다. 오디오 트랙 자체가 없는 대조군은 대조 폴더의 `review.html`에서 확인한다. 기존 JSON 출력을 유지하며 두 보고서를 아래와 같이 열 수 있다.

```sh
skills/video-frames/scripts/preview ytframes_out/VIDEO_ID_11/compare.html \
  ytframes_out/VIDEO_ID_11/review.html controls/VIDEO_ID_11/review.html
```

결과의 `partial`과 `speech_status=no_audio_track`은 무음 대조군에서 예상되는 상태다. 원래 영상에서 만든 자동 자막에는 간접적으로 음성 정보가 들어 있다. 화면만으로 알 수 있는 범위를 판단하려면 대조군의 `screen.jsonl`에서 화면 문자와 해당 프레임만 살핀다. 묶음의 시트는 자막을 덧붙일 수 있어 이 용도로 사용하지 않는다.

| 지표 | 해석 |
|---|---|
| frames | 같은 초의 프레임 해시와 화면 문자, 자막이 모두 같아야 비교가 진행된다. |
| comparable_frames | 화면 문자와 두 전사 자료를 모두 대조할 수 있는 시각 수다. |
| screen_agreement | 현재 초를 기준으로 4초 전부터 5초 뒤 직전까지의 전사와 순서가 맞는 화면 문자의 비율을 0.8, 0.9, 1.0에서 집계한다. either는 두 결과 중 더 높은 값을 채택했을 때의 상한이다. |
| asr_only_ticks, captions_only_ticks | 한쪽에만 단어 시작 시각이 있는 초 수다. 자막 경계 차이도 포함하므로 누락 구간 수로 해석하지 않는다. |
| screen_support | 차이가 난 부분에서 가까운 화면이 원음 전사, 자막, 둘 다 또는 어느 쪽도 지지하지 않는 경우의 수다. |
| recheck_union_seconds | 재전사한 구간에서 중복된 시간을 한 번만 센 길이다. |

같은 글자가 여러 초에 걸쳐 보일 수 있고, 화면에는 메뉴나 배경 글자도 섞인다. 자동 자막과 원음 전사는 모두 틀릴 수 있다. 사람의 정답 전사 없이 WER·CER이나 화자 오류율을 추정하지 않는다. 두 영상의 상태 파일에서 공통으로 소요된 다운로드는 제외한다. 비교 실행은 한 기기에서의 측정이며 발화 밀도, 길이, 기기 부하에 따라 시간이 달라진다.
