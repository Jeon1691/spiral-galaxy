# SM-G950N · 실기기 연결 전 판단표

**현재 판정: HOLD.** 맥북 VM 공통 서버 검증과 SM-G950N용 이미지를 선택할 수 있는지는 별개다. 이 문서는 설치 절차가 아니며, 기기 연결·쓰기·초기화·펌웨어 실행을 하지 않았다.

| 게이트 | 현재 사실 | 다음 진행 조건 |
|---|---|---|
| 정확한 모델/빌드 | SM-G950N 대상 지정. 실제 현재 빌드·CSC·리비전은 미확인. | 소유 기기 설정에서 모델·빌드·CSC만 확인하고 기록. IMEI·시리얼·전화번호 제외. |
| 커뮤니티 포트 출처 | `roufsweb/galaxy-s8`의 로컬 소스 리비전과 문서 확보. 작성자는 G950N Debian 12 동작을 보고. | 커널 소스, Debian 입력, 산출물 릴리스·해시·재현 근거를 한 버전으로 맞춘다. |
| 배포본 불일치 | 고정 main 문서/매니페스트는 v3.0.0과 SHA-256을 기재. 2026-12-15 공개 GitHub Releases/API에서 확인한 태그/릴리스는 v1.0.0만. Git 트리에서 매니페스트의 v3 AP 바이너리 경로는 찾지 못했다. | 별도 공인 배포 경로가 있는지 확인하고, 정확한 버전·파일의 출처와 해시 대조 및 소스 대응 확인. v1을 v3 대신 선택하지 않는다. |
| 순정 복구 | [삼성 SM-G950N 모델 페이지](https://www.samsung.com/sec/support/model/SM-G950NZBASKO/)와 [Smart Switch 일반 복구 안내](https://update.kies.samsung.com/SmartSwitchPC_recovery_guide/firmware/emergencyrecovery/) 확인. 후자는 업데이트 오류에 대한 안내이며 내 모델 빌드의 커스텀 OS 롤백 보장이 아님. | 동일 모델·빌드/부트리비전 기준 복구 경로와 백업 표본 복원을 확인. 경로가 없으면 기기 변경 금지. |
| 권한·기기 상태 | 변경 승인 없음. 배터리 상태 미확인. | 소유/허용 범위·초기화 영향·복구 전제 확인과 별도 승인. 부풀음·충전 경고·발열 이상이면 중단. |

## 읽기 전용 기록 양식

- 모델(정확한 표기):
- 소프트웨어 빌드:
- 지역/통신사 CSC:
- 복구 자료의 공급자 및 링크:
- 복구 자료가 현재 빌드에 맞는 근거:
- 데이터 백업의 표본 복원 확인: 예 / 아니오 / 미확인
- 소유/테스트 권한과 실제 기기 상태:
- 결정: HOLD / 별도 변경 승인 요청 가능

원문 비교: [커뮤니티 프로젝트](https://github.com/roufsweb/galaxy-s8), [공개 릴리스](https://github.com/roufsweb/galaxy-s8/releases), [Linux 메인라인 S8 기기 정의](https://github.com/torvalds/linux/blob/master/arch/arm64/boot/dts/exynos/exynos8895-dreamlte.dts)(G950F 참고용). `evidence/source-revisions.txt`, `evidence/g950n-public-release-metadata.jsonl`, `evidence/g950n-public-tag-metadata.json`에 점검 근거가 있다. 휴대전화용 후보 바이너리를 내려받거나 실행하지 않았다.
