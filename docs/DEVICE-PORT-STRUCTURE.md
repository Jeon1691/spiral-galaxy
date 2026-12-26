# SpiralGalaxy: 제조사 독립형 기기 포트 구조

## 현재 구현한 범위

- `crates/spiral-catalog/`: 로컬 데이터만 읽는 공통 Rust 카탈로그. 제조사 이름을 분기 조건으로 사용하지 않습니다.
- `catalog/ports/<manufacturer>.json`: 제조사별 기기 목록. 등록은 지원 또는 설치 승인이 아닙니다.
- `fixtures/catalog/`: 다른 제조사를 표현한 합성 예시. 실제 카탈로그와 분리합니다.
- 기기별 `port.json`과 [포트 템플릿](../devices/_template/README.md)에 저장소 배치를 선언합니다. `storage.writable_length_bytes`는 커널이 쓰기를 허용하는 길이이며 `storage.state_length_bytes`는 그 안에서 영속 ext4가 사용할 길이입니다. 슬롯 B를 예약하면 파티션 기준 위치를 `storage.ota_slot_b_offset_bytes`로 지정합니다.
- `spiralctl port render`로 커널 헤더와 부팅 설정을 함께 만듭니다. Python 빌드 도구도 이 명령을 사용합니다. 기존 S8+와 S21을 갱신하기 전에는 [영속 영역 이관 조건](../runtime/README.md#storage-layout-and-migration)을 확인합니다.

## 새 모델 또는 제조사 추가

1. 기존 제조사 파일에 기기를 한 행 추가하거나, 새 제조사라면 `fixtures/catalog/example-labs.json`의 형식으로 `catalog/ports/<manufacturer>.json`을 만듭니다.
2. 제조사 식별자, 정확한 모델 번호, 판매 지역을 함께 기록합니다. 제조사는 소문자 식별자로 쓰고 JSON 파일 이름과 일치시킵니다. 모델 번호와 시장 코드는 대문자 ASCII·숫자·하이픈·밑줄을 사용합니다. 자동 대소문자 변환은 하지 않으며, 시장 코드와 실제 CSC는 구분합니다. 제품군 이름과 SoC는 설명용이지 검색 실패 시 대체 조건이 아닙니다. 모호하면 새 행을 억지로 연결하지 않습니다.
3. 신규 기록은 기본적으로 `catalog-only`입니다. `external-report`는 해당 모델의 네이티브 Debian 실행을 명시한 제3자 보고에만 쓰고 출처를 넣습니다. 기기가 무엇인지 보여주는 출처는 `identity_sources`, Debian 구동 보고는 `native_debian.sources`에 넣습니다. `catalog-only`의 Debian 출처 배열은 비워둡니다. 출처는 비어 있지 않은 HTTPS 참조만 허용하지만 코드는 링크를 열거나 보고 내용을 검증하지 않습니다. Android ROM, 같은 SoC, VM 실행은 Debian 구동 근거가 아닙니다. 적재 오류에는 가능한 경우 파일과 기기 행·필드를 표시합니다.
4. `cargo fmt --all -- --check`, `cargo test --locked --offline --workspace`로 확인합니다.

## 기록과 실행 범위

- **기기 기록**: 제조사·SKU·시장 단위의 설명입니다. 설치 권한과 실제 시도 결과를 담지 않습니다.
- 모델별 포트 프로필은 장치 트리, 부팅 방식과 파티션 정보를 정의합니다. 가상 환경의 예비 검증용 설정은 `port.qemu-scaffold.json`으로 분리합니다.
- **검증 기록**: 동일한 공통 체크리스트를 적용하되, VM·외부 보고·실기기의 실행 증거와 복구 판정은 따로 둡니다. 장치 ID, 실제 인증 정보, 일련번호·IMEI는 카탈로그에 넣지 않습니다.
- **기기별 어댑터**: 실제 기기가 필요할 때만 별도 모듈로 도입합니다. 카탈로그에서 코드를 실행하거나, 모르는 모델을 비슷한 모델로 간주하는 동작은 두지 않습니다. 현재 어댑터·설치기·기기 연결·Proxmox 연동은 없습니다.
