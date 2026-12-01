# Artlist for Blender (비공식, 개인 사용)

3D 뷰포트 사이드바(N 패널 > **Artlist**)에서 내 Artlist 계정으로 이미지·비디오·3D 모델을 생성하고, 결과를 열려 있는 씬에 바로 가져오는 Blender 애드온입니다. Artlist의 공식 MCP 서버(`https://mcp.artlist.io/mcp`)만 사용하며, 크레딧은 웹과 같은 계정에서 차감됩니다.

## 기능

| 모드 | 입력 | 결과 |
|---|---|---|
| Image | 프롬프트, 선택적으로 뷰포트 캡처 / F12 렌더 / Blender 이미지 / 파일 | 3D 커서 위치의 텍스처 평면, 또는 활성 오브젝트의 Base Color 텍스처 |
| Video | 프롬프트, 선택적으로 시작 프레임(위와 같은 소스) | 시퀀서 스트립, 또는 무비 텍스처 평면 |
| 3D | 프롬프트 또는 이미지 1장 | GLB를 3D 커서 위치에 임포트 |

- 모델 목록과 모델별 설정(화면비, 해상도, 길이 등)을 Artlist에서 불러옵니다.
- **Check Cost**(ⓘ 버튼)로 생성 전에 크레딧 비용을 확인합니다.
- Artlist가 고비용 확인을 요구하면 패널에 승인/취소 버튼이 뜨고, 승인 전에는 크레딧이 쓰이지 않습니다.
- 결과 파일은 `.blend` 옆 `artlist/` 폴더(또는 환경설정의 Output folder)에 저장되고 History에서 다시 가져올 수 있습니다.

## 뷰포트 UI

3D 뷰포트 하단 가운데에 떠 있는 UI입니다. 입력과 설정은 Blender 기본 대화상자가 아니라 애드온이 직접 그리는 UI에서 합니다(이미지 파일 고르기만 Blender 파일 브라우저를 씁니다).

### 탭

| 탭 | 하는 일 |
|---|---|
| **Scene builder** | 장면을 글로 설명하면 Claude가 열려 있는 씬에 편집 가능한 블록아웃(기본 도형)을 새 컬렉션으로 만듭니다. 이 컴퓨터의 Claude Code CLI를 쓰며 Artlist 크레딧은 쓰지 않습니다. 기존 오브젝트는 건드리지 않습니다. |
| **3D Model** | 텍스트 또는 이미지 1장으로 3D 모델 생성, 3D 커서 위치에 배치 |
| **Image** | 이미지 생성 또는 뷰포트·렌더·이미지를 참조로 변환 |
| **Video** | 비디오 생성, 시작 프레임 지정 가능 |
| **Asset** | 이 파일에서 만든 결과와 내 Artlist 생성물 목록을 보고, 클릭해서 씬에 배치 |

### 요소

| 요소 | 동작 |
|---|---|
| 모델 칩 | 모델 목록 패널. 검색창에 입력해 걸러내고, 길면 휠로 스크롤. 모델을 고르면 그 모델의 설정을 불러와 설정 패널을 엽니다. Scene builder 탭에서는 Claude 모델(Haiku / Sonnet / Opus)을 고릅니다. |
| 설정 칩(슬라이더 아이콘) | 화면비·해상도 같은 모델 옵션(칩으로 선택), 직접 입력하는 값, 결과 배치 방식, 비용 확인 |
| 크레딧 칩 | 클릭하면 Artlist에 연결하고 남은 크레딧을 갱신 |
| 왼쪽 참조 칸(+) | 참조 선택 패널: 없음 / 뷰포트 / 렌더 / 이미지 파일 / 열려 있는 이미지 |
| 프롬프트 영역 | 클릭하거나 `Ctrl+Alt+A` 를 누르면 바 안에서 바로 입력. `Enter` 실행, `Esc` 입력 종료, `Ctrl/Cmd+V` 붙여넣기, `Ctrl/Cmd+A` 전체 선택 |
| **Generate / Build / Refresh** 버튼 | 탭에 맞는 실행. 진행 중에는 **Cancel**, 고비용 승인 대기 중에는 **Approve** 와 그 왼쪽의 **Discard** |

패널은 바깥을 클릭하거나 `Esc` 를 누르면 닫힙니다. 뷰포트가 좁으면 탭이 아이콘만 남고 크레딧 칩이 숨겨집니다.

### 한글 입력

직접 그리는 입력창에서는 OS 입력기를 쓸 수 없어서, 애드온에 두벌식 한글 조합을 넣었습니다.

- 입력 중 `Shift+Space` 또는 입력창 오른쪽의 **EN / 한** 칩으로 전환합니다. **한** 상태에서는 영문 자판 입력이 한글로 조합됩니다(예: `dkssud` → `안녕`).
- OS 입력 소스는 영문으로 두고 이 전환을 쓰는 것이 가장 확실합니다. OS가 자모를 그대로 넘겨주는 경우에도 조합됩니다.
- 다른 곳에서 쓴 글을 붙여넣어도 됩니다.

애드온 환경설정에서 UI를 끄거나(**Prompt bar in the viewport**), 강조색(**Accent color**, 기본값은 Artlist 노랑 `#FFDA2A`)과 Scene builder 기본 모델을 바꿀 수 있습니다. 사이드바(N) 패널도 그대로 있습니다.

## Claude Bridge

Claude(Claude Code 또는 Claude Desktop)가 지금 열려 있는 Blender 씬을 보고 편집하게 해 주는 로컬 연결입니다. Claude에 Artlist 커넥터가 있으면 "의자 3D 모델을 만들어서 씬에 놓아줘" 같은 요청을 Claude가 처음부터 끝까지 처리할 수 있습니다.

1. Blender: 사이드바 > Artlist > **Claude Bridge** > **Start**
2. 같은 패널의 **Copy Claude Code command** 를 눌러 복사된 명령을 터미널에서 한 번 실행합니다. (Claude Desktop은 옆의 복사 아이콘으로 설정 JSON을 복사해 MCP 설정에 붙여 넣습니다.)
3. Claude에게 요청합니다. 제공되는 도구는 다음과 같습니다.

| 도구 | 하는 일 |
|---|---|
| `get_scene_info`, `get_object_info` | 씬과 오브젝트 정보 조회 |
| `capture_viewport` | 뷰포트를 이미지로 캡처해 Claude가 확인 |
| `execute_python` | Blender 안에서 Python(bpy) 실행 |
| `import_asset` | 파일 경로나 URL(예: Artlist 생성 결과)을 씬에 배치 |

보안: 연결은 이 컴퓨터 안(127.0.0.1)에서만 열리고, 시작할 때마다 새로 만드는 토큰(`~/.artlist_blender/bridge.json`, 본인만 읽기 가능)이 있어야 합니다. `execute_python` 은 Claude가 Blender 안에서 임의의 Python을 실행할 수 있다는 뜻이므로, 원치 않으면 환경설정에서 **Let Claude run Python in Blender** 를 끄세요. Bridge는 Start를 누르기 전에는 꺼져 있습니다.

## 설치

1. Blender 4.2 이상: `Edit > Preferences > Get Extensions > ▾ > Install from Disk...` 에서 `artlist_blender.zip` 선택
2. `Preferences > System > Network > Allow Online Access` 켜기
3. 아래 두 연결 방식 중 하나 설정

## 연결 방식

Artlist는 생성용 공개 API나 API 키를 제공하지 않고, 로그인 서버가 등록되지 않은 앱을 거부합니다. 그래서 두 가지 방식을 넣었습니다.

### A. Claude Code 브리지 (기본값, 지금 바로 동작)

Artlist가 공식 지원하는 클라이언트인 Claude Code CLI가 대신 Artlist에 접속합니다. 애드온은 호출 1건마다 CLI를 실행해 그 결과를 읽습니다.

```bash
claude mcp add --scope user --transport http artlist https://mcp.artlist.io/mcp
```

```bash
claude mcp login artlist
```

- 애드온 환경설정의 **MCP server name** 이 `claude mcp list` 에 보이는 이름과 같아야 합니다(돋보기 버튼으로 자동 탐지).
- 호출마다 Claude 모델(기본 `haiku`)이 한 번 돌기 때문에 직접 연결보다 느리고 Claude 사용량이 조금 듭니다.
- 중계 모델이 요청 인자를 바꿔 보내면 결과는 유지하되 상태줄에 경고가 표시됩니다.

### B. 직접 로그인 (Artlist가 허용하는 OAuth client ID 필요)

애드온이 브라우저로 Artlist 로그인을 띄우고(PKCE, `http://127.0.0.1:8765/callback`) 직접 MCP를 호출합니다. 빠르고 Claude가 필요 없지만, Artlist가 발급했거나 허용한 client ID가 있어야 합니다. 임의의 ID로는 로그인 페이지에서 "Something went wrong" 이 뜹니다. Artlist 지원팀에 개인용 MCP 클라이언트 ID(리디렉트 URI 포함)를 요청해 받은 값을 환경설정에 넣으면 됩니다.

## 알아둘 점

- Artlist 이용약관(AUP 4.7)은 "승인되지 않은 자동화 수단·통합"을 금지합니다. 이 애드온은 공식 MCP 엔드포인트와 본인 로그인만 쓰지만, 서드파티 클라이언트가 "승인된" 것인지는 약관에 명시돼 있지 않습니다. 걱정되면 Artlist에 확인하세요.
- 다른 앱의 client ID나 토큰을 빌려 쓰거나 Artlist 웹의 비공개 API를 호출하는 방식은 넣지 않았습니다.
- 생성은 Artlist 서버에서 진행되므로, 대기 중 Cancel을 눌러도 이미 시작된 생성은 끝까지 진행되어 크레딧이 차감될 수 있습니다.

## 테스트

`tests/` 에는 Artlist를 흉내 내는 로컬 모의 서버와, Blender(bpy 모듈) 안에서 전체 흐름을 돌리는 테스트가 있습니다.

```bash
python tests/test_addon.py --cli
```

`--cli` 를 붙이면 실제 Claude Code CLI가 모의 서버로 호출을 중계하는 경로까지 검사합니다.

```bash
python tests/test_bridge.py --cli
```

Bridge와 프롬프트 바 검사입니다. `--cli` 를 붙이면 실제 Claude Code CLI가 Bridge로 Blender에 오브젝트를 만드는 것까지 확인합니다.

```bash
xvfb-run -a -s "-screen 0 1600x900x24" blender --factory-startup --python tests/gui_check.py -- /tmp/artlist_gui
```

화면이 있는 Blender에서 프롬프트 바와 팝업을 스크린샷으로 남기고 뷰포트 캡처를 확인합니다.
