# saias-bot

마비노기 모바일 카카오톡 Iris 봇. 운영은 Ubuntu PC2의 `iris2.service`에서 담당한다.

## 다른 PC에서 이어서 작업하기

```powershell
git clone https://github.com/Darkget1/saias-bot.git
Set-Location saias-bot
git status -sb
py -3.12 -B -m unittest discover -s tests -v
```

기존 복사본은 변경사항을 확인한 뒤 `git pull --ff-only origin main`으로 갱신한다. Python 3.14에서도 현재 테스트를 실행할 수 있다. 전체 봇 실행에는 별도 운영 환경이 필요하다.

1. [대화 요약과 작업 이력](docs/HANDOFF.md)
2. [새 PC SSH 등록, 운영 확인, 배포와 복구](docs/PC2.md)
3. [구글 시트와 룬 DB 관리](RUNE_DB.md)
4. [심구 알림](DEEP_HOLE_ALERT_COMMANDS.md)

## 장비 마도 저항

| 명령어 | 계산 범위 |
| --- | --- |
| `/마도저항반지 550` | 반지 한 개의 마저 550에서 기본 목표 910까지 |
| `/마도저항반지 550 700` | 반지 한 개의 마저 550에서 목표 700까지 |
| `/마도저항반지 550+420 1100` | 두 반지의 마저 합계 970에서 목표 합계 1,100까지 |
| `/마도저항목걸이 420 550` | 목걸이의 마저 420에서 목표 550까지 |
| `/마도저항무기 전사 820 1100` | 전사 무기의 마저 820에서 목표 1,100까지 |
| `/마도저항방어구 중갑 투구 420 550` | 중갑 투구의 마저 420에서 목표 550까지 |

목표를 생략하면 반지 한 개·목걸이·방어구는 910, 반지 두 개 합계와 무기는 1,820을 사용합니다. 두 반지의 감정 이력은 입력값 중 높은 값에서 시작합니다. 무기는 게임에 표시된 값을 입력합니다. 방어구는 중갑·경갑·천옷의 투구·상의·하의·장갑·신발을 지원합니다.

일반 제작·구매와 대성공 기대 제작·구매의 최저 비용 감정 순서를 각각 계산합니다. 대성공은 확률 10%와 한 번에 총 2개 획득을 가정합니다. 혹한 마력석 시세가 없으면 개당 300데카, 반지와 목걸이의 거래 불가 세공 보석은 보유 기준입니다. 목걸이·무기·방어구 제작법은 [장비 제작 재료 시트](https://docs.google.com/spreadsheets/d/1zgwhCC0GmeSb1kN0LpPe3KXHaBabI6BG5898358jzMo/edit?gid=701150#gid=701150)의 시즌 3 기본 수량을 사용합니다.

봇 실행 환경의 `.env`에 `MOBILIFE_API_KEY`를 설정합니다. 키는 [모비라이프 OpenAPI](https://mabimobi.life/openapi)에서 발급합니다. 봇은 매일 오전 4시(한국 시간)에 [통합 거래소 시세](https://open.mabimobi.life/docs)에서 반지·목걸이·무기·방어구와 거래 가능한 제작 재료의 가격을 조회합니다. 시세가 없거나 그날 갱신을 놓친 상태로 시작하면 즉시 조회합니다. 갱신 중 오류가 나면 직전 시세를 사용하고 15분 뒤 다시 시도합니다. 조회가 완료될 때마다 봇 DB에 결과를 한 번에 저장합니다.

장비군별 감정 수치와 실제 장착에 필요한 성능 주입 조건은 [공식 마도 저항 안내](https://mabinogimobile.nexon.com/Info/Guide/3481543)와 [장비군별 실측 가이드](https://mabinogimobile.nipponhashi.com/ko/guides/kr-mado-resistance/)를 참고합니다.

## 작업 요청 예시

Codex에서 저장소 루트를 열고 새 대화에 다음과 같이 요청한다.

> AGENTS.md와 docs/HANDOFF.md, docs/PC2.md를 읽고 이전 작업을 이어가자. 먼저 GitHub와 PC2 버전, 서비스 상태, 룬 시트와 DB 차이만 확인해줘.
