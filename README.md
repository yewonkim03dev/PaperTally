# 설문지 집계

USB 스캔본이나 웹캠 사진을 Windows에서 집계하는 데스크톱 앱입니다. 양식과 기준 이미지는 사용자 PC의 로컬 SQLite에 저장됩니다.

## Windows에서 실행

[SurveyFlow 릴리즈](https://github.com/yewonkim03dev/SurveyFlow/releases)의 **QuestionnaireTabulatorSetup-x64.exe**를 받아 실행하세요. 설치 중 **바탕화면에 바로가기 만들기**를 선택할 수 있습니다. 설치 후 시작 메뉴에서 **설문지 집계**를 열 수 있습니다.

### 양식 등록

1. **기준 파일로 새 양식**에서 빈 양식 또는 같은 양식의 작성된 스캔 한 장을 선택합니다. 웹캠으로 촬영한 사진도 기준으로 쓸 수 있습니다.
2. 빈 양식일 때만 **기준 이미지가 미작성 원본입니다**를 선택합니다.
3. 문항 유형을 선택합니다. 객관식은 선택지마다 펜으로 표시하는 안쪽을 드래그합니다. 손글씨는 답변이 들어가는 칸 전체를 드래그합니다. 등록한 양식은 다음 실행에서도 선택할 수 있습니다.
4. 같은 선택지를 여러 문항에서 쓰면 원본 문항을 선택하고 **선택지 복사…**에서 시작과 마지막 문항 번호를 입력합니다. 기존 응답 영역은 유지됩니다. 새 문항에서는 복사된 선택지의 응답 영역을 순서대로 드래그합니다.
5. 영역을 바꿀 선택지를 클릭하고 **영역 다시 지정**을 누른 뒤 이미지에서 새 영역을 드래그합니다. 선택지 목록에서 항목을 위아래로 끌면 이름과 영역이 함께 이동합니다. **양식 저장**을 눌러 반영합니다.

### 양식 관리

1. 옮길 양식을 선택한 뒤 **양식 관리 → 선택한 양식 내보내기…**에서 `.qform` 파일을 저장합니다.
2. 다른 PC에서 **양식 관리 → 양식 불러오기…**를 눌러 파일을 선택하면 바로 사용할 수 있습니다. 이름이 같으면 `양식 이름 (2)`처럼 번호를 붙여 새 양식으로 추가합니다.
3. 저장된 양식을 지우려면 **양식 관리 → 선택한 양식 삭제…**를 누르고 양식 이름을 확인합니다. `.qform` 파일이 있다면 다시 불러올 수 있습니다.

양식 파일에는 기준 이미지와 문항, 선택지, 응답 영역이 들어갑니다. 기준으로 작성된 설문지를 사용했다면 그 기준 이미지의 필기도 함께 들어갑니다. 집계 결과는 **엑셀 저장**에서 따로 저장합니다.

### USB 스캔본과 웹캠

- **USB 스캔본**에서 양식과 폴더 경로를 지정하고 **USB 자동 일괄 집계**를 누르세요. 하위 폴더의 PDF, HEIC/HEIF, JPG, PNG, TIFF, BMP, WebP, GIF, AVIF, JPEG 2000, PNM, PCX, DCX, TGA 등에서 스캔을 찾습니다. 파일 형식은 내용으로 판별합니다. PDF, TIFF, HEIF 등 여러 쪽을 담을 수 있는 형식은 페이지별로 처리하고, GIF·애니메이션 이미지에서는 첫 프레임을 사용합니다. 손상 파일의 이름과 오류는 처리 기록에 남습니다.
- **웹캠 촬영**에서 카메라를 켜고 종이 전체가 보이도록 한 장씩 촬영하세요. **촬영분 집계**를 누르면 모아 둔 사진 전체를 처리합니다.
- **검토 및 집계**에서 검토 대상으로 표시된 응답을 확인한 뒤 **엑셀 저장**을 누르세요. 앱의 객관식 집계와 엑셀 첫 시트는 같은 선택지를 사용하는 문항을 한 표에 모읍니다. 엑셀에는 선택지별 상세 집계와 비율, 페이지별 응답, 처리 기록도 들어갑니다. 검토 대상 응답은 확정할 때까지 객관식 건수와 유효 응답 비율에서 제외됩니다. 확인한 결과는 앱을 닫기 전에 엑셀로 저장하세요.

한 번에 같은 양식의 폴더 또는 촬영분을 처리합니다. 페이지 레이아웃이 다른 설문지는 페이지별 양식을 등록하세요. USB 원본은 읽기만 하므로 검토 중에는 USB를 연결해 두세요. 수기로 작성된 기준 이미지를 저장하면 필기가 있는 기준 이미지 사본도 로컬 양식 DB에 포함됩니다.

### 키보드 빠른 검토

**검토 및 집계 → 빠른 검토**에서 현재 문항의 원본 영역이 자동으로 확대됩니다. 기본값인 **검토 필요만**을 켜면 AI 판독이 다른 페이지부터 열고, 응답을 확정하면 다음 검토 필요 문항으로 이동합니다. 체크를 풀면 자동 판독하거나 이미 확정한 응답도 페이지 순서대로 볼 수 있습니다. 앱을 다시 열면 마지막 필터 설정을 사용합니다.

| 키 | 동작 |
| --- | --- |
| `1`–`9`, `0` | 선택지 선택 또는 무응답. 복수 선택 문항에서는 번호마다 체크가 반전됩니다. |
| `Enter`, `Shift+Enter` | 현재 응답 확정 후 이동 또는 현재 페이지의 일괄 확정 확인창 |
| `Tab`, `Shift+Tab` | 다음·이전 검토 필요 문항 |
| `↑` / `↓`, `←` / `→` | 문항 이동, 페이지 이동 |
| `Space` | 확대 영역과 전체 페이지 전환 |
| `Ctrl+Z`, `Ctrl+Shift+Z` 또는 `Ctrl+Y` | 실행 취소, 다시 실행 |
| `Ctrl+S`, `F1` | 엑셀 저장, 단축키 도움말 |

주관식 입력 중에는 편집기의 일반 키를 사용하고 `Ctrl+Enter`로 응답을 확정합니다. macOS에서는 표의 `Ctrl` 대신 `Command` 키를 사용합니다. 일괄 확정 화면에서는 반영될 응답을 확인할 수 있습니다. 단일 선택 문항에 후보가 여러 개 남아 있으면 해당 문항은 개별 검토로 남습니다.

최근 집계 한 건의 응답, 빠른 검토 초안, 마지막 위치와 확대 설정을 앱 데이터 폴더의 `review.sqlite3`에 저장합니다. 다시 실행한 뒤 **검토 및 집계 → 이전 검토 이어서**를 누르세요. 웹캠 촬영본은 기록에 함께 저장되고 USB 스캔본은 원래 경로에서 다시 읽습니다. 실행 취소와 다시 실행은 앱이 열린 동안 사용할 수 있습니다.

### 객관식 판독 엔진

- **OpenCV OMR**이 기본값입니다. 기존 객관식과 표 안의 체크나 동그라미를 판독합니다.
- **EfficientNet-B0**와 ONNX Runtime은 설치 파일에 포함됩니다. **판독 설정**에서 지정합니다. SmallOMRNet과 YOLO12n은 **모델 다운로드**로 받거나 USB에 있는 `.onnx` 파일의 폴더를 지정합니다. 파일 이름은 각각 `smallomrnet.onnx` 또는 `omr_model.onnx`, `checkbox_yolo12n.onnx`입니다. 다운로드 파일은 지정 폴더에 저장하고 다음 집계부터 오프라인으로 사용합니다.
- **교차 검증**은 OpenCV와 선택한 AI 모델의 결과가 모두 확실하고 일치할 때 집계합니다. AI가 목표 체크박스를 찾지 못했거나 두 판독이 다르면 페이지 검토에 표시합니다. 인쇄된 체크박스가 없는 표는 OpenCV로 처리할 수 있습니다.
- **사용 가능한 엔진의 결과와 시간 비교**를 켜면 엔진별 판독 시간과 차이를 보여 줍니다. 수동으로 확정한 문항의 응답을 기준으로 일치율을 계산합니다. 각 엔진을 실제 설문지에 비교하기 전에는 OpenCV가 기본값입니다.
- Windows에서 **자동** 또는 **NVIDIA CUDA**를 선택하면 호환되는 NVIDIA 드라이버, CUDA 12.8 이상 12.x, cuDNN 9.x가 준비된 경우 GPU를 사용합니다. CUDA를 초기화할 수 없으면 CPU에서 계속 처리합니다. 설치 파일에는 ONNX Runtime의 CUDA 실행 옵션이 포함되며 CUDA와 cuDNN 라이브러리는 PC에 별도로 준비합니다. [ONNX Runtime CUDA 요구사항](https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html#requirements)
- 맥에서 **자동** 또는 **Apple GPU · Core ML**을 선택하면 ONNX Runtime이 Core ML에 지원되는 연산을 맡깁니다. Core ML을 초기화하지 못하거나 일부 연산이 지원되지 않으면 CPU에서 계속 처리합니다. [ONNX Runtime Core ML](https://onnxruntime.ai/docs/execution-providers/CoreML-ExecutionProvider.html)

집계에 고정된 장수 제한은 없습니다. PDF는 한 페이지씩 읽고, 엑셀의 상세 응답은 시트당 한도에 도달하면 이어지는 시트에 기록합니다. 모델 비교는 한 번의 집계에서 여러 판독을 실행하므로 개별 엔진으로 처리할 때보다 오래 걸립니다.

### 한글 손글씨 OCR 및 문장 교정

Windows PC에 [Ollama](https://ollama.com/download/windows)를 설치하고 실행한 다음, PowerShell에서 로컬 모델을 내려받습니다. 모델 다운로드에는 인터넷 연결과 약 3.3GB의 저장 공간이 필요합니다. 내려받은 모델로 판독할 때는 앱이 해당 PC의 `127.0.0.1:11434`에만 연결합니다.

```powershell
ollama pull qwen3-vl:4b-instruct
```

클라우드 기능을 꺼야 하는 PC에서는 [Ollama 로컬 설정](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features)을 적용한 뒤 Ollama를 다시 시작하세요. 오프라인 PC에 모델을 준비할 때는 연결된 PC에서 내려받은 Ollama 모델 디렉터리를 옮기고, 대상 PC의 `OLLAMA_MODELS`를 해당 디렉터리로 설정합니다.

OCR 원문과 교정 제안은 각각 보입니다. **교정 제안으로 채우기**를 누르거나 답변을 직접 입력한 다음 **이 응답 확정**을 누르세요. Ollama가 준비되지 않았으면 객관식 집계를 계속하고 손글씨 응답은 직접 입력할 수 있습니다. 손글씨 판독과 교정은 글자나 의미를 잘못 추정할 수 있어 확정 전에 이미지를 함께 확인하세요.

## 개발과 패키징

Python 3.12 x64를 사용합니다. Windows에서는 `python -m venv .venv` 실행 후 `.venv\Scripts\python.exe -m pip install -r requirements.txt`, `.venv\Scripts\python.exe main.py`를 실행하세요. 설치 파일을 직접 빌드하려면 Inno Setup 6도 설치하세요.

```cmd
scripts\build_windows.bat
```

설치 파일은 `release\QuestionnaireTabulatorSetup-x64.exe`입니다. 로컬 테스트는 `python -m unittest discover -s tests -v`로 실행합니다.

## Windows 배포

배포할 변경을 `main`에 커밋한 상태에서 배포 표식을 포함한 커밋을 푸시하세요.

```bash
git commit --allow-empty -m "[new_version_distribution] Windows 배포"
git push origin main
```

GitHub Actions가 Windows 설치 파일을 빌드하고, 설치 후 실행 검증을 통과하면 [GitHub Releases](https://github.com/yewonkim03dev/SurveyFlow/releases)에 `QuestionnaireTabulatorSetup-x64.exe`를 올립니다. 릴리스 태그는 [설치 스크립트](installer/QuestionnaireTabulator.iss)의 `MyAppVersion`에서 가져옵니다. 다음 버전을 배포할 때는 이 값을 올려 커밋하세요.

`[distribution_test]`가 들어간 커밋은 빌드, 설치 실행 검증, 배포할 파일과 버전 확인까지 실행합니다. 일반 푸시는 Windows 빌드와 Actions 산출물 업로드까지 실행합니다.

앱 아이콘은 [Lucide의 Clipboard List](https://lucide.dev/icons/clipboard-list)를 사용합니다. [라이선스](assets/lucide-license.txt)는 앱과 함께 배포합니다.
