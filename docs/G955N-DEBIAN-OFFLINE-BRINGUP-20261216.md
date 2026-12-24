# SM-G955N Debian 12 · 오프라인 부팅 준비

**판정: 부품 검증 통과. 플래시 가능한 이미지 없음.**

실기기 읽기만 수행: SM-G955N, dream2lteks, Exynos 8895, Android 9,
G955NKSU5DZE1, ro.revision=10, sys.boot_completed=1. 앱 설치, 기기 파티션 변경 없음.
순정 펌웨어 네 파일의 기존 SHA-256과 복구 경로는 별도 보관. Termux 설치 없음.

## 재현 결과
- TurboCE 소스 f8f41b82f71be8c7d7ef920f31ea89f9426d35b1 및
  Linux v6.18 commit 7d0a66e4bb9081d75c82ec4957c50034cb0ea449의 초기 부팅 패치로
  SM-G955N 전용 DTB를 컴파일했다. model과 compatible 두 값 모두 대조했다.
  dtc 경고는 따로 보존했고 실제 USB/UFS/전원 기능을 보장하지 않는다.
- 독립 Debian 12 ARM64 VM의 패키지로 초기 RAM 파일시스템을 생성했다.
  VM 전용 커널과 디스크·네트워크 없는 QEMU에서 일반 보드 거절, 모델 이름만
  일치하는 합성 보드 거절, model과 compatible이 일치하는 합성 보드 경로 확인.
  이 일치는 장치 인증이 아니며 실제 핸드셋 드라이버 증거도 아니다.
- 초기 RAM 파일시스템과 DTB는 각각 두 번 생성해 동일 SHA-256을 확인했다.
- 정식 AP에서 순정 BOOT 레퍼런스를 추출해 2,048바이트 페이지,
  삼성 DTBH(4개 DTB)와 트레일러 위치 및 DTBH 해시를 확인했다.
  이 파일은 레퍼런스일 뿐 수정된 BOOT가 아니다.

## 네이티브 부품 추가 빌드 검증
- MacBook의 별도 Debian ARM64 VM에 빌드 도구를 준비한 뒤 네트워크를
  차단하고 Linux 6.18 Image와 DTB, SM-G955N uniLoader를 빌드했다.
  Linux 소스 압축 파일의 SHA-256 및 kernel.org 공개 지문 기준 PGP 서명이
  일치했다. Android·USB 장치와 빌드 VM은 연결하지 않았다.
- 산출물에는 블록 장치/UFS/USB/네트워크/ext4 드라이버를 활성화하지 않았다.
  로더 바이너리에 커널·DTB·Debian 초기 RAM 파일시스템이 정확히 한 번씩
  들어갔고 해시를 기록했다. 로더 ELF에 RWX LOAD 경고가 있어 별도 검토 대상이다.
- 초도 진단 구성이다. Samsung 외부 BOOT 컨테이너는 아직 만들지 않았다.
  QEMU 시험에서는 실제 Exynos 커널이 아니라 QEMU 지원 커널로 초기
  사용자 공간만 시험했다. 두 VM은 작업 후 정상 종료를 요청했다.

## 다음 관문
1. Samsung 외부 BOOT 컨테이너의 모델별 헤더·DTBH·트레일러 규칙을
   확인하고, 로더 RWX 경고와 안전한 복원 조건을 검토한다.
2. 별도 승인과 복구 조건을 충족한 뒤 저장장치를 쓰지 않는 초기
   진단 구성의 실기기 부팅/콘솔부터 확인한다.
   USERDATA·Android 전체 교체, Debian systemd/SSH, 콜드부팅 3/3,
   파일 영속성·전원·열·실제 복귀는 모두 별도 미검증이다.

산출물·빌드 스크립트·QEMU 로그·검증 해시:
`~/Downloads/SpiralGalaxy-G955N-Debian/native-preflight/`.

## 이후 · 첫 실기기용 진단 컨테이너 준비
별도 승인 전 휴대폰에는 쓰지 않았다. SM-G955N 순정 레퍼런스의 Samsung
BOOT 헤더/DTBH와 검증한 uniLoader 내장 구성으로 서명 없는 진단 컨테이너를
만들었다. Samsung 서명 데이터는 복사하지 않았으며 형식 마커만 포함한다.
다운로드 모드 쓰기가 허용된 상태에서만 BOOT 단독 진단을 검토한다.
두 번 생성한 SHA-256이 같고 40 MiB 한도 안이며, 파티션 표·복구·사용자
데이터에는 쓰지 않는 방식이다. 순정 Android에서 BOOT 읽기는 권한상
거부됐다. 대체 자료는 방금 복구에 성공한 같은 삼성 패키지의 BOOT 원본이다.
부팅 거부·검은 화면·장치 타임아웃이 나올 수 있어 화면 관찰 및
다운로드 모드 재진입 가능한 맥북 직결 상태에서만 진행한다.

## 실기기 검증 결과
- 19:40 KST: R1 BOOT의 네이티브 커널·화면 콘솔 확인. 셸 형식 /init가
  ENOEXEC(-8)였으며, 정적 구성 확인 결과 CONFIG_BINFMT_SCRIPT가 꺼져 있었다.
- 19:48 KST: CONFIG_BINFMT_SCRIPT만 추가한 R2 BOOT로 초기 Debian 12 ARM64
  표식 및 NO_STORAGE_WRITES를 실제 SM-G955N 화면에서 확인.
- 19:53 KST: R3 BOOT 단독 기록 및 부팅, USB CDC ACM 장치 열거 후 Mac에서
  status 3/3, help, 잘못된 명령 거부, 기기 커널 로그 읽기를 검증했다.
  드라이버 설정에서 BLOCK, NET, USB 대용량 저장장치 및 USB 호스트는 꺼져
  있다. 실기기 검증은 1회 부팅이며 콜드 부팅 3회, 케이블 재연결, 영구
  파일시스템, SSH, 충전 및 장기 운용은 미검증이다.
- 19:55–19:58 KST: R3에서 케이블 물리 분리는 감지했으나 사용자 재연결 후
  MacBook에 CDC ACM이 나타나지 않았다. 같은 R3 정상 재부팅 후 새 USB 연결
  식별자와 Debian status 응답을 확인했다. 원인은 확인되지 않았다.
  R4는 동일 커널/DTB와 진단 명령을 유지하고 UDC 상태와 연결 속도 변경만 화면에
  표시한다. 내부 저장장치 쓰기, 네트워크, 자동 USB 리셋은 포함하지 않았다.

## 통합 이미지 실기기 검증
- 단 한 번 BOOT 기록 후 Debian RAM 초기 환경, 큰 글꼴, USB ACM 진단과
  USB CDC ECM을 확인했다. UFS 디스크 4/4 읽기 전용이며 파티션 25개와
  USERDATA 이름을 sysfs에서 관측했다. 파티션을 마운트하거나 파일을 열지 않았다.
- 동일 케이블의 IPv6 링크 로컬에서 SSH TCP 연결, 키 교환과 USB 콘솔에서
  읽은 호스트 키 일치까지 확인했다. 사용자 공개키 제안 후 연결이 끊겼다.
  실험 커널은 CONFIG_MULTIUSER=n이어서 유력한 원인 후보이나 아직 확정 아님.
  비루트 지원이 포함된 커널을 검증하기 전까지 SSH 성공으로 표기하지 않는다.
- 요청에 따라 이번 세션에서 추가 다운로드 모드 진입이나 재기록은 하지 않았다.

## R9 · 다운로드 모드 없이 런타임 진단
- R9 BOOT를 한 번 기록하고 정상 모드로 부팅한 뒤 USB ACM/ECM,
  UFS 읽기 전용 디스크 4/4와 파티션 25개를 확인했다.
- USB 직결 SSH는 부팅별 호스트 키를 ACM 경로에서 읽어 고정한다.
  등록된 사용자 키 인증 및 UID 10001 상태 3/3, RAM 임시 파일 쓰기·읽기·삭제,
  등록 안 된 키와 임의 명령 거부를 확인했다. 파티션 마운트와 파일시스템
  드라이버는 비활성화 상태다.
- 실행: 프로젝트에서 `./tools/g955n-usb.sh status` (기본값 status).
  `ufs`, `power`, `console`, `ramcheck`, `full`도 가능하다.
  전원 정보는 이 빌드에서 미노출. 재부팅·부팅 복구·BOOT 교체는 여기서
  제공하지 않는다. 전체 Debian 영구 설치, 장기 운용, 일반 로그인 셸 미구성.
