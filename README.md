# autobim-be

Auto-BIM 백엔드. 2D 평면도(이미지 또는 DXF)를 중간 표현 **Plan**(mm)으로 바꾸고, 그로부터 웹 3D 뷰어용 `.glb`, SketchUp 객체 편집용 `.ifc`, 벽별 블록 `.dxf`, JSON을 만든다.

> 📖 **처음 오셨다면 [프로젝트 위키](https://github.com/Auto-BIM/autobim-be/wiki)부터 보세요.** 프로젝트 소개, 사용법, 시스템 구조, 평가 결과, 결정 기록, 팀 정보가 15쪽에 정리되어 있습니다. 이 README는 백엔드 코드를 돌리고 고치는 사람을 위한 안내입니다.
>
> | 알고 싶은 것 | 위키 |
> |---|---|
> | 무엇을 하는 프로젝트인지 | [프로젝트 배경과 목표](https://github.com/Auto-BIM/autobim-be/wiki/01-%ED%94%84%EB%A1%9C%EC%A0%9D%ED%8A%B8-%EB%B0%B0%EA%B2%BD%EA%B3%BC-%EB%AA%A9%ED%91%9C) |
> | 웹에서 써 보기 | [사용법](https://github.com/Auto-BIM/autobim-be/wiki/02-%EC%82%AC%EC%9A%A9%EB%B2%95) · 서비스 https://autobim-fe.vercel.app |
> | 세 저장소가 어떻게 이어지는지 | [시스템 구조](https://github.com/Auto-BIM/autobim-be/wiki/04-%EC%8B%9C%EC%8A%A4%ED%85%9C-%EA%B5%AC%EC%A1%B0) |
> | 성능 수치와 한계 | [평가 방법과 결과](https://github.com/Auto-BIM/autobim-be/wiki/09-%ED%8F%89%EA%B0%80-%EB%B0%A9%EB%B2%95%EA%B3%BC-%EA%B2%B0%EA%B3%BC) · [한계와 향후 과제](https://github.com/Auto-BIM/autobim-be/wiki/11-%ED%95%9C%EA%B3%84%EC%99%80-%ED%96%A5%ED%9B%84-%EA%B3%BC%EC%A0%9C) |
> | API 요약 | [API](https://github.com/Auto-BIM/autobim-be/wiki/13-API) (원본 계약은 아래 `docs/api.md`) |

- 설계: [docs/design.md](docs/design.md)
- API: [docs/api.md](docs/api.md) · [docs/openapi.json](docs/openapi.json)
- 기본값: [docs/ASSUMPTIONS.md](docs/ASSUMPTIONS.md)
- 다음 작업: [docs/next-tasks.md](docs/next-tasks.md)
- 프로젝트 로드맵·시스템 명세·결정 기록: [docs/project/](docs/project/README.md)
- 인식 알고리즘: [docs/recognition.md](docs/recognition.md) · OCI 배포: [docs/deploy-oci.md](docs/deploy-oci.md)
- 에이전트/기여 규칙: [AGENTS.md](AGENTS.md) ([CLAUDE.md](CLAUDE.md)는 AGENTS.md를 불러옴)

> 현재 상태(API 0.4.0): 서버는 실제 모델 `seg-v1`(모델 번들 + `seg` 어댑터)과 인식 v1([docs/recognition.md](docs/recognition.md))로 동작한다. 이미지·DXF 입력, L·T·+ 접합부와 벽 교차, `.glb`·`.ifc`·`.dxf`·`.json` 출력, 보충 입력, 로그인·내 도면을 지원한다. 로컬 기본값은 아래처럼 **Fake** 모델(고정 결과)이다.

## 로컬 실행

Python 3.11이 필요하다.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.lock
pip install --no-deps -e .

uvicorn app.main:app --reload
# http://127.0.0.1:8000/docs
```

## Docker

```bash
docker compose up --build
# http://localhost:8000/docs  (작업 파일은 named volume "jobs"에 저장)
```

## 실제 모델(`seg`)

기본은 Fake 모델이라 번들 없이 돌아간다. 실제 모델은 모델 레포(`autobim-model`)가 만든 **모델 번들**(`model.onnx` + `model.json` + `pkg/autobim_seg/`)을 읽는다. 번들은 커밋하지 않는다. 번들을 받고 바꾸는 방법은 [docs/deploy-oci.md](docs/deploy-oci.md) §7과 모델 레포 `docs/MODEL_SPEC.md` §10, 번들 형식은 [docs/project/SYSTEM_SPEC.md](docs/project/SYSTEM_SPEC.md) §3.1~3.3을 본다.

```bash
pip install -e '.[seg]'                      # onnxruntime, opencv-python-headless
export PYTHONPATH=<번들>/pkg                 # 번들과 짝인 autobim_seg를 import
export AUTOBIM_SEG_BUNDLE=<번들>
export AUTOBIM_WALL_SEGMENTER=seg AUTOBIM_OPENING_DETECTOR=seg AUTOBIM_DIMENSION_READER=none
uvicorn app.main:app

docker build --build-arg EXTRAS=seg .         # 이미지에 seg 의존성(requirements-seg.lock)을 넣는다
pytest -m model                               # 실제 번들 테스트. AUTOBIM_SEG_BUNDLE이 없으면 건너뛴다
```

번들 폴더가 없거나 `model.json`의 `autobim_seg_version`이 `autobim_seg`와 다르면 앱이 시작하지 않는다. `/health`의 `model`에는 번들 이름(`model.json`의 `name`)이 나온다.

## 사용 예

```bash
# 1) 업로드 → 작업 생성
curl -s -F "file=@plan.png" http://127.0.0.1:8000/api/jobs
# {"id": "<JOB>", "status": "queued", "revision": 0, ...}

# 2) 상태 · Plan · 확인 필요 요소
curl -s http://127.0.0.1:8000/api/jobs/<JOB>

# 3) 보충 입력 → 재생성 (모델은 다시 돌지 않고, 기존 요소 ID는 유지됨)
curl -s -H 'Content-Type: application/json' \
  -d '{"scale": {"building_width_mm": 12000}, "resolved": ["o3"]}' \
  http://127.0.0.1:8000/api/jobs/<JOB>/supplement

# 4) 결과 파일
curl -s -o model.glb http://127.0.0.1:8000/api/jobs/<JOB>/files/glb
curl -s -o model.dxf http://127.0.0.1:8000/api/jobs/<JOB>/files/dxf
curl -s -o plan.json http://127.0.0.1:8000/api/jobs/<JOB>/files/json
curl -s -o model.ifc http://127.0.0.1:8000/api/jobs/<JOB>/files/ifc
```

## 설정

`config/settings.yaml`에서 모델 구현을 고른다. 환경변수로 덮어쓸 수 있다.

| 환경변수 | 기본값 | 값 |
|---|---|---|
| `AUTOBIM_CONFIG` | `config/settings.yaml` | 설정 파일 경로 |
| `AUTOBIM_WALL_SEGMENTER` | `fake` | `fake` · `seg` |
| `AUTOBIM_OPENING_DETECTOR` | `fake` | `fake` · `seg` |
| `AUTOBIM_DIMENSION_READER` | `fake` | `fake` · `none` |
| `AUTOBIM_SEG_BUNDLE` | 없음 | `seg`가 읽을 모델 번들 폴더 |
| `AUTOBIM_SEG_THREADS` | `2` | `seg`의 ONNX Runtime 스레드 수 |
| `AUTOBIM_DATA_DIR` | `data/jobs` | 작업 파일 저장 위치 |
| `AUTOBIM_CORS_ORIGINS` | `*` | 브라우저 호출을 허용할 출처. 쉼표로 구분(`http://localhost:5173,https://app.example.com`) |

## 테스트

```bash
pytest -q                                  # Fake 모델로 실행
ruff check .
python scripts/export_openapi.py --check   # API 계약 스냅샷 확인
```

CI(GitHub Actions)는 PR마다 lint, test, OpenAPI 스냅샷, `CLAUDE.md` → `@AGENTS.md` 참조, docker build와 smoke test를 돌린다.
