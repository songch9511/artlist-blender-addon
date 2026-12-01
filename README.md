한국어 | [English](README.en.md)

# Artlist for Blender (비공식)

Blender의 3D 뷰포트에서 내 Artlist 계정으로 이미지·비디오·3D 모델을 생성하고, 결과를 열려 있는 씬에 바로 배치하는 애드온입니다. 장면을 글로 설명하면 Claude가 블록아웃을 만들어 주는 Scene builder와, Claude가 열린 씬을 직접 다루는 Claude Bridge도 들어 있습니다.

> 개인이 만든 비공식 프로젝트입니다. Artlist, Higgsfield, Anthropic, Blender Foundation과 관련이 없으며 어느 곳의 지원도 받지 않습니다. Artlist의 공식 MCP 엔드포인트와 본인 계정 로그인만 사용합니다. Artlist 이용약관을 지키는 것은 사용자의 책임입니다.

![뷰포트 UI](docs/images/ui.png)

## 필요한 것

- Blender 4.2 이상
- [Claude Code](https://claude.com/claude-code): Artlist 연결과 Scene builder에 사용
- AI 크레딧이 있는 Artlist 계정

## 설치

### 한 줄 설치 (macOS · Linux)

```bash
curl -fsSL https://songch9511.github.io/artlist-blender-addon/get.sh | sh
```

Blender를 찾아 확장을 설치·활성화하고, Claude Code에 Artlist 서버를 등록합니다. Blender를 못 찾으면 `BLENDER=/path/to/blender` 를 앞에 붙여 실행합니다.

### Blender 저장소로 등록 (업데이트까지 받기)

1. Blender: `Edit > Preferences > Get Extensions > Repositories > + > Add Remote Repository`
2. URL에 `https://songch9511.github.io/artlist-blender-addon/index.json` 입력
3. Get Extensions에서 "Artlist" 를 검색해 설치

### 직접 받아 설치

[`docs/`](docs) 의 `artlist_blender-*.zip` 을 받아 Blender 창에 끌어다 놓습니다. Windows는 [`installer/`](installer) 의 `install.bat` 와 `install.ps1`, `install_addon.py` 를 zip과 같은 폴더에 두고 `install.bat` 를 실행해도 됩니다.

### Artlist 로그인 (한 번만)

```bash
claude mcp add --scope user --transport http artlist https://mcp.artlist.io/mcp
```

```bash
claude mcp login artlist
```

한 줄 설치를 썼다면 첫 번째 명령은 이미 실행돼 있습니다.

## 사용법

Blender를 열면 3D 뷰포트 하단에 UI가 보입니다. 크레딧 칩(Connect)을 눌러 연결을 확인한 뒤 프롬프트를 입력하고 Generate를 누릅니다. 탭, 모델 선택, 설정, 한글 입력, Claude Bridge 등 자세한 내용은 [USAGE.ko.md](USAGE.ko.md) 를 참고하세요.

## 개발

| 경로 | 내용 |
|---|---|
| `artlist_blender/` | 애드온 소스 |
| `tests/` | 모의 Artlist 서버와 Blender(bpy) 테스트 |
| `installer/` | 설치 스크립트 |
| `docs/` | 배포용 zip, Blender 저장소 색인, 한 줄 설치 스크립트 (GitHub Pages) |

새 버전은 `artlist_blender/blender_manifest.toml` 의 `version` 을 올린 뒤 아래를 실행하고 커밋합니다.

```bash
BLENDER=/path/to/blender sh build.sh
```

## 라이선스

GPL-3.0-or-later. [LICENSE](LICENSE) 참고.
