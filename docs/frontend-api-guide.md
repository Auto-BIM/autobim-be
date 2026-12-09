# 프론트엔드 연동 가이드 (API 0.4.0)

이 문서는 프론트엔드가 백엔드에 붙을 때 필요한 흐름과 주의점을 모은 것이다.

- 필드·오류 코드의 원본은 [api.md](api.md)와 [openapi.json](openapi.json)이다. 이 문서와 어긋나면 그 둘이 맞다.
- `openapi.json`은 타입 자동 생성(예: `openapi-typescript`)에 그대로 쓸 수 있다.
- 서버를 띄우면 `/docs`(Swagger UI)에서 직접 호출해 볼 수 있다.

## 1. 어디에 붙나

| 환경 | 주소 | 로그인 |
|---|---|---|
| 로컬 | `http://localhost:8000` ([아래](#로컬-서버-띄우기)) | `AUTOBIM_JWT_SECRET`을 주면 켜진다 |
| 운영 VM | `http://<공인 IP>:8080` (Caddy, HTTP만). 주소는 팀에 따로 공유 | 켜져 있다(0.4.0 배포 이후) |

- CORS는 모든 출처를 허용한다(`*`). 쿠키를 쓰지 않고 `Authorization` 헤더만 쓰므로 다른 출처에서 바로 호출해도 된다.
- 운영은 아직 HTTP만 연다. **HTTPS 페이지에서 `http://…:8080`을 부르면 혼합 콘텐츠로 막힌다.** 개발 서버 프록시(Vite `server.proxy`에서 `/api` → 서버)를 쓰거나 프론트를 같은 서버에 올린다([deploy-oci.md §13](deploy-oci.md)).
- 버전 확인: `GET /health`는 상태와 모델 이름만 준다. API 버전은 `GET /openapi.json`의 `info.version`(지금 `0.4.0`)으로 확인한다.

### 로컬 서버 띄우기

```bash
git clone https://github.com/Auto-BIM/autobim-be && cd autobim-be
AUTOBIM_JWT_SECRET=$(openssl rand -hex 32) docker compose up --build
# → http://localhost:8000/docs
```

- 모델은 Fake라서 어떤 이미지를 올려도 정해진 가짜 결과가 나온다. 화면 흐름 개발에는 충분하다.
- `AUTOBIM_JWT_SECRET` 없이 띄우면 로그인 API가 503 `auth_disabled`다([§6](#6-로그인이-꺼진-서버-503-auth_disabled)).
- 계정 DB와 도면은 Docker 볼륨에 남는다. 처음부터 다시 하려면 `docker compose down -v`.

## 2. 인증 흐름

```
가입  POST /api/auth/signup  {username, password, name}  → 201 User   (토큰은 주지 않는다)
로그인 POST /api/auth/login   {username, password}        → 200 {access_token, token_type:"bearer", expires_in}
이후  모든 요청에 Authorization: Bearer <access_token>
확인  GET  /api/auth/me                                   → 200 User
```

- 가입 응답에는 토큰이 없다. 가입 직후 로그인 상태로 만들려면 같은 아이디·비밀번호로 `/api/auth/login`을 이어서 부른다.
- 토큰은 24시간 유효하다(`expires_in` = 86400초). **refresh token은 없다.** 만료되면 다시 로그인한다.
- **로그아웃 API는 없다.** 프론트가 토큰을 버리면 로그아웃이다.
- 토큰을 어디에 저장할지는 프론트가 정한다.
- 입력 규칙(서버가 검사하지만 폼에서 미리 알려 주면 좋다):
  - `username`: 영문·숫자·`_` 4–32자. 대소문자를 구분하지 않는다(`Alice`와 `alice`는 같은 계정, 응답은 소문자).
  - `password`: 8자 이상.
  - `name`: 앞뒤 공백을 뺀 1–100자.

```ts
const API = import.meta.env.VITE_API_BASE ?? "";

async function api(path: string, init: RequestInit = {}) {
  const token = getToken();                       // 저장 위치는 프론트가 정한다
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const res = await fetch(API + path, { ...init, headers });
  if (res.status === 401) {
    const code = (await res.clone().json().catch(() => null))?.detail?.code;
    if (code === "invalid_token") { clearToken(); goToLogin(); }
  }
  return res;
}
```

## 3. 업로드와 변환 (익명·로그인 공통)

```
1. POST /api/jobs            multipart, 필드 "file"     → 202 Job (status "queued")
2. GET  /api/jobs/{id}       status가 succeeded 또는 failed가 될 때까지 폴링
3. GET  /api/jobs/{id}/files/{json|glb|dxf|ifc}          → 파일 (Job.files에 경로가 있다)
```

- 로그인한 상태(토큰을 보냄)로 올리면 원본이 계정에 도면(`Drawing`)으로 보관되고 `Job.drawing_id`에 그 ID가 들어간다. 익명이면 `drawing_id`는 `null`이다.
- 업로드 거절: 413 `file_too_large`·`image_too_large`, 415 `unsupported_media_type`. 이때는 작업도 도면도 만들어지지 않는다.
- 작업 상태·리비전·보충 입력(`POST /api/jobs/{id}/supplement`)은 [api.md](api.md#작업-상태와-리비전)를 따른다. 0.4.0에서 바뀐 것은 없다.
- 익명 작업과 그 결과는 작업 TTL(기본 72시간)이 지나면 사라진다. 서버를 재시작해도 작업 목록이 사라진다.

## 4. 내 도면

모두 로그인 필수다.

| 요청 | 응답 | 용도 |
|---|---|---|
| `GET /api/drawings` | `Drawing[]`(최신순) | 내 도면 목록 |
| `GET /api/drawings/{id}` | `Drawing` | 도면 하나 |
| `GET /api/drawings/{id}/file` | 원본 파일 | 원본 다시 받기 |
| `POST /api/drawings/{id}/jobs` | 202 `Job` | 보관된 원본으로 다시 변환. `latest_job_id`가 새 작업으로 바뀐다 |
| `DELETE /api/drawings/{id}` | 204 | 도면, 원본, **그 도면으로 만든 작업 전부** 삭제 |

"내 도면 열기" 흐름:

```
GET /api/drawings/{id} → latest_job_id
  ├─ null 이면                          → POST /api/drawings/{id}/jobs 로 변환
  └─ GET /api/jobs/{latest_job_id}
       ├─ 200                           → 결과 표시
       └─ 404 job_not_found             → POST /api/drawings/{id}/jobs 로 다시 변환
```

- 도면은 사용자가 지울 때까지 남지만, 변환 결과(작업)는 72시간 TTL이 지나거나 서버가 재시작하면 사라진다. 그래서 `latest_job_id`가 가리키는 작업이 404일 수 있다. 오류가 아니라 정상 상황으로 다룬다.
- 도면을 지우면 그 도면의 작업도 바로 404가 된다. 열려 있는 결과 화면이 있으면 닫는다.
- 남의 도면·작업은 403이 아니라 404(`drawing_not_found`, `job_not_found`)다.

## 5. 파일 받기: 헤더가 필요하다

로그인해서 만든 작업은 결과 파일(`Job.files`)과 도면 원본을 받을 때도 `Authorization` 헤더가 필요하다. **`<a href>`, `<img src>`, `window.open`, 헤더 없이 URL을 넘기는 3D 뷰어 로더로는 404가 난다.** `fetch`로 받아 blob URL을 만든다.

```ts
async function fetchBlobUrl(path: string): Promise<string> {
  const res = await api(path);
  if (!res.ok) throw new Error(`${res.status}`);
  return URL.createObjectURL(await res.blob());   // 다 쓰면 URL.revokeObjectURL
}

// 3D 뷰어: GLTFLoader 등에 blob URL을 넘긴다
const glbUrl = await fetchBlobUrl(job.files.glb);

// 다운로드 버튼
const a = document.createElement("a");
a.href = await fetchBlobUrl(job.files.dxf);
a.download = `${job.id}.dxf`;
a.click();
```

- 다른 출처에서 호출하면 응답의 `Content-Disposition` 헤더를 JS에서 읽을 수 없다(CORS가 노출하지 않음). 저장 이름은 직접 정한다.
  - 작업 파일: 서버가 쓰는 이름은 `<job_id>.<kind>`(예: `3f2c….glb`)이다.
  - 도면 원본: `Drawing.filename`을 쓴다.
- 익명 작업은 지금처럼 헤더 없이 URL로 받아도 된다. 다만 같은 코드로 처리하려면 항상 `fetch`를 쓰는 편이 단순하다.

## 6. 오류 처리

애플리케이션 오류는 모두 `{"detail": {"code": "...", "message": "..."}}` 형식이다. 화면 분기는 `code`로 한다(`message`는 바뀔 수 있다). 전체 목록은 [api.md](api.md#오류-형식).

| 상황 | 응답 | 프론트 처리 |
|---|---|---|
| 로그인 필요한 요청에 토큰 없음 | 401 `not_authenticated` | 로그인 화면으로 |
| 토큰 만료·변조·무효 | 401 `invalid_token` | **토큰을 지우고** 로그인 화면으로. 익명으로 넘어가지 않는다 |
| 로그인 실패 | 401 `invalid_credentials` | "아이디 또는 비밀번호가 틀렸습니다". 어느 쪽이 틀렸는지 서버도 알려 주지 않는다 |
| 아이디 중복 | 409 `username_taken` | 아이디 칸에 표시 |
| 가입 규칙 위반 | 422 `invalid_username`·`weak_password`·`invalid_name` | 해당 칸에 표시 |
| 남의 것이거나 없음 | 404 `job_not_found`·`drawing_not_found` | "찾을 수 없음" |
| 서버 로그인 꺼짐 | 503 `auth_disabled` | 아래 참고 |

- **422는 형식이 두 가지다.** 가입 규칙 위반은 위 `{"detail": {"code", "message"}}`이고, 필드 누락·타입 오류는 FastAPI 기본 형식 `{"detail": [ ... ]}`(배열)다. `detail`이 배열인지 먼저 확인한다.
- 401 응답에는 `WWW-Authenticate: Bearer` 헤더가 붙는다.

### 6.1 로그인이 꺼진 서버 (503 `auth_disabled`)

서버에 `AUTOBIM_JWT_SECRET`이 없으면:

- `/api/auth/*`, `/api/drawings/*`는 503 `auth_disabled`다.
- `/api/jobs`는 **토큰 없이** 부르면 익명으로 정상 동작하고, 토큰을 붙이면 503 `auth_disabled`다.

그래서 `auth_disabled`를 받으면 로그인 UI를 숨기거나 끄고, 저장된 토큰을 버린 뒤 익명으로 업로드하게 한다. 시작할 때 `GET /api/auth/me`를 한 번 불러 보면(토큰이 없으면 401 `not_authenticated`, 꺼져 있으면 503) 로그인 사용 가능 여부를 알 수 있다.

## 7. 0.3.0 → 0.4.0 변경 요약

- 추가: `/api/auth/signup`, `/api/auth/login`, `/api/auth/me`, `/api/drawings`(목록·조회·원본·삭제·재변환).
- `Job`에 `drawing_id`(string | null) 필드 추가.
- 기존 `/api/jobs` 경로는 401·503 응답이 추가됐을 뿐, 토큰 없이 부르면 이전과 같다. Plan 스키마(`1.0`)는 그대로다.
