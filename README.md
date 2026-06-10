# memreport-tools

Unreal Engine `.memreport` 분석용 Claude Code 플러그인. 두 개의 스킬을 포함한다:

| 스킬 | 용도 | 입력 | 출력 |
|------|------|------|------|
| **memreport-analyze** | 단일 스냅샷 심층 분석 | `.memreport` 파일 1개 (또는 디렉터리 — 최신 파일 자동 선택) | 25개 섹션 + 부록 A의 한글 Markdown 리포트 (`report.md`) |
| **memreport-diff** | before/after 두 스냅샷 비교 — 메모리 누수 추적 | `.memreport` 파일 2개 (또는 before/after 파일명이 포함된 디렉터리) | 9개 섹션의 한글 Markdown 비교 리포트 (`memory-diff.md`) |

두 스킬 모두 의존성 없는 self-contained Python CLI 스크립트가 실제 파싱/렌더링을 수행한다.
LLM은 스크립트 출력을 그대로 전달하므로 수치 왜곡(hallucination)이 없다.

## 요구 사항

- Claude Code v1.0.27+ (plugin 지원 버전)
- Python 3.8+ (PATH에서 `python` 호출 가능해야 함)

## 설치

이 저장소는 plugin이자 marketplace로 동작한다:

```
/plugin marketplace add <github-user>/memreport-tools
/plugin install memreport-tools@memreport-tools
```

## 사용법

memreport 생성 (UE 콘솔):

```
memreport -full
```

생성된 파일은 `Saved/Profiling/MemReports/`에 저장된다.

### 단일 분석

```
/memreport-analyze D:\path\to\snapshot.memreport
```

또는 디렉터리를 주면 가장 최근 `.memreport`를 자동 선택한다.

### 비교 (누수 추적)

```
/memreport-diff D:\path\to\dir          # before/after 파일명 자동 페어링
/memreport-diff before.memreport after.memreport
```

페어 순서는 ① 파일명의 before/after 문자열 → ② 파일 헤더의 Time Since Boot → ③ 파일 mtime 순으로 판정한다.

## 리포트 내용 (요약)

- **analyze**: 시스템/Allocator, GPU/RHI, RenderTargetPool, Texture(그룹별/Top), UI, HLOD,
  Landscape/Foliage, StaticMesh/SkeletalMesh, Navigation, Audio/VFX, 최적화 우선순위(P0~P3),
  메모리 회계(미분류 잔여 분해), Obj List 클래스별 분석, LLM(Low-Level Memory Tracker) 상태.
- **diff**: 프로세스 메모리 Top-Line Δ, Niagara/Particle, UObject 클래스 인스턴스 변화(누수 의심 자동 플래그),
  Texture/Streaming Pool, Mesh, 메모리 회계(Process Physical Δ 분해 + 미설명 잔여),
  우선순위별 결론(A/B/C), 누수 유형별 추천 검증 액션.

## 스크립트 직접 실행

Claude Code 없이도 CLI로 사용할 수 있다:

```
python skills/memreport-analyze/analyze_memreport.py --file snapshot.memreport
python skills/memreport-diff/compare_memreport.py --before before.memreport --after after.memreport
```

## License

MIT
