# SpiralGalaxy · 국내판 S8+ 후보 실기기 재개
2026-12-16 KST · MacBook · 읽기 전용

## 관찰
- 물리 USB: Samsung Gadget Serial, VID 04e8 / PID 685d. 삼성 Download Mode에 부합하나 여러 모델이 공유하는 값으로 제품번호를 확정하지 않는다.
- USB ADB: 사용 가능한 Android USB 기기 없음. 네트워크 ADB 기기는 대상이 아니므로 조회하지 않았다.
- 실제 PRODUCT NAME, 빌드, CSC, 보안 패치, 순정 복구 가능 여부: 미확인.
- 기존 카탈로그의 SM-G950N(S8)과 SM-G988N(S20 Ultra) 항목을 변경하지 않았다. Python 9/9, Rust 15/15 통과.
- 기기의 파티션, 앱, 계정, 네트워크 설정에는 쓰기 작업을 하지 않았다. IMEI, 시리얼, 키 등은 기록하지 않았다.

## 분기
1. Download Mode의 PRODUCT NAME으로 대상 모델을 확인한다. SM-G955N은 국내판 Galaxy S8+ 제품의 문서상 모델이다. 현재 실제 기기가 그 모델이라는 의미는 아니다.
2. 빠른 서버 파일럿: 순정 Android 정상 부팅과 잠금 해제 이후, 확인된 기기에서 Android/ABI/저장 공간을 읽는다. Android 7 이상에서 공식 Termux 배포 채널 하나를 선택하고, 루트나 초기화 없이 설치 가능한지 확인한다. Debian 사용자 공간을 사용하더라도 커널은 Android이며, native Debian 검증으로 집계하지 않는다.
3. 첫 관측은 키 전용 SSH와 로컬 상태 응답. 인터넷과 Proxmox 외부 연결은 열지 않는다. 우선 세 번의 정상 부팅에서 접속과 합성 파일 보존, 수동 시작/부팅 후 시작을 따로 확인한다. 재시작·절전·이상 발열·충전 상태 검증 전에는 무인 상시 서버로 전환하지 않는다.
4. native Debian 갈래: 정확한 모델과 빌드에 맞는 공개 부팅 근거, 파티션 변경 영향, 사용 데이터 백업 및 별도 복원 확인, 순정 복구 산출물·검증·호스트 호환을 선행한다. SM-G950N 또는 해외판 G955F 이미지를 대입하지 않는다. 초기화 또는 플래시 전에 별도 승인. 현재 보류.

## 출처
- 삼성 국내판 제품: https://www.samsung.com/sec/support/model/SM-G955NZBASKO/
- 삼성 Android 업데이트 내역(실기기에서 읽은 버전이 아님): https://doc.samsungmobile.com/SM-G955N/000012170418/kor.html
- Debian Mobile 공개 표(G955F, 진행 중; G955N 구동 증거 아님): https://wiki.debian.org/Mobile
- Termux 공식 배포 요건: https://github.com/termux/termux-app
- Android 위 Debian 사용자 공간: https://github.com/termux/proot-distro

## 18:04 KST 모델 확인
- 사용자가 확인한 다운로드 화면의 PRODUCT NAME: `SM-G955N`. USB 장치 설명자와는 별도로 기록. Android 빌드·CSC·ADB 및 실기기 서버는 재확인 필요.

## 18:10 KST 순정 OS 복구로 전환
- 사용자 보고: Android OS가 정상 설치되어 있지 않아 정상 부팅 불가. 다운로드 모드 USB 재확인.
- 삼성 공식 Mac Smart Switch 설치 파일을 다운로드 폴더에 준비. Apple 공증 및 Samsung Electronics Developer ID Installer 서명 확인. Mac에는 설치하지 않았고 폰에는 쓰지 않았다.
- 삼성 가이드는 Smart Switch 업데이트 실패 후 생성되는 복구 목록·코드를 설명한다. 단순 다운로드 모드 또는 OS 미설치 상태에서 이 단말이 복구 대상이 되는지는 미확인.
- 삼성 공지상 G955NKSU5DZE1은 SM-G955N Android 9의 공개 빌드 예시이며, 이 기기에서 읽은 빌드나 확보된 플래시 이미지가 아니다.
- 데이터 보존 여부 확인 전 초기화, 부트로더 변경, 플래시 금지. 이전 Google 또는 Samsung 계정 인증이 요구되면 소유자가 정상 인증한다.

- 18:27 이후: 공식 Smart Switch 설치 및 Samsung USB 확장 활성 확인. 설치 후 삼성 USB 장치가 보이지 않아 연결 재확인 필요. 긴급 복구 목록은 비어 있음. 기기 쓰기 없음.
- 18:28 이후: 재연결로 Samsung Gadget Serial 감지 확인. 정식 설치된 Smart Switch에서 연결 실패 및 응급 복구 목록 비어 있음. 화면에 있는 대체 경로는 기존 응급 복구 코드 입력만. 펌웨어·파티션 쓰기 없음.

## 18:39 KST Mac 순정 복구 경로
- Samsung FUS 원본 G955NKSU5DZE1/G955NOKR5DZE1/G955NKOU5DUC1/G955NKSU5DZE1 네 패키지 다운로드. MD5 검사와 SHA-256 기록 완료. 기기와 패키지의 디코딩된 PIT 30개 항목 및 전체 표 일치.
- 사용자가 확인한 RP SWREV B:5 K:5 S:5, CARRIER_ID SKC. 처음 도구 조회에서 같은 모델·SKC·부트로더 확인. USB 연결 관찰 및 PIT 읽기 성공.
- 재시도 두 번은 실제 쓰기 전 프로토콜 초기화에서 Transfer timed out. 새 다운로드 모드 세션이 필요. 재파티션, NAND erase, AVB 변경 없음.
- 준비 산출물: Downloads/SM-G955N-SKC-stock-recovery-20261216. 플래시 전 호환 확인 기록과 두 연결 시도의 로그 포함.
